#!/usr/bin/env python3
"""
平板安装器/更新器卡死 USB 串口优雅重启救援脚本（Windows / macOS / Linux 全支持）
================================================================================
适用场景：
  平板处于 onepluspad-2pro-macos 的触控安装或在线更新界面（例如忘填代理导致
  卡在下载 `0.0 / 0.1 GiB`），且长按电源键无法重启时：
  通过 USB-C 数据线连回电脑，利用安装环境自带的 USB CDC 串口下发
  `sync; (sleep 1; reboot-bootloader) >/dev/null 2>&1 &`，
  优雅重启平板回到 Bootloader Fastboot。

零第三方依赖：
  - Windows：原生 Win32 API (ctypes kernel32) 操作 COMx 串口
  - macOS / Linux：原生 POSIX termios 操作 /dev/cu.usbmodem* 或 /dev/ttyACM*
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
    if system == "Windows":
        ports: list[str] = []
        try:
            import winreg  # type: ignore

            key = winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"HARDWARE\DEVICEMAP\SERIALCOMM")
            i = 0
            while True:
                try:
                    name, val, _ = winreg.EnumValue(key, i)
                    i += 1
                    val_str = str(val).strip()
                    if val_str.upper().startswith("COM"):
                        # 优先识别 USB 虚拟串口 (USBSER)
                        ports.append((0 if "USBSER" in name.upper() else 1, val_str))
                except OSError:
                    break
            winreg.CloseKey(key)
        except Exception:
            return []
        ports.sort()
        return [p[1] for p in ports]
    return []


def send_reboot_windows(port: str, timeout: float = 20.0) -> None:
    import ctypes
    from ctypes import wintypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

    GENERIC_READ = 0x80000000
    GENERIC_WRITE = 0x40000000
    OPEN_EXISTING = 3
    INVALID_HANDLE_VALUE = wintypes.HANDLE(-1).value

    class DCB(ctypes.Structure):
        _fields_ = [
            ("DCBlength", wintypes.DWORD),
            ("BaudRate", wintypes.DWORD),
            ("fBits", wintypes.DWORD),
            ("wReserved", wintypes.WORD),
            ("XonLim", wintypes.WORD),
            ("XoffLim", wintypes.WORD),
            ("ByteSize", wintypes.BYTE),
            ("Parity", wintypes.BYTE),
            ("StopBits", wintypes.BYTE),
            ("XonChar", ctypes.c_char),
            ("XoffChar", ctypes.c_char),
            ("ErrorChar", ctypes.c_char),
            ("EofChar", ctypes.c_char),
            ("EvtChar", ctypes.c_char),
            ("wReserved1", wintypes.WORD),
        ]

    class COMMTIMEOUTS(ctypes.Structure):
        _fields_ = [
            ("ReadIntervalTimeout", wintypes.DWORD),
            ("ReadTotalTimeoutMultiplier", wintypes.DWORD),
            ("ReadTotalTimeoutConstant", wintypes.DWORD),
            ("WriteTotalTimeoutMultiplier", wintypes.DWORD),
            ("WriteTotalTimeoutConstant", wintypes.DWORD),
        ]

    dev_path = rf"\\.\{port}" if not port.startswith("\\\\.\\") else port

    # IMPORTANT: declare Win64 prototypes explicitly. Without argtypes/restype,
    # ctypes assumes c_int and truncates 64-bit HANDLEs, which both breaks real
    # handles and makes the INVALID_HANDLE_VALUE check unreliable.
    kernel32.CreateFileW.argtypes = [
        wintypes.LPCWSTR,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.LPVOID,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.HANDLE,
    ]
    kernel32.CreateFileW.restype = wintypes.HANDLE
    kernel32.GetCommState.argtypes = [wintypes.HANDLE, ctypes.POINTER(DCB)]
    kernel32.GetCommState.restype = wintypes.BOOL
    kernel32.SetCommState.argtypes = [wintypes.HANDLE, ctypes.POINTER(DCB)]
    kernel32.SetCommState.restype = wintypes.BOOL
    kernel32.SetCommTimeouts.argtypes = [wintypes.HANDLE, ctypes.POINTER(COMMTIMEOUTS)]
    kernel32.SetCommTimeouts.restype = wintypes.BOOL
    kernel32.WriteFile.argtypes = [
        wintypes.HANDLE,
        wintypes.LPCVOID,
        wintypes.DWORD,
        ctypes.POINTER(wintypes.DWORD),
        wintypes.LPVOID,
    ]
    kernel32.WriteFile.restype = wintypes.BOOL
    kernel32.ReadFile.argtypes = [
        wintypes.HANDLE,
        wintypes.LPVOID,
        wintypes.DWORD,
        ctypes.POINTER(wintypes.DWORD),
        wintypes.LPVOID,
    ]
    kernel32.ReadFile.restype = wintypes.BOOL
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.CloseHandle.restype = wintypes.BOOL

    # When restype is wintypes.HANDLE (c_void_p), failure is the all-ones pointer.
    handle = kernel32.CreateFileW(dev_path, GENERIC_READ | GENERIC_WRITE, 0, None, OPEN_EXISTING, 0, None)
    if handle == INVALID_HANDLE_VALUE:
        err = ctypes.get_last_error()
        raise OSError(f"无法打开串口 {port} (Win32 error {err})，请检查是否被其他串口软件占用")

    try:
        dcb = DCB()
        dcb.DCBlength = ctypes.sizeof(DCB)
        if not kernel32.GetCommState(handle, ctypes.byref(dcb)):
            raise OSError(f"GetCommState 失败 (error {ctypes.get_last_error()})")
        dcb.BaudRate = 115200
        dcb.ByteSize = 8
        dcb.Parity = 0
        dcb.StopBits = 0
        dcb.fBits |= 1  # fBinary = TRUE
        if not kernel32.SetCommState(handle, ctypes.byref(dcb)):
            raise OSError(f"SetCommState 失败 (error {ctypes.get_last_error()})")

        timeouts = COMMTIMEOUTS(50, 0, 500, 0, 5000)
        if not kernel32.SetCommTimeouts(handle, ctypes.byref(timeouts)):
            raise OSError(f"SetCommTimeouts 失败 (error {ctypes.get_last_error()})")

        token = "R1"
        cmd = f"{token} sync; (sleep 1; reboot-bootloader) >/dev/null 2>&1 &\n".encode("ascii")
        cmd_buf = ctypes.create_string_buffer(cmd, len(cmd))
        written = wintypes.DWORD(0)
        if not kernel32.WriteFile(handle, cmd_buf, len(cmd), ctypes.byref(written), None) or written.value != len(cmd):
            raise OSError(f"串口写入失败 (error {ctypes.get_last_error()})")

        deadline = time.monotonic() + timeout
        buf = b""
        started = False
        read_buf = ctypes.create_string_buffer(4096)
        nread = wintypes.DWORD(0)
        while time.monotonic() < deadline:
            ok = kernel32.ReadFile(handle, read_buf, 4096, ctypes.byref(nread), None)
            if not ok:
                break
            if nread.value == 0:
                continue
            buf += read_buf.raw[: nread.value]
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
        raise TimeoutError("等待平板串口应答超时（平板可能已直接重启，请检查 fastboot devices）")
    finally:
        kernel32.CloseHandle(handle)


def send_reboot_posix(port: str, timeout: float = 20.0) -> None:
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
            try:
                chunk = os.read(fd, 4096)
            except BlockingIOError:
                continue
            except OSError as exc:
                raise TimeoutError(
                    "读取串口时设备断开（平板可能已直接重启，请检查 fastboot devices）"
                ) from exc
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
    parser = argparse.ArgumentParser(description="通过安装器 USB 串口将卡住的平板优雅重启回 Fastboot（Win/Mac/Linux 通用）")
    parser.add_argument("--port", help="可选：手动指定串口设备路径（Windows 如 COM5，macOS 如 /dev/cu.usbmodemXXXX，Linux 如 /dev/ttyACM0）")
    parser.add_argument("--no-wait", action="store_true", help="发送命令后不等待 fastboot devices")
    parser.add_argument("--yes", action="store_true", help="确认串口设备确为平板安装器，跳过交互确认（人工核对过时使用）")
    args = parser.parse_args()

    port = args.port
    if not port:
        ports = find_serial_ports()
        if not ports:
            sys.exit(
                "[未找到串口] 未检测到平板安装器 USB 串口（Windows: COMx / macOS: /dev/cu.usbmodem* / Linux: /dev/ttyACM*）。\n"
                "请确认平板正停在 macOS 安装/更新界面并用支持数据传输的 USB-C 线直连电脑。"
            )
        if len(ports) > 1:
            sys.exit(f"[多个串口] 检测到多个串口设备 {ports}，请用 --port 指定平板对应的那一个。")
        port = ports[0]

    print(f"使用串口: {port}")
    if not args.yes:
        print("⚠️  该操作会向此串口写入命令并重启设备；请先确认它不是手机、手环、调试器或其他 USB 串口设备。")
        try:
            answer = input(f"确认 {port} 就是平板正在运行的 macOS 安装器串口？[y/N]: ").strip().lower()
        except EOFError:
            answer = ""
        if answer not in ("y", "yes"):
            print("[取消] 未发送任何数据。")
            return 1
    if platform.system() == "Windows":
        send_reboot_windows(port)
    else:
        send_reboot_posix(port)

    if not args.no_wait:
        serial = wait_for_fastboot()
        if serial:
            print(f"\n🎉 救援成功！平板已回到 Bootloader Fastboot（序列号: {serial}）")
            print("现在可以运行 `python3 scripts/check_environment_and_device.py`（Windows 用 `python`）核对状态并重新启动安装器。")
        else:
            print("\n⚠️  暂未自动检测到 fastboot 设备，请手动运行 `fastboot devices` 确认。")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, TimeoutError, RuntimeError) as exc:
        print(f"\n❌ [串口救援失败] {exc}", file=sys.stderr)
        sys.exit(1)
