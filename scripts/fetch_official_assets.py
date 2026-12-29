#!/usr/bin/env python3
"""
一键拉取并校验全部官方/开源前置文件（Windows / macOS / Linux 通用）
====================================================================
从官方 GitHub Releases 自动下载并做完整性校验，默认 fail-closed：
  1. yzddmr6/onepluspad-2pro-macos 的 `installer.img` + `PREBUILT-SHA256SUMS`
     * 必须存在清单且 SHA-256 匹配；仓库钉住已验证的 tag/大小/哈希。
     * 上游出现未钉住的新 release 时默认拒绝，确认后可显式 --allow-unpinned-assets。
  2. 开源备选 APK（默认一并下载，校验 SHA-256 固定值 + 精确字节数 + ZIP CRC）：
     - Shizuku.apk          (RikkaApps/Shizuku，正常提权流程必需)
     - KernelSU-Next.apk    (KernelSU-Next/KernelSU-Next，实验性备选)
     - Oplus-Multi-Root.apk (touchscale/Oplus-Multi-Root，实验性备选)
     * 未钉住的更新版本默认拒绝；显式 --allow-unpinned-assets 时记录实际哈希并醒目告警。
  3. 所有结果写入 <out>/download-manifest.json；任一请求的资产失败 → 非零退出。

说明：社区 SM8750 (8E) 解锁包已由维护者静态提取为 assets/8e-extracted/ 下的
abl_ubl.img、KernelSU.apk、base.apk（第三方二进制，见该目录 PROVENANCE.md）；
若需其他版本，可按 references/unlock-and-backup.md 自行获取后交给 extract_unlock_exe.py 解包。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import time
import urllib.request
import zipfile
from pathlib import Path

EXPECTED_PREBUILT_SUMS_NAME = "PREBUILT-SHA256SUMS"
OFFICIAL_INSTALLER_NAME = "installer.img"

# 钉住的可信资产（tag + 精确大小 + SHA-256）。这些值来自已核对的上游 Release 资产 /
# 维护者实际用于本机、已记录在仓库中的备份 APK。更新上游版本后应重新审核并更新此表。
PINNED_INSTALLER = {
    "tag": "v1.0.1",
    "size": 100663296,
    "sha256": "03c5cf4582ede520682f8ba51f135dd3af06bcf04d93bc46b5170aef1fe27802",
}

PINNED_APKS = {
    "RikkaApps/Shizuku": {
        "local_name": "Shizuku.apk",
        "tag": "v13.6.0",
        "asset": "shizuku-v13.6.0.r1086.2650830c-release.apk",
        "size": 2571773,
        "sha256": "6e273ab0e991c4e79bc8b1bbb9b9dd739ccac1a8712a541a214078886b7b790f",
    },
    "KernelSU-Next/KernelSU-Next": {
        "local_name": "KernelSU-Next.apk",
        "tag": "v3.4.2",
        "asset": "KernelSU_Next_v3.4.2_33355-release.apk",
        "size": 16682167,
        "sha256": "774a5511f7034a4930e881114e202319cbdc34c5aaaa5c7c6b6d2902364e4c58",
    },
    "touchscale/Oplus-Multi-Root": {
        "local_name": "Oplus-Multi-Root.apk",
        "tag": "v3.02-multi",
        "asset": "Oplus-Multi-Root.apk",
        "size": 22091023,
        "sha256": "e7cd0d003c09e3ed68fd399fd4d9011602916dc8c345e5ee3e6af7f675d7dd4c",
    },
}


def detect_proxy(explicit: str | None) -> str | None:
    if explicit:
        return explicit if "://" in explicit else f"http://{explicit}"
    for key in ("HTTPS_PROXY", "https_proxy", "HTTP_PROXY", "http_proxy", "ALL_PROXY"):
        val = os.environ.get(key)
        if val:
            return val
    system = platform.system()
    if system == "Darwin":
        try:
            out = subprocess.check_output(["scutil", "--proxy"], text=True, timeout=5)
            if re.search(r"HTTPEnable\s*:\s*1", out):
                m_host = re.search(r"HTTPProxy\s*:\s*(\S+)", out)
                m_port = re.search(r"HTTPPort\s*:\s*(\d+)", out)
                if m_host and m_port:
                    return f"http://{m_host.group(1)}:{m_port.group(1)}"
        except Exception:
            pass
    elif system == "Windows":
        try:
            import winreg  # type: ignore

            key = winreg.OpenKey(
                winreg.HKEY_CURRENT_USER,
                r"Software\Microsoft\Windows\CurrentVersion\Internet Settings",
            )
            enabled, _ = winreg.QueryValueEx(key, "ProxyEnable")
            server, _ = winreg.QueryValueEx(key, "ProxyServer")
            winreg.CloseKey(key)
            if enabled and server:
                s = str(server).strip()
                if "=" in s:
                    m = re.search(r"https?=([^;]+)", s, re.IGNORECASE)
                    s = m.group(1) if m else s.split(";")[0].split("=")[-1]
                return s if "://" in s else f"http://{s}"
        except Exception:
            pass
    return None


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def fetch_json(url: str, proxy: str | None) -> dict:
    curl = shutil.which("curl")
    if curl:
        cmd = [
            curl, "-fsSL", "--connect-timeout", "15", "--max-time", "60",
            "--retry", "5", "--retry-all-errors", "--retry-delay", "1",
            "-H", "Accept: application/vnd.github+json",
        ]
        if proxy:
            cmd += ["-x", proxy]
        cmd.append(url)
        try:
            out = subprocess.check_output(cmd, text=True, timeout=90)
        except (subprocess.CalledProcessError, subprocess.TimeoutExpired) as exc:
            raise RuntimeError(f"GitHub API 请求失败: {url}: {exc}") from exc
        return json.loads(out)

    handlers = [urllib.request.ProxyHandler({"http": proxy, "https": proxy})] if proxy else []
    opener = urllib.request.build_opener(*handlers)
    last_err: Exception | None = None
    for _ in range(5):
        try:
            req = urllib.request.Request(
                url, headers={"User-Agent": "pad-fetch/1.0", "Accept": "application/vnd.github+json"}
            )
            with opener.open(req, timeout=20) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except Exception as exc:
            last_err = exc
            time.sleep(1.5)
    raise RuntimeError(f"请求失败 ({url}): {last_err}")


def download_file(
    url: str,
    dest: Path,
    proxy: str | None,
    expected_size: int | None = None,
    expected_sha256: str | None = None,
) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    # .part is unique per URL so a fragment from another release can never be resumed.
    url_tag = hashlib.sha256(url.encode("utf-8")).hexdigest()[:12]
    tmp = dest.with_name(dest.name + f".{url_tag}.part")

    if tmp.is_file() and expected_size is not None and tmp.stat().st_size == expected_size:
        if expected_sha256 is None or sha256_file(tmp) == expected_sha256:
            tmp.replace(dest)
            return
        tmp.unlink(missing_ok=True)

    curl = shutil.which("curl")
    if curl:
        cmd = [
            curl, "-fL", "--connect-timeout", "15", "--max-time", "1800",
            "--retry", "5", "--retry-all-errors", "--retry-delay", "2",
            "-C", "-", "-o", str(tmp),
        ]
        if proxy:
            cmd += ["-x", proxy]
        cmd.append(url)
        print(f"    $ curl -fL -C - -o {tmp.name} {url.split('/')[-1]}")
        try:
            subprocess.run(cmd, check=True)
        except subprocess.CalledProcessError as exc:
            raise RuntimeError(f"curl 下载失败（退出码 {exc.returncode}）: {url}") from exc
    else:
        handlers = [urllib.request.ProxyHandler({"http": proxy, "https": proxy})] if proxy else []
        opener = urllib.request.build_opener(*handlers)
        last_err: Exception | None = None
        for _ in range(5):
            try:
                req = urllib.request.Request(url, headers={"User-Agent": "pad-fetch/1.0"})
                with opener.open(req, timeout=60) as resp, tmp.open("wb") as out:
                    shutil.copyfileobj(resp, out, length=1024 * 1024)
                last_err = None
                break
            except Exception as exc:
                last_err = exc
                time.sleep(2)
        if last_err:
            raise RuntimeError(f"下载失败 ({url}): {last_err}")

    actual_size = tmp.stat().st_size
    if expected_size is not None and actual_size != expected_size:
        tmp.unlink(missing_ok=True)
        raise RuntimeError(
            f"文件大小不符（可能被代理截断）: 实际 {actual_size:,} B != 期望 {expected_size:,} B"
        )
    if expected_sha256 is not None:
        actual_sha = sha256_file(tmp)
        if actual_sha != expected_sha256:
            tmp.unlink(missing_ok=True)
            raise RuntimeError(f"SHA-256 不匹配: 实际 {actual_sha} != 期望 {expected_sha256}")
    tmp.replace(dest)


def verify_apk(path: Path) -> None:
    with zipfile.ZipFile(path, "r") as zf:
        bad = zf.testzip()
        if bad is not None:
            raise RuntimeError(f"APK 损坏 ({path.name}): 内部文件 {bad} 校验失败")


def fetch_installer(
    out_dir: Path, proxy: str | None, dry_run: bool, allow_unpinned: bool
) -> dict | None:
    print("=== 1. 获取官方 installer.img 与 PREBUILT-SHA256SUMS ===")
    rel = fetch_json("https://api.github.com/repos/yzddmr6/onepluspad-2pro-macos/releases/latest", proxy)
    tag = rel["tag_name"]
    assets = {a["name"]: a for a in rel.get("assets", [])}
    if "installer.img" not in assets:
        raise RuntimeError(f"Release {tag} 中未找到 installer.img")
    img_asset = assets["installer.img"]
    sums_asset = assets.get("PREBUILT-SHA256SUMS")
    print(f"  最新版本: {tag} (发布于 {rel.get('published_at', '')})")
    print(f"  installer.img: {img_asset['size'] / (1024 * 1024):.2f} MiB -> {img_asset['browser_download_url']}")

    is_pinned = tag == PINNED_INSTALLER["tag"]
    status = "与仓库钉住版本一致" if is_pinned else "⚠️ 未钉住的新 release"
    print(f"  校验状态: {status}（钉住 tag={PINNED_INSTALLER['tag']}）")
    if sums_asset is None:
        msg = f"Release {tag} 未提供 PREBUILT-SHA256SUMS，无法校验 installer.img"
        if dry_run:
            print(f"  ⚠️  {msg}（dry-run）")
            return None
        raise RuntimeError(msg)
    if not is_pinned and not allow_unpinned and not dry_run:
        raise RuntimeError(
            f"上游最新 Release 是 {tag}，不在仓库钉住的已验证清单（{PINNED_INSTALLER['tag']}）。"
            "为避免自动接受未审核版本，已中止。确认信任该新版后可显式加 --allow-unpinned-assets。"
        )

    if dry_run:
        print(f"  校验清单:      {sums_asset['name']} ({sums_asset['size']} B) -> {sums_asset['browser_download_url']}")
        return None

    inst_dir = out_dir / "installer" / tag
    inst_dir.mkdir(parents=True, exist_ok=True)
    img_path = inst_dir / "installer.img"
    sums_path = inst_dir / sums_asset["name"]
    download_file(sums_asset["browser_download_url"], sums_path, proxy, sums_asset["size"])
    expected_sha = None
    for line in sums_path.read_text(encoding="utf-8", errors="replace").splitlines():
        parts = line.strip().split()
        if len(parts) >= 2 and parts[-1].lstrip("*") == OFFICIAL_INSTALLER_NAME:
            expected_sha = parts[0].lower()
            break
    if expected_sha is None or not re.fullmatch(r"[0-9a-f]{64}", expected_sha):
        raise RuntimeError("PREBUILT-SHA256SUMS 中没有合法的 installer.img SHA-256 行")
    if is_pinned and expected_sha != PINNED_INSTALLER["sha256"]:
        raise RuntimeError(
            f"钉住版本 {tag} 的官方清单哈希发生变化（{expected_sha} != 钉住 {PINNED_INSTALLER['sha256']}），"
            "拒绝继续；请人工核查上游资产是否被替换。"
        )

    if img_path.is_file() and img_path.stat().st_size == img_asset["size"] and sha256_file(img_path) == expected_sha:
        print(f"  [跳过] 本地已有完整校验通过的 {img_path}")
    else:
        print(f"  正在下载 installer.img ({tag}) ...")
        download_file(img_asset["browser_download_url"], img_path, proxy, img_asset["size"], expected_sha)

    actual_sha = sha256_file(img_path)
    if actual_sha != expected_sha:
        img_path.unlink(missing_ok=True)
        raise RuntimeError(f"installer.img SHA-256 校验失败! 实际={actual_sha} != 期望={expected_sha}")
    if is_pinned:
        print(f"  ✅ installer.img SHA-256 与钉住的 {tag} 清单完全一致 ({actual_sha[:16]}...)")
    else:
        print(f"  ⚠️  [显式接受未钉住新版本] installer.img SHA-256 与同 Release 清单一致 ({actual_sha[:16]}...)")

    # Stable entry points so the rest of the skill can always use
    # ./work/installer.img and automatically find ./work/PREBUILT-SHA256SUMS.
    stable_img = out_dir / "installer.img"
    stable_sums = out_dir / EXPECTED_PREBUILT_SUMS_NAME
    for src, dst in ((img_path, stable_img), (sums_path, stable_sums)):
        try:
            dst.unlink(missing_ok=True)
            try:
                os.link(src, dst)
            except OSError:
                shutil.copy2(src, dst)
        except OSError as exc:
            raise RuntimeError(f"无法创建稳定入口 {dst}: {exc}") from exc
    print(f"  [稳定入口] {stable_img}（指向本次已验证的 {tag}）+ 同级 {EXPECTED_PREBUILT_SUMS_NAME}")
    return {
        "kind": "installer",
        "repo": "yzddmr6/onepluspad-2pro-macos",
        "tag": tag,
        "asset": OFFICIAL_INSTALLER_NAME,
        "path": str(img_path.relative_to(out_dir)),
        "stable_path": str(stable_img.relative_to(out_dir)),
        "size": img_path.stat().st_size,
        "sha256": actual_sha,
        "pinned": is_pinned,
    }


def pick_apk(assets: list[dict], prefer_substr: str | None = None, avoid_substr: str | None = None) -> dict | None:
    apks = [a for a in assets if a["name"].lower().endswith(".apk")]
    if not apks:
        return None
    filtered = [a for a in apks if not (avoid_substr and avoid_substr.lower() in a["name"].lower())]
    candidates = filtered or apks
    if prefer_substr:
        for a in candidates:
            if prefer_substr.lower() in a["name"].lower():
                return a
    return candidates[0]


def fetch_backup_apks(
    out_dir: Path, proxy: str | None, dry_run: bool, allow_unpinned: bool
) -> tuple[list[dict], list[str]]:
    print("\n=== 2. 获取开源备选 APK（Shizuku / KernelSU-Next / Oplus-Multi-Root） ===")
    apk_dir = out_dir / "backup-apk"
    entries: list[dict] = []
    errors: list[str] = []
    for repo, pin in PINNED_APKS.items():
        local_name = pin["local_name"]
        try:
            rel = fetch_json(f"https://api.github.com/repos/{repo}/releases/latest", proxy)
            tag = rel.get("tag_name", "")
            if tag == pin["tag"]:
                asset = next((a for a in rel.get("assets", []) if a["name"] == pin["asset"]), None)
                if asset is None:
                    raise RuntimeError(f"{tag} 中找不到钉住的资产 {pin['asset']}（可能资产被替换）")
                is_pinned = True
                expected_sha, expected_size = pin["sha256"], pin["size"]
            else:
                is_pinned = False
                asset = pick_apk(rel.get("assets", []))
                if asset is None:
                    raise RuntimeError(f"最新 Release {tag} 未找到 .apk 资产")
                expected_sha, expected_size = None, asset["size"]
                if not allow_unpinned and not dry_run:
                    raise RuntimeError(
                        f"最新版本 {tag} 不在仓库钉住的已验证清单（{pin['tag']}）。"
                        "确认信任新版后显式加 --allow-unpinned-assets 重新运行。"
                    )
            state = f"钉住 {pin['tag']}" if is_pinned else f"⚠️ 未钉住的最新版 {tag}"
            print(f"  {local_name:22s}: {repo} {tag} / {asset['name']} ({asset['size'] / (1024 * 1024):.2f} MiB) [{state}]")
            if dry_run:
                continue
            dest = apk_dir / local_name
            if is_pinned and dest.is_file() and dest.stat().st_size == expected_size and sha256_file(dest) == expected_sha:
                verify_apk(dest)
                print(f"    [跳过] 本地已有完整且 SHA-256 匹配的 {dest.name}")
                actual_sha = expected_sha
            else:
                download_file(asset["browser_download_url"], dest, proxy, expected_size, expected_sha)
                verify_apk(dest)
                actual_sha = sha256_file(dest)
                if is_pinned and actual_sha != expected_sha:
                    dest.unlink(missing_ok=True)
                    raise RuntimeError(f"SHA-256 校验失败: 实际 {actual_sha} != 钉住 {expected_sha}")
                print(f"    ✅ 下载并验证 ZIP/CRC 完整{'，SHA-256 匹配钉住值' if is_pinned else '（未钉住版本，仅 CRC + 记录哈希）'}: {dest}")
            entries.append(
                {
                    "kind": "apk",
                    "repo": repo,
                    "tag": tag,
                    "asset": asset["name"],
                    "path": str(dest.relative_to(out_dir)),
                    "size": dest.stat().st_size,
                    "sha256": actual_sha,
                    "pinned": is_pinned,
                }
            )
        except Exception as exc:
            msg = f"{repo}: {exc}"
            errors.append(msg)
            print(f"  ❌ {msg}")
    return entries, errors


def main() -> int:
    parser = argparse.ArgumentParser(description="一键拉取并校验官方 installer.img 与开源备选 APK")
    parser.add_argument("--out", type=Path, default=Path("./work"), help="下载输出目录（默认 ./work）")
    parser.add_argument("--proxy", type=str, help="可选：手动指定代理地址（如 http://127.0.0.1:7890）")
    parser.add_argument("--installer-only", action="store_true", help="仅下载官方 installer.img，不下载开源备选 APK")
    parser.add_argument("--dry-run", action="store_true", help="只查询最新版本和下载链接，不写入文件")
    parser.add_argument(
        "--allow-unpinned-assets",
        action="store_true",
        help="显式接受上游未钉住的新 release/APK（仍校验收到的哈希/CRC，并在清单中标记 pinned=false）",
    )
    args = parser.parse_args()

    proxy = detect_proxy(args.proxy)
    print(f"使用代理: {proxy or '无（直连；如速度慢或失败请用 --proxy http://127.0.0.1:<端口>）'}\n")

    errors: list[str] = []
    installer_entry: dict | None = None
    apk_entries: list[dict] = []
    try:
        installer_entry = fetch_installer(args.out, proxy, args.dry_run, args.allow_unpinned_assets)
    except Exception as exc:
        errors.append(f"installer: {exc}")
        print(f"  ❌ installer 获取失败: {exc}")

    if not args.installer_only:
        apks, apk_errors = fetch_backup_apks(args.out, proxy, args.dry_run, args.allow_unpinned_assets)
        apk_entries.extend(apks)
        errors.extend(apk_errors)

    if not args.dry_run:
        manifest = {
            "schema": 2,
            "complete": not errors,
            "installer": installer_entry,
            "apks": apk_entries,
            "errors": errors,
        }
        args.out.mkdir(parents=True, exist_ok=True)
        manifest_path = args.out / "download-manifest.json"
        manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(f"\n下载清单已写入: {manifest_path.resolve()}")

    if errors:
        print("\n❌ 资产准备未全部完成（非零退出）：", file=sys.stderr)
        for item in errors:
            print(f"   - {item}", file=sys.stderr)
        return 1
    if args.dry_run:
        print("\n[dry-run] 仅查询，未写入文件；实际下载请去掉 --dry-run。")
    else:
        print("\n🎉 官方 installer 与开源备选 APK 已全部通过校验并准备完成。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
