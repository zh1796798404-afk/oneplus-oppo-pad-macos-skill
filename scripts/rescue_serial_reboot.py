#!/usr/bin/env python3
"""
平板安装器/更新器卡死 USB 串口优雅重启救援脚本（macOS / Linux）
================================================================
适用场景：
  平板处于 onepluspad-2pro-macos 的触控安装或在线更新界面（例如忘填代理导致
  卡在下载 `0.0 / 0.1 GiB`），且长按电源键无法重启时：
  通过 USB-C 数据线连回电脑，利用安装环境自带的 USB CDC 串口下发
  `sync; (sleep 1; reboot-bootloader) >/dev/null 2>&1 &`，
  优雅重启平板回到 Bootloader Fastboot。
"""

from __future__ import annotations

import argparse
import glob
import os
import platform
import shutil
import subprocess
import sys
import time


def find_serial_ports() -> list[str]:
    system = platform.system()
    if system == "Darwin":
        return sorted(glob.glob("/dev/cu.usbmodem*"))
    if system == "Linux":
        return sorted(glob.glob("/dev/ttyACM*"))
    return []


def send_reboot_bootloader(port: str, timeout: float = 20.0) -> None:
    import select
    import termios
    import tty

    fd = os.open(port, os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK)
    try:
        tty.setraw(fd)
        attrs = termios.tcgetattr(fd)
        attrs[4] = attrs[5] = termios.B115200
        termios.tcsetattr(fd, termios.TCSANOW, attrs)

        token = "R1"
        cmd = f"{token} sync; (sleep 1; reboot-bootloader) >/dev/null 2>&1 &\n".encode("ascii")
        deadline = time.monotonic() + timeout

        view = memoryview(cmd)
        while view:
            remaining = deadline - time.monotonic()
            if remaining <= 0 or not select.select([], [fd], [], remaining)[1]:
                raise TimeoutError("串口写入超时")
            view = view[os.write(fd, view) :]

        buf = b""
        started = False
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError("等待平板串口应答超时（平板可能已直接重启，请检查 fastboot devices）")
            if not select.select([fd], [], [], remaining)[0]:
                continue
            chunk = os.read(fd, 4096)
            if not chunk:
                break
            buf += chunk
            while b"\n" in buf:
                raw_line, buf = buf.split(b"\n", 1)
                line = raw_line.rstrip(b"\r")
                if line == f"BEGIN {token}".encode():
                    started = True
                elif started and line.startswith(f"END {token} ".encode()):
                    rc = int(line.split()[-1])
                    if rc != 0:
                        raise RuntimeError(f"平板串口返回非零状态码: {rc}")
                    print("  [OK] 平板已确认接收重启命令，正在安全重启回 Bootloader Fastboot...")
                    return
    finally:
        os.close(fd)


def wait_for_fastboot(timeout: int = 60) -> str | None:
    if not shutil.which("fastboot"):
        return None
    print(f"正在等待平板进入 Fastboot（最多 {timeout} 秒）...")
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        res = subprocess.run(["fastboot", "devices"], capture_output=True, text=True)
        for line in res.stdout.splitlines():
            parts = line.strip().split()
            if len(parts) >= 2 and parts[1] == "fastboot":
                return parts[0]
        time.sleep(2)
    return None


def main() -> None:
    parser = argparse.ArgumentParser(description="通过安装器 USB 串口将卡住的平板优雅重启回 Fastboot")
    parser.add_argument("--port", help="可选：手动指定串口设备路径（如 /dev/cu.usbmodemXXXX）")
    parser.add_argument("--no-wait", action="store_true", help="发送命令后不等待 fastboot devices")
    args = parser.parse_args()

    if platform.system() == "Windows":
        sys.exit(
            "Windows 暂不支持 POSIX termios 串口操作。\n"
            "替代方法：长按 电源键 + 音量下键 持续 12–15 秒直到黑屏并震动/亮出 Fastboot 界面，"
            "或使用 PuTTY / pyserial 连接设备管理器中的 USB 串行设备 (COMx, 115200) 发送：\n"
            "  R1 sync; (sleep 1; reboot-bootloader) >/dev/null 2>&1 &"
        )

    port = args.port
    if not port:
        ports = find_serial_ports()
        if not ports:
            sys.exit(
                "[未找到串口] 未检测到 /dev/cu.usbmodem* 或 /dev/ttyACM*。\n"
                "请确认平板正停在 macOS 安装/更新界面并用支持数据传输的 USB-C 线直连电脑。"
            )
        if len(ports) > 1:
            sys.exit(f"[多个串口] 检测到多个串口设备 {ports}，请用 --port 指定平板对应的那一个。")
        port = ports[0]

    print(f"使用串口: {port}")
    send_reboot_bootloader(port)

    if not args.no_wait:
        serial = wait_for_fastboot()
        if serial:
            print(f"\n🎉 救援成功！平板已回到 Bootloader Fastboot（序列号: {serial}）")
            print("现在可以运行 `python3 scripts/check_environment_and_device.py` 核对状态并重新启动安装器。")
        else:
            print("\n⚠️  暂未自动检测到 fastboot 设备，请手动运行 `fastboot devices` 确认。")


if __name__ == "__main__":
    main()
