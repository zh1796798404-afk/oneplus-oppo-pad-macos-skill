#!/usr/bin/env python3
"""
一加平板 2 Pro (OPD2413) / OPPO Pad 4 Pro (OPD2409)
跨平台环境与设备只读体检脚本（macOS / Windows / Linux）
================================================================
纯只读检查，绝不写入或修改平板任何分区。

退出码：0 = 无阻断项；1 = 存在阻断项（见末尾汇总，Agent 必须遵守）。
检查项：
  1. 本机 Python / adb / fastboot 环境
  2. 本机局域网 IP 与 HTTP 代理端口局域网可达性（供平板 Wi-Fi 屏高速下载）
  3. 可选校验本地 installer.img：必须与可信 SHA-256（--expected-sha256 / 同级
     PREBUILT-SHA256SUMS / 已知钉住版本）一致，仅打印哈希不算验证通过
  4. 已连接平板的 ADB 状态（机型白名单、共享 ColorOS/Android 版本硬门禁、A/B 槽位、OEM 解锁）
  5. 已连接平板的 Fastboot 三项硬指标（精确解析 is-userspace / current-slot / unlocked）
"""

from __future__ import annotations

import argparse
import hashlib
import os
import platform
import re
import shutil
import socket
import subprocess
import sys
import urllib.error
import urllib.request
from pathlib import Path

from pad_common import (  # noqa: E402
    CheckError,
    FLASH_ALLOWED_MODELS,
    INSTALLER_COMPATIBLE_MODELS,
    check_os_version,
    normalize_sha256,
    parse_fastboot_vars,
    parse_sha256sum_manifest,
)

SUPPORTED_MODELS = {
    "OPD2413": "一加平板 2 Pro (OnePlus Pad 2 Pro) — 支持解锁/刷写",
    "OPD2409": "OPPO Pad 4 Pro — 支持解锁/刷写",
    "OPD2415": "OnePlus Pad 3 — 仅上游 installer.img 兼容；不在本 skill 的解锁/刷写白名单内",
}

# 经官方 GitHub Release 的 PREBUILT-SHA256SUMS 核对过的 installer.img；用于离线交叉校验。
PINNED_INSTALLER_SHA256 = {
    "03c5cf4582ede520682f8ba51f135dd3af06bcf04d93bc46b5170aef1fe27802": "v1.0.1",
}
EXPECTED_PREBUILT_SUMS_NAME = "PREBUILT-SHA256SUMS"
OFFICIAL_INSTALLER_NAME = "installer.img"

ISSUES: list[str] = []
WARNINGS: list[str] = []


def issue(message: str) -> None:
    ISSUES.append(message)


def warning(message: str) -> None:
    WARNINGS.append(message)


def run_cmd(cmd: list[str], timeout: int = 15) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def detect_lan_ip() -> str | None:
    for target in (("223.5.5.5", 53), ("8.8.8.8", 80)):
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
                s.settimeout(1.0)
                s.connect(target)
                ip = s.getsockname()[0]
                if ip and not ip.startswith("127."):
                    return ip
        except OSError:
            continue
    return None


def detect_proxy_port(explicit_port: int | None) -> int | None:
    if explicit_port:
        return explicit_port
    for env_key in ("HTTPS_PROXY", "https_proxy", "HTTP_PROXY", "http_proxy", "ALL_PROXY"):
        val = os.environ.get(env_key, "")
        m = re.search(r":(\d{2,5})(?:/|$)", val)
        if m:
            return int(m.group(1))
    system = platform.system()
    if system == "Darwin":
        try:
            out = run_cmd(["scutil", "--proxy"]).stdout
            m_en = re.search(r"HTTPEnable\s*:\s*1", out)
            m_port = re.search(r"HTTPPort\s*:\s*(\d+)", out)
            if m_en and m_port:
                return int(m_port.group(1))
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
                m = re.search(r":(\d{2,5})", str(server))
                if m:
                    return int(m.group(1))
        except Exception:
            pass
    return None


def tcp_reachable(host: str, port: int, timeout: float = 2.0) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def test_http_via_proxy(proxy_url: str, target_url: str) -> tuple[bool, str]:
    opener = urllib.request.build_opener(
        urllib.request.ProxyHandler({"http": proxy_url, "https": proxy_url})
    )
    req = urllib.request.Request(target_url, method="GET", headers={"User-Agent": "curl/8.0"})
    try:
        with opener.open(req, timeout=8) as resp:
            return True, f"HTTP {resp.status} 可达"
    except urllib.error.HTTPError as exc:
        if exc.code in (401, 403, 404):
            return True, f"HTTP {exc.code}（服务端正常响应，链路可达）"
        return False, f"HTTP {exc.code}"
    except Exception as exc:
        return False, str(exc)


def check_host_env(proxy_port_arg: int | None, test_proxy_net: bool) -> None:
    print("============================================================")
    print("1. 宿主机环境与局域网代理体检")
    print("============================================================")
    print(f"  操作系统:   {platform.system()} {platform.release()} ({platform.machine()})")
    print(f"  Python:     {platform.python_version()}")
    if sys.version_info < (3, 8):
        print("  ❌ Python 版本过低，需要 Python 3.8 或更高（推荐 3.9+）")
        issue("Python < 3.8")
    else:
        print("  [OK] Python 版本满足 >=3.8 要求")

    for tool in ("adb", "fastboot"):
        path = shutil.which(tool)
        if not path:
            print(f"  {tool:10s}: ❌ 未安装")
            issue(f"缺少 {tool}（请安装 Android SDK Platform-Tools）")
        else:
            ver = ""
            try:
                out = run_cmd([tool, "--version"]).stdout.splitlines()
                ver = f" ({out[0].strip()})" if out else ""
            except Exception:
                pass
            print(f"  {tool:10s}: ✅ {path}{ver}")

    lan_ip = detect_lan_ip()
    proxy_port = detect_proxy_port(proxy_port_arg)
    if lan_ip and proxy_port:
        local_ok = tcp_reachable("127.0.0.1", proxy_port)
        lan_ok = tcp_reachable(lan_ip, proxy_port)
        print(f"  本机局域网代理: {lan_ip}:{proxy_port}")
        print(f"    - 本机回环 127.0.0.1:{proxy_port}: {'✅ 正常' if local_ok else '❌ 未监听'}")
        print(
            f"    - 局域网地址 {lan_ip}:{proxy_port}: "
            + ("✅ 局域网可达（可直接填进平板 Wi-Fi 屏 HTTP 代理！）" if lan_ok else "❌ 局域网不可达（请在代理软件设置开启 Allow LAN / 允许局域网连接）")
        )
        if not local_ok:
            warning(f"代理端口 127.0.0.1:{proxy_port} 未监听")
        elif not lan_ok:
            warning(f"代理端口 {lan_ip}:{proxy_port} 局域网不可达（未开启 Allow LAN 或被防火墙拦截）")
        if test_proxy_net and local_ok:
            px = f"http://127.0.0.1:{proxy_port}"
            gh_ok = 0
            last_gh_msg = ""
            for _ in range(3):
                ok, detail = test_http_via_proxy(px, "https://api.github.com")
                if ok:
                    gh_ok += 1
                last_gh_msg = detail
            if gh_ok == 3:
                print(f"    - 经代理连续 3 次测 GitHub API: ✅ 3/3 稳定 ({last_gh_msg})")
            else:
                print(
                    f"    - 经代理连续 3 次测 GitHub API: ⚠️ 仅 {gh_ok}/3 成功（最后结果: {last_gh_msg}）"
                    " -> 极易导致平板卡 0 KB！请在代理软件切「全局模式」并换一条稳定单节点后复测。"
                )
                warning(f"经代理连续 3 次测 GitHub API 仅 {gh_ok}/3 成功")
            ok_apple, detail_apple = test_http_via_proxy(px, "https://updates.cdn-apple.com")
            print(f"    - 经代理测 Apple CDN: {'✅ ' + detail_apple if ok_apple else '⚠️ ' + detail_apple}")
    else:
        print(f"  本机局域网代理: 未检测到（LAN_IP={lan_ip or '无'}, PROXY_PORT={proxy_port or '无'}）")
        print("    提示：刷机下载 13 GiB macOS 时建议电脑开代理并允许局域网连接，再加 --proxy-port <端口> 复测。")
        warning("未检测到可用的局域网 HTTP 代理（强烈建议配置以保证 13 GiB 下载稳定）")


def find_sums_file(installer_path: Path, sums_arg: Path | None) -> Path | None:
    if sums_arg is not None:
        return sums_arg if sums_arg.is_file() else None
    candidates = [
        installer_path.parent / EXPECTED_PREBUILT_SUMS_NAME,
        installer_path.parent / "SHA256SUMS",
        installer_path.parent / "installer.img.sha256",
    ]
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    return None


def resolve_expected_installer_sha256(
    installer_path: Path, sums_arg: Path | None, expected_arg: str | None
) -> tuple[str | None, str]:
    if expected_arg:
        try:
            return normalize_sha256(expected_arg), "--expected-sha256"
        except CheckError as exc:
            issue(f"installer 期望哈希参数非法: {exc}")
            return None, "invalid"
    if sums_arg is not None and not sums_arg.is_file():
        issue(f"指定的校验清单不存在: {sums_arg}")
        return None, "missing-manifest"
    sums_file = find_sums_file(installer_path, sums_arg)
    if sums_file is None:
        return None, "未找到 PREBUILT-SHA256SUMS / SHA256SUMS / .sha256，也未传 --expected-sha256"
    try:
        entries = parse_sha256sum_manifest(sums_file.read_text(encoding="utf-8", errors="replace"))
    except OSError as exc:
        return None, f"读取校验清单失败: {exc}"
    expected = entries.get(OFFICIAL_INSTALLER_NAME) or entries.get(installer_path.name)
    if not expected:
        return None, f"校验清单 {sums_file} 中没有 installer.img 条目"
    return expected, str(sums_file)


def check_installer(
    installer_path: Path | None, sums_arg: Path | None = None, expected_arg: str | None = None
) -> bool | None:
    if not installer_path:
        return None
    print("\n============================================================")
    print("2. 校验本地 installer.img")
    print("============================================================")
    if not installer_path.is_file():
        print(f"  ❌ 文件不存在: {installer_path}")
        issue(f"installer.img 不存在: {installer_path}")
        return False
    size = installer_path.stat().st_size
    digest = sha256_file(installer_path)
    print(f"  路径:   {installer_path}")
    print(f"  大小:   {size:,} 字节 ({size / (1024 * 1024):.2f} MiB)")
    print(f"  SHA256: {digest}")

    expected, source = resolve_expected_installer_sha256(installer_path, sums_arg, expected_arg)
    if expected is None:
        # Offline/manual download: the repository's pinned digest is itself a
        # trusted baseline even when no release checksum file sits next to it.
        if source != "invalid" and digest in PINNED_INSTALLER_SHA256:
            if size < 50 * 1024 * 1024:
                print("  ❌ 文件体积偏小，视为截断/异常。")
                issue("installer.img 体积偏小")
                return False
            print(f"  ✅ SHA-256 与仓库钉住的 {PINNED_INSTALLER_SHA256[digest]} 版本直接匹配（无需同级清单）。")
            return True
        print(f"  ❌ 无法验证 installer.img：{source}")
        print("     请用 fetch_official_assets.py 下载（会保存 PREBUILT-SHA256SUMS），或显式传 --expected-sha256 <可信值>。")
        issue(f"installer.img 未完成哈希验证: {source}")
        return False
    if size < 50 * 1024 * 1024:
        print("  ❌ 文件体积偏小（官方 installer.img 约 96 MiB），视为截断/异常。")
        issue("installer.img 体积偏小")
        return False
    if digest.casefold() != expected.casefold():
        print(f"  ❌ SHA-256 不匹配！期望 {expected}（来源: {source}）")
        issue("installer.img SHA-256 不匹配")
        return False
    pinned_tag = PINNED_INSTALLER_SHA256.get(digest)
    if pinned_tag:
        print(f"  ✅ SHA-256 匹配官方清单且与仓库钉住的 {pinned_tag} 版本一致。")
    else:
        print(f"  ✅ SHA-256 与提供的清单一致（来源: {source}）。")
        print("     提示：该哈希不是仓库内置钉住值；仅代表与同次下载的清单匹配，请确认来源可信。")
    return True


def check_adb() -> None:
    print("\n============================================================")
    print("3. 检测 ADB 设备（Android 开机状态）")
    print("============================================================")
    if not shutil.which("adb"):
        print("  跳过：未安装 adb。")
        return
    try:
        res = run_cmd(["adb", "devices"])
    except Exception as exc:
        print(f"  ❌ 执行 adb devices 失败: {exc}")
        issue("adb devices 执行失败")
        return
    lines = [l.strip() for l in res.stdout.splitlines()[1:] if l.strip()]
    if not lines:
        print("  当前无 ADB 设备连接。")
        return

    for line in lines:
        parts = line.split()
        serial, state = parts[0], parts[1] if len(parts) > 1 else "unknown"
        print(f"  发现设备: {serial} [{state}]")
        if state == "unauthorized":
            print("    ⚠️  未授权！请在平板屏幕上勾选「一律允许」并点击确定。")
            warning(f"ADB 设备 {serial} 未授权")
            continue
        if state != "device":
            print(f"    ⚠️  ADB 状态为 {state}，无法继续读取设备信息。")
            warning(f"ADB 设备 {serial} 状态为 {state}")
            continue

        def prop(name: str) -> str:
            try:
                return run_cmd(["adb", "-s", serial, "shell", "getprop", name], timeout=20).stdout.strip()
            except Exception:
                return ""

        model = prop("ro.product.model")
        market = prop("ro.product.marketname")
        android_rel = prop("ro.build.version.release")
        display_id = prop("ro.build.display.id")
        ota_ver = prop("ro.build.version.ota")
        oplusrom = prop("ro.build.version.oplusrom")
        slot = prop("ro.boot.slot_suffix")
        oem_unlock = prop("sys.oem_unlock_allowed")
        prjname = prop("ro.boot.prjname")
        uname_r = run_cmd(["adb", "-s", serial, "shell", "uname", "-r"], timeout=20).stdout.strip()

        print(f"    机型代号:    {model} -> {SUPPORTED_MODELS.get(model, '❌ 未知/不在支持列表中')}")
        print(f"    产品名称:    {market} (prjname={prjname or '未知'})")
        print(f"    系统版本:    Android {android_rel} / oplusrom={oplusrom or '(空)'} / display={display_id or '(空)'}")
        print(f"    完整版本号:  {display_id or '(空)'} | OTA: {ota_ver or '(空)'}")
        print(f"    内核版本:    {uname_r}")
        print(f"    当前活动槽:  {slot or '(空)'}")
        print(f"    OEM 解锁:    {'✅ 已开启 (1)' if oem_unlock == '1' else '⚠️ 未开启（请到开发者选项开启 OEM 解锁）'}")

        if model not in FLASH_ALLOWED_MODELS:
            if model in INSTALLER_COMPATIBLE_MODELS:
                print(f"    ⛔ {model} 不在本 skill 的解锁/刷写白名单 {sorted(FLASH_ALLOWED_MODELS)} 内（仅上游安装器兼容）。")
            else:
                print("    ⛔ 机型不在支持列表中，禁止继续解锁/刷写。")
            issue(f"ADB 设备机型不受支持: {model!r}")
        else:
            print(f"    ✅ 机型在解锁/刷写白名单内: {model}")

        os_ok, os_detail = check_os_version(android_rel, oplusrom, display_id, ota_ver)
        if os_ok:
            print(f"    ✅ 版本门禁通过: {os_detail}")
        else:
            print(f"    🛑 [严重拦截] {os_detail}")
            print("       请立即停止：ColorOS 17+ 会封锁 Bootloader Fastboot；未知/其他版本也不在已验证范围。")
            issue(f"ADB 设备版本门禁拦截: {os_detail}")

        if slot == "_b":
            print("\n    ⚠️  [重要提醒] 当前处于 B 槽 (_b)！")
            print("       严禁使用 fastboot --set-active=a 强切！")
            print("       请先在原厂安卓用同版本完整全量包走「本地安装」切回 A 槽（见 references/slot-b-to-slot-a.md）。")
            issue("ADB 设备处于 B 槽")
        elif slot == "_a":
            print("    ✅ 活动槽检查通过：当前处于 A 槽 (_a)。")
        else:
            print("    ⛔ 无法读取当前活动槽（空值/异常），按未知状态阻断。")
            issue("ADB 设备活动槽未知")

        if oem_unlock != "1":
            warning(f"ADB 设备 {serial} 的 OEM 解锁开关未开启")


def check_fastboot(installer_path: Path | None, installer_verified: bool | None) -> None:
    print("\n============================================================")
    print("4. 检测 Fastboot 设备与刷机前 3 项硬指标")
    print("============================================================")
    if not shutil.which("fastboot"):
        print("  跳过：未安装 fastboot。")
        return
    try:
        res = run_cmd(["fastboot", "devices"])
    except Exception as exc:
        print(f"  ❌ 执行 fastboot devices 失败: {exc}")
        issue("fastboot devices 执行失败")
        return
    lines = [l.strip() for l in res.stdout.splitlines() if l.strip()]
    if not lines:
        print("  当前无 Fastboot 设备连接。")
        print("  提示：若平板在安卓里，可运行 `adb reboot bootloader`，或关机后按住 电源键+音量下键 约 10 秒进入。")
        return

    for line in lines:
        parts = line.split()
        serial = parts[0]
        print(f"  发现 Fastboot 设备: {serial}")

        def getvar(var: str) -> str | None:
            try:
                out = run_cmd(["fastboot", "-s", serial, "getvar", var], timeout=30)
            except Exception:
                return None
            return parse_fastboot_vars(out.stdout + "\n" + out.stderr).get(var.lower())

        is_userspace = getvar("is-userspace")
        cur_slot = getvar("current-slot")
        unlocked = getvar("unlocked")

        u_ok = is_userspace is not None and is_userspace.lower() == "no"
        s_ok = cur_slot is not None and cur_slot.lower() == "a"
        l_ok = unlocked is not None and unlocked.lower() == "yes"

        def show(value: str | None) -> str:
            return value if value is not None else "(读取失败/缺失)"

        print(f"    is-userspace : {show(is_userspace):14s} {'✅ 正常 (Bootloader Fastboot)' if u_ok else '❌ 必须精确为 no（若为 yes 是 fastbootd；缺失/异常同样阻断）'}")
        print(f"    current-slot : {show(cur_slot):14s} {'✅ 正常 (A 槽)' if s_ok else '❌ 必须精确为 a（禁止 --set-active=a 强切，请走同版本全量包切回 A 槽）'}")
        print(f"    unlocked     : {show(unlocked):14s} {'✅ 已解锁' if l_ok else '❌ 未解锁或无法确认（请先完成阶段 3 解锁）'}")

        if u_ok and s_ok and l_ok:
            print("\n  ✅ 3 项硬指标全部精确通过。")
            if installer_verified is True and installer_path is not None:
                img_str = f'"{installer_path}"' if any(c.isspace() for c in str(installer_path)) else str(installer_path)
                print("  现在可以执行下面这条唯一的启动命令：")
                print(f"     fastboot -s {serial} boot {img_str}")
            elif installer_path is not None:
                print("  ⛔ 但 installer.img 未通过哈希验证，不能给出可执行的 fastboot boot 命令。")
            else:
                print("  ⚠️  未提供 --installer，无法给出可执行的 fastboot boot 命令。先下载并用 --installer 指向已验证的 installer.img。")
            print("  注意：boot 前请再次确认平板仍为同一设备且电量充足；进入安装器后立即改插原装充电器。")
        else:
            print("\n  ⛔ 尚有硬指标未通过/无法确认，禁止执行 fastboot boot！")
            issue(f"Fastboot 设备 {serial} 三项硬指标未全部通过")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="一加平板 2 Pro / OPPO Pad 4 Pro 跨平台只读体检工具")
    parser.add_argument("--installer", type=Path, help="可选：本地官方 installer.img 路径")
    parser.add_argument("--installer-sums", type=Path, help="可选：PREBUILT-SHA256SUMS 路径（默认自动找 installer 同级）")
    parser.add_argument("--expected-sha256", help="可选：直接提供可信的 installer.img SHA-256")
    parser.add_argument("--proxy-port", type=int, help="可选：手动指定本机代理端口（如 7890 / 12000）")
    parser.add_argument("--test-net", action="store_true", help="可选：顺便通过代理实测 GitHub 与 Apple CDN 连通性")
    return parser


def main() -> int:
    ISSUES.clear()
    WARNINGS.clear()
    args = build_parser().parse_args()

    check_host_env(args.proxy_port, args.test_net)
    installer_ok = check_installer(args.installer, args.installer_sums, args.expected_sha256)
    check_adb()
    check_fastboot(args.installer, installer_ok)

    print("\n============================================================")
    print("体检汇总")
    print("============================================================")
    print(f"  阻断项: {len(ISSUES)}    提醒项: {len(WARNINGS)}")
    for item in ISSUES:
        print(f"  ⛔ {item}")
    for item in WARNINGS:
        print(f"  ⚠️  {item}")
    if ISSUES:
        print("\n⛔ 存在阻断项：不要继续刷写/解锁，先按上面提示处理。退出码 1。")
        return 1
    print("\n✅ 体检完成：未发现阻断项（提醒项仍请阅读）。退出码 0。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
