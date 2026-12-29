#!/usr/bin/env python3
"""
一加平板 2 Pro (OPD2413) / OPPO Pad 4 Pro (OPD2409)
跨平台环境与设备只读体检脚本（macOS / Windows / Linux）
================================================================
纯只读检查，绝不写入或修改平板任何分区。
检查项：
  1. 本机 Python / adb / fastboot 环境
  2. 本机局域网 IP 与 HTTP 代理端口局域网可达性（供平板 Wi-Fi 屏高速下载）
  3. 可选校验本地 installer.img 文件大小与 SHA-256
  4. 已连接平板的 ADB 状态（机型白名单、ColorOS 17 拦截、A/B 槽位、OEM 解锁）
  5. 已连接平板的 Fastboot 三项硬指标（is-userspace / current-slot / unlocked）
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

SUPPORTED_MODELS = {
    "OPD2413": "一加平板 2 Pro (OnePlus Pad 2 Pro)",
    "OPD2409": "OPPO Pad 4 Pro",
    "OPD2415": "OnePlus Pad 3（安装器兼容，BL 解锁请核对对应地区固件）",
}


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
        # CDN 根路径返回 403/404 代表 TLS 握手与服务端响应均正常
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

    for tool in ("adb", "fastboot"):
        path = shutil.which(tool)
        if not path:
            print(f"  {tool:10s}: ❌ 未安装")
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
            ok_apple, detail_apple = test_http_via_proxy(px, "https://updates.cdn-apple.com")
            print(f"    - 经代理测 Apple CDN: {'✅ ' + detail_apple if ok_apple else '⚠️ ' + detail_apple}")
    else:
        print(f"  本机局域网代理: 未检测到（LAN_IP={lan_ip or '无'}, PROXY_PORT={proxy_port or '无'}）")
        print("    提示：刷机下载 13 GiB macOS 时建议电脑开代理并允许局域网连接，再加 --proxy-port <端口> 复测。")


def check_installer(installer_path: Path | None) -> None:
    if not installer_path:
        return
    print("\n============================================================")
    print("2. 校验本地 installer.img")
    print("============================================================")
    if not installer_path.is_file():
        print(f"  ❌ 文件不存在: {installer_path}")
        return
    size = installer_path.stat().st_size
    digest = sha256_file(installer_path)
    print(f"  路径:   {installer_path}")
    print(f"  大小:   {size:,} 字节 ({size / (1024 * 1024):.2f} MiB)")
    print(f"  SHA256: {digest}")
    if size < 50 * 1024 * 1024:
        print("  ⚠️  文件体积偏小（官方 installer.img 通常约 96 MiB），请核对是否下载截断！")


def check_adb() -> None:
    print("\n============================================================")
    print("3. 检测 ADB 设备（Android 开机状态）")
    print("============================================================")
    if not shutil.which("adb"):
        print("  跳过：未安装 adb。")
        return
    res = run_cmd(["adb", "devices"])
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
            continue
        if state != "device":
            continue

        def prop(name: str) -> str:
            return run_cmd(["adb", "-s", serial, "shell", "getprop", name]).stdout.strip()

        model = prop("ro.product.model")
        market = prop("ro.product.marketname")
        android_rel = prop("ro.build.version.release")
        display_id = prop("ro.build.display.id")
        ota_ver = prop("ro.build.version.ota")
        coloros_ver = prop("ro.build.version.oplusrom")
        slot = prop("ro.boot.slot_suffix")
        oem_unlock = prop("sys.oem_unlock_allowed")
        prjname = prop("ro.boot.prjname")
        uname_r = run_cmd(["adb", "-s", serial, "shell", "uname", "-r"]).stdout.strip()

        print(f"    机型代号:    {model} -> {SUPPORTED_MODELS.get(model, '❌ 未知/不在支持列表中')}")
        print(f"    产品名称:    {market} (prjname={prjname or '未知'})")
        print(f"    系统版本:    Android {android_rel} / {coloros_ver or display_id}")
        print(f"    完整版本号:  {display_id} | OTA: {ota_ver}")
        print(f"    内核版本:    {uname_r}")
        print(f"    当前活动槽:  {slot or '(未知)'}")
        print(f"    OEM 解锁:    {'✅ 已开启 (1)' if oem_unlock == '1' else '⚠️ 未开启（请到开发者选项开启 OEM 解锁）'}")

        # ColorOS 17 红色拦截
        ver_blob = f"{android_rel} {coloros_ver} {display_id} {ota_ver}".lower()
        if (
            android_rel.startswith("17")
            or "coloros17" in ver_blob
            or "v17." in ver_blob
            or "_17." in ver_blob
            or ".f." in ver_blob
        ):
            print("\n    🛑 [严重拦截] 检测到疑似 ColorOS 17 / Android 17！")
            print("       ColorOS 17 封锁了 Bootloader Fastboot，请立即停止，切勿强行解锁或刷机！")

        # B 槽警告
        if slot == "_b":
            print("\n    ⚠️  [重要提醒] 当前处于 B 槽 (_b)！")
            print("       严禁使用 fastboot --set-active=a 强切！")
            print("       请先在原厂安卓用同版本完整全量包走「本地安装」切回 A 槽（见 references/slot-b-to-slot-a.md）。")
        elif slot == "_a":
            print("    ✅ 活动槽检查通过：当前处于 A 槽 (_a)。")


def check_fastboot(installer_path: Path | None) -> None:
    print("\n============================================================")
    print("4. 检测 Fastboot 设备与刷机前 3 项硬指标")
    print("============================================================")
    if not shutil.which("fastboot"):
        print("  跳过：未安装 fastboot。")
        return
    res = run_cmd(["fastboot", "devices"])
    lines = [l.strip() for l in res.stdout.splitlines() if l.strip()]
    if not lines:
        print("  当前无 Fastboot 设备连接。")
        print("  提示：若平板在安卓里，可运行 `adb reboot bootloader`，或关机后按住 电源键+音量下键 约 10 秒进入。")
        return

    for line in lines:
        parts = line.split()
        serial = parts[0]
        print(f"  发现 Fastboot 设备: {serial}")

        def getvar(var: str) -> str:
            out = run_cmd(["fastboot", "-s", serial, "getvar", var])
            combined = out.stdout + "\n" + out.stderr
            m = re.search(rf"{re.escape(var)}\s*:\s*(\S+)", combined, re.IGNORECASE)
            return m.group(1).strip() if m else "(读取失败)"

        is_userspace = getvar("is-userspace")
        cur_slot = getvar("current-slot")
        unlocked = getvar("unlocked")

        u_ok = is_userspace.lower() == "no"
        s_ok = cur_slot.lower() == "a"
        l_ok = unlocked.lower() == "yes"

        print(f"    is-userspace : {is_userspace:10s} {'✅ 正常 (Bootloader Fastboot)' if u_ok else '❌ 必须为 no（当前处于 fastbootd，请先 fastboot reboot bootloader）'}")
        print(f"    current-slot : {cur_slot:10s} {'✅ 正常 (A 槽)' if s_ok else '❌ 必须为 a（禁止 --set-active=a 强切，请走同版本全量包切回 A 槽）'}")
        print(f"    unlocked     : {unlocked:10s} {'✅ 已解锁' if l_ok else '❌ 未解锁（请先完成阶段 3 解锁）'}")

        if u_ok and s_ok and l_ok:
            img_str = f'"{installer_path}"' if installer_path else "/path/to/installer.img"
            print("\n  🎉 3 项硬指标全部通过！现在可以执行下面这条命令启动平板 macOS 安装器：")
            print(f"     fastboot -s {serial} boot {img_str}")
        else:
            print("\n  ⛔ 尚有硬指标未通过，请按上面提示处理后再执行 fastboot boot！")


def main() -> None:
    parser = argparse.ArgumentParser(description="一加平板 2 Pro / OPPO Pad 4 Pro 跨平台只读体检工具")
    parser.add_argument("--installer", type=Path, help="可选：本地官方 installer.img 路径")
    parser.add_argument("--proxy-port", type=int, help="可选：手动指定本机代理端口（如 7890 / 12000）")
    parser.add_argument("--test-net", action="store_true", help="可选：顺便通过代理实测 GitHub 与 Apple CDN 连通性")
    args = parser.parse_args()

    check_host_env(args.proxy_port, args.test_net)
    check_installer(args.installer)
    check_adb()
    check_fastboot(args.installer)


if __name__ == "__main__":
    main()
