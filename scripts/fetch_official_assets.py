#!/usr/bin/env python3
"""
一键拉取并校验全部官方/开源前置文件（Windows / macOS / Linux 通用）
====================================================================
从官方 GitHub Releases 自动下载并做完整性校验：
  1. yzddmr6/onepluspad-2pro-macos 最新版 `installer.img` + `PREBUILT-SHA256SUMS`
     （严格核对 installer.img 的真实 SHA-256）
  2. 开源备选 APK（可选，默认一并下载，自动校验精确字节数 + zipfile.testzip() 防截断）：
     - Shizuku.apk          (RikkaApps/Shizuku)
     - KernelSU-Next.apk    (KernelSU-Next/KernelSU-Next)
     - Oplus-Multi-Root.apk (touchscale/Oplus-Multi-Root)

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
        cmd = [curl, "-fsSL", "--retry", "5", "--retry-all-errors", "--retry-delay", "1", "-H", "Accept: application/vnd.github+json"]
        if proxy:
            cmd += ["-x", proxy]
        cmd.append(url)
        out = subprocess.check_output(cmd, text=True, timeout=60)
        return json.loads(out)

    handlers = [urllib.request.ProxyHandler({"http": proxy, "https": proxy})] if proxy else []
    opener = urllib.request.build_opener(*handlers)
    last_err: Exception | None = None
    for attempt in range(5):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "pad-fetch/1.0", "Accept": "application/vnd.github+json"})
            with opener.open(req, timeout=20) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except Exception as exc:
            last_err = exc
            time.sleep(1.5)
    raise RuntimeError(f"请求失败 ({url}): {last_err}")


def download_file(url: str, dest: Path, proxy: str | None, expected_size: int | None = None) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(dest.suffix + ".part")
    curl = shutil.which("curl")
    if curl:
        cmd = [curl, "-fL", "--retry", "5", "--retry-all-errors", "--retry-delay", "2", "-C", "-", "-o", str(tmp)]
        if proxy:
            cmd += ["-x", proxy]
        cmd.append(url)
        subprocess.run(cmd, check=True)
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
    if expected_size and actual_size != expected_size:
        tmp.unlink(missing_ok=True)
        raise RuntimeError(f"文件大小不符（可能被代理截断）: 实际 {actual_size:,} B != 期望 {expected_size:,} B")
    tmp.replace(dest)


def verify_apk(path: Path) -> None:
    with zipfile.ZipFile(path, "r") as zf:
        bad = zf.testzip()
        if bad is not None:
            raise RuntimeError(f"APK 损坏 ({path.name}): 内部文件 {bad} 校验失败")


def fetch_installer(out_dir: Path, proxy: str | None, dry_run: bool) -> None:
    print("=== 1. 获取官方最新版 installer.img 与 PREBUILT-SHA256SUMS ===")
    rel = fetch_json("https://api.github.com/repos/yzddmr6/onepluspad-2pro-macos/releases/latest", proxy)
    tag = rel["tag_name"]
    assets = {a["name"]: a for a in rel.get("assets", [])}
    if "installer.img" not in assets:
        raise RuntimeError(f"Release {tag} 中未找到 installer.img")

    img_asset = assets["installer.img"]
    sums_asset = assets.get("PREBUILT-SHA256SUMS") or assets.get("SHA256SUMS")
    print(f"  最新版本: {tag} (发布于 {rel.get('published_at', '')})")
    print(f"  installer.img: {img_asset['size'] / (1024 * 1024):.2f} MiB -> {img_asset['browser_download_url']}")
    if sums_asset:
        print(f"  校验清单:      {sums_asset['name']} -> {sums_asset['browser_download_url']}")

    if dry_run:
        return

    inst_dir = out_dir / "installer" / tag
    inst_dir.mkdir(parents=True, exist_ok=True)
    img_path = inst_dir / "installer.img"

    expected_sha: str | None = None
    if sums_asset:
        sums_path = inst_dir / sums_asset["name"]
        download_file(sums_asset["browser_download_url"], sums_path, proxy, sums_asset["size"])
        for line in sums_path.read_text(encoding="utf-8", errors="replace").splitlines():
            parts = line.strip().split()
            if len(parts) >= 2 and parts[-1].lstrip("*") == "installer.img":
                expected_sha = parts[0].lower()
                break

    if img_path.is_file() and img_path.stat().st_size == img_asset["size"] and expected_sha and sha256_file(img_path) == expected_sha:
        print(f"  [跳过] 本地已有完整校验通过的 {img_path}")
    else:
        print(f"  正在下载 installer.img ({tag}) ...")
        download_file(img_asset["browser_download_url"], img_path, proxy, img_asset["size"])

    actual_sha = sha256_file(img_path)
    if expected_sha:
        if actual_sha != expected_sha:
            raise RuntimeError(f"installer.img SHA-256 校验失败! 实际={actual_sha} != 期望={expected_sha}")
        print(f"  ✅ installer.img SHA-256 校验完全一致 ({actual_sha[:16]}...)")
    else:
        print(f"  [完成] installer.img SHA-256: {actual_sha}")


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


def fetch_backup_apks(out_dir: Path, proxy: str | None, dry_run: bool) -> None:
    print("\n=== 2. 获取官方开源备选 APK（Shizuku / KernelSU-Next / Oplus-Multi-Root） ===")
    specs = [
        ("RikkaApps/Shizuku", "Shizuku.apk", "release", None),
        ("KernelSU-Next/KernelSU-Next", "KernelSU-Next.apk", "release", "spoofed"),
        ("touchscale/Oplus-Multi-Root", "Oplus-Multi-Root.apk", None, None),
    ]
    apk_dir = out_dir / "backup-apk"
    for repo, local_name, prefer, avoid in specs:
        try:
            rel = fetch_json(f"https://api.github.com/repos/{repo}/releases/latest", proxy)
            asset = pick_apk(rel.get("assets", []), prefer, avoid)
            if not asset:
                print(f"  ⚠️  {repo} ({rel.get('tag_name')}) 未找到 .apk 资产，已跳过")
                continue
            print(f"  {local_name:22s}: {repo} {rel['tag_name']} ({asset['size'] / (1024 * 1024):.2f} MiB)")
            if dry_run:
                continue
            dest = apk_dir / local_name
            if dest.is_file() and dest.stat().st_size == asset["size"]:
                try:
                    verify_apk(dest)
                    print(f"    [跳过] 本地已有完整 {dest.name}")
                    continue
                except Exception:
                    pass
            download_file(asset["browser_download_url"], dest, proxy, asset["size"])
            verify_apk(dest)
            print(f"    ✅ 下载并验证 ZIP 完整: {dest}")
        except Exception as exc:
            print(f"  ⚠️  获取 {repo} 失败（不影响核心流程，可手动访问 https://github.com/{repo}/releases ）: {exc}")


def main() -> None:
    parser = argparse.ArgumentParser(description="一键拉取并校验官方 installer.img 与开源备选 APK")
    parser.add_argument("--out", type=Path, default=Path("./work"), help="下载输出目录（默认 ./work）")
    parser.add_argument("--proxy", type=str, help="可选：手动指定代理地址（如 http://127.0.0.1:7890）")
    parser.add_argument("--installer-only", action="store_true", help="仅下载官方 installer.img，不下载开源备选 APK")
    parser.add_argument("--dry-run", action="store_true", help="只查询最新版本和下载链接，不写入文件")
    args = parser.parse_args()

    proxy = detect_proxy(args.proxy)
    print(f"使用代理: {proxy or '无（直连；如速度慢或失败请用 --proxy http://127.0.0.1:<端口>）'}\n")

    fetch_installer(args.out, proxy, args.dry_run)
    if not args.installer_only:
        fetch_backup_apks(args.out, proxy, args.dry_run)

    print("\n🎉 官方开源前置文件检查/准备完成！")
    print("提示：SM8750 (8E) 载荷已内置在 assets/8e-extracted/；若改用其他版本，可自行下载后用 scripts/extract_unlock_exe.py 静态解包。")


if __name__ == "__main__":
    main()
