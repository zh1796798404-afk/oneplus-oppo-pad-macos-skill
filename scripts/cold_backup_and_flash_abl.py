#!/usr/bin/env python3
"""
一加平板 2 Pro (OPD2413) / OPPO Pad 4 Pro (OPD2409)
跨平台黄金冷备份 + 工程 abl_a/b 双槽刷写与 Bootloader 解锁工具
================================================================
全程使用本机 adb / fastboot 原生执行（macOS / Windows / Linux 通用）。

安全机制（全部 fail-closed）：
  1. 严格机型白名单 + 启动时校验所有已发现型号属性一致；共享版本检测只允许 Android/ColorOS 15、16；
  2. 槽位必须精确为 `_a`；空值/未知值/`_b` 均拒绝（--allow-slot-b 也需显式确认）；
  3. ABL 必须精确 1 MiB、合法 ARM32 ELF、无 SM8850/8E5 特征、SHA-256 匹配已知 SM8750 基准
     （未知哈希需显式 --allow-custom-abl-sha256）；核心 APK 默认要求已知 SHA-256 与 ZIP CRC 通过；
  4. 刷写前强制成功导出黄金冷备份：任一「已存在且应备份」的分区读取/拉取/哈希比对失败即中止；
     本地拉回文件必须与设备端远程备份 SHA-256 一致；本地备份目录权限 700、文件 600；
  5. 只写 abl_a / abl_b，绝不擦除或写入 ocdt / persist / init_boot 等；
  6. 写前逐槽核对真实分区容量必须恰为 1 MiB；先验证远端载荷 SHA-256；
  7. 双槽写入为带回读校验的事务：任一步失败/异常/中断，立即恢复两个槽并逐槽回读验证；
     只有恢复也验证通过才清理设备端临时备份，否则保留并打印人工恢复命令；
  8. 重启后只接受与 ADB 相同序列号的 Fastboot 设备；精确解析 is-userspace=no、current-slot=a；
     解锁后轮询确认 unlocked=yes，才宣告成功。
"""

from __future__ import annotations

import argparse
import datetime
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
import zipfile
from pathlib import Path

from pad_common import check_os_version, normalize_sha256, parse_fastboot_vars, sha256_file

ALLOWED_MODELS = frozenset({"OPD2413", "OPD2409"})
EXPECTED_ABL_SIZE = 1048576
KNOWN_SM8750_ABL_SHA256 = "2ecda4c71c893b27863aade8c74d273720a94ef0b89188dc9cb4d313ccf20a72"
ABL_PARTITIONS = ("abl_a", "abl_b")
REMOTE_TMP = "/data/local/tmp"

# SHA-256 pins for the root / backup APKs. The first five are the exact files
# bundled in this repository or recorded from the maintainer's verified
# backup-apk directory; unknown updates require explicit opt-in.
PINNED_APK_SHA256: dict[str, frozenset[str]] = {
    "kernelsu.apk": frozenset({"b4a059ace71de2fa65cc7f12b1c58d55fc23ab25e057ee4230ce779742abe450"}),
    "base.apk": frozenset({"6e2610a8cd3c64812e0ce3ffafd352af5621c21537c68f5ea83155054dd60409"}),
    "shark.apk": frozenset({"6e2610a8cd3c64812e0ce3ffafd352af5621c21537c68f5ea83155054dd60409"}),
    "shizuku.apk": frozenset({"6e273ab0e991c4e79bc8b1bbb9b9dd739ccac1a8712a541a214078886b7b790f"}),
    "kernelsu-next.apk": frozenset({"774a5511f7034a4930e881114e202319cbdc34c5aaaa5c7c6b6d2902364e4c58"}),
    "oplus-multi-root.apk": frozenset({"e7cd0d003c09e3ed68fd399fd4d9011602916dc8c345e5ee3e6af7f675d7dd4c"}),
}

# Every group here must have at least one matching partition on the device.
MANDATORY_PARTITION_GROUPS: dict[str, tuple[str, ...]] = {
    "abl_a": ("abl_a",),
    "abl_b": ("abl_b",),
    "persist": ("persist",),
    "ocdt": ("ocdt",),
    "engineering_cdt": ("engineering_cdt", "engineering_cdt_a", "engineering_cdt_b"),
    "boot_a": ("boot_a",),
    "init_boot_a": ("init_boot_a",),
    "vendor_boot_a": ("vendor_boot_a",),
    "dtbo_a": ("dtbo_a",),
    "vbmeta": ("vbmeta", "vbmeta_a"),
}

# All existing partitions from this list are backed up (A and B boot sets).
CORE_EXTRA_BACKUP_PARTS = (
    "persist",
    "ocdt",
    "engineering_cdt",
    "engineering_cdt_a",
    "engineering_cdt_b",
    "boot_a",
    "boot_b",
    "init_boot_a",
    "init_boot_b",
    "vendor_boot_a",
    "vendor_boot_b",
    "dtbo_a",
    "dtbo_b",
)


class BackupFailure(RuntimeError):
    pass


class FlashFailure(RuntimeError):
    def __init__(self, message: str, rollback_ok: bool):
        super().__init__(message)
        self.rollback_ok = rollback_ok


def run_cmd(cmd: list[str], timeout: int = 120, echo: bool = True) -> subprocess.CompletedProcess:
    if echo:
        print(f"  $ {' '.join(cmd)}")
    return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)


def ask_yes(prompt: str) -> bool:
    ans = input(f"\n{prompt} [y/N]: ").strip().lower()
    return ans in ("y", "yes")


def adb(serial: str | None, *args: str, timeout: int = 120, echo: bool = True) -> subprocess.CompletedProcess:
    cmd = ["adb"]
    if serial:
        cmd += ["-s", serial]
    cmd += list(args)
    return run_cmd(cmd, timeout=timeout, echo=echo)


def fastboot(serial: str | None, *args: str, timeout: int = 120, echo: bool = True) -> subprocess.CompletedProcess:
    cmd = ["fastboot"]
    if serial:
        cmd += ["-s", serial]
    cmd += list(args)
    return run_cmd(cmd, timeout=timeout, echo=echo)


def su_shell(serial: str, command: str, timeout: int = 120, echo: bool = True) -> subprocess.CompletedProcess:
    return adb(serial, "shell", f"su -c '{command}'", timeout=timeout, echo=echo)


def find_first(directory: Path | None, names: tuple[str, ...]) -> Path | None:
    if not directory or not directory.is_dir():
        return None
    for name in names:
        direct = directory / name
        if direct.is_file():
            return direct
    lower_names = {n.lower() for n in names}
    for p in sorted(directory.rglob("*")):
        if p.is_file() and p.name.lower() in lower_names:
            return p
    return None


def validate_apk_file(path: Path, label: str, allow_unverified: bool) -> bool:
    """Return True if APK is pinned/trusted, False if explicitly allowed unpinned."""
    lower = path.name.lower()
    try:
        with zipfile.ZipFile(path, "r") as zf:
            bad = zf.testzip()
        if bad is not None:
            raise ValueError(f"内部条目 {bad} CRC 失败")
    except Exception as exc:
        raise BackupFailure(f"{label} ({path}) 不是完整可读的 APK/ZIP: {exc}") from exc
    digest = sha256_file(path)
    pins = PINNED_APK_SHA256.get(lower, frozenset())
    if digest in pins:
        print(f"  [OK] {label}: ZIP/CRC 完整，SHA-256 匹配已知基准 ({digest[:16]}...)")
        return True
    if allow_unverified:
        print(f"  ⚠️  [显式放行] {label}: SHA-256 {digest} 不在已知基准，因 --allow-unverified-apks 继续")
        return False
    raise BackupFailure(
        f"{label} ({path.name}) 的 SHA-256 ({digest}) 不在已知可信基准内。\n"
        "若你确认它来自可信更新版本，请显式追加 --allow-unverified-apks；否则请使用仓库内置/官方 Releases 文件。"
    )


def check_local_assets(args: argparse.Namespace) -> tuple[Path | None, str, dict[str, Path | None]]:
    print("=== 第 1 步：核对本机工具与载荷安全校验 ===")
    for bin_name in ("adb", "fastboot"):
        found = shutil.which(bin_name)
        if not found:
            raise BackupFailure(f"未找到 {bin_name}，请先安装 Android SDK Platform-Tools。")
        print(f"  [OK] {bin_name}: {found}")

    apks: dict[str, Path | None] = {
        "ksu": find_first(args.extracted, ("KernelSU.apk",)),
        "shark": find_first(args.extracted, ("base.apk", "Shark.apk")),
        "shizuku": find_first(args.extra_apk_dir, ("Shizuku.apk",))
        or find_first(args.extracted, ("Shizuku.apk",)),
        "ksunext": find_first(args.extra_apk_dir, ("KernelSU-Next.apk",)),
        "omr": find_first(args.extra_apk_dir, ("Oplus-Multi-Root.apk",)),
    }

    if args.backup_only:
        print("  [模式] 仅冷备份模式（--backup-only）：不刷写 abl、不解锁；仍会为提权临时安装管理器 APK。")
        for k, label in (("ksu", "KernelSU"), ("shark", "Shark"), ("shizuku", "Shizuku")):
            if apks[k]:
                validate_apk_file(apks[k], label, args.allow_unverified_apks)
        return None, "", apks

    abl_img = args.abl_img or find_first(args.extracted, ("abl_ubl.img", "abl.img"))
    if not abl_img or not abl_img.is_file():
        raise BackupFailure(
            "未找到工程 abl 镜像（如 abl_ubl.img）。请用仓库内置的 assets/8e-extracted，"
            "或用 extract_unlock_exe.py 解包，或通过 --abl-img 指定路径。"
        )

    data = abl_img.read_bytes()
    size = len(data)
    digest = hashlib.sha256(data).hexdigest()
    if size != EXPECTED_ABL_SIZE:
        raise BackupFailure(f"abl 镜像大小异常: 实际 {size:,} B != 期望 {EXPECTED_ABL_SIZE:,} B (1 MiB)")
    if not data.startswith(b"\x7fELF") or data[4:6] != b"\x01\x01":
        raise BackupFailure("abl 镜像不是合法 ELF32 小端文件，已拒绝刷写！")
    e_type = int.from_bytes(data[16:18], "little")
    e_machine = int.from_bytes(data[18:20], "little")
    if e_type != 2 or e_machine != 40:
        raise BackupFailure(f"abl 镜像 ELF 类型异常 (e_type={e_type}, e_machine={e_machine})，不是 ARM32 可执行文件！")
    if b"sm8850" in data.lower() or "8e5" in abl_img.name.lower():
        raise BackupFailure("🛑 [致命拦截] 检测到 SM8850 / 8E5 特征！严禁刷入 SM8750 (8E) 平板！")

    if digest == KNOWN_SM8750_ABL_SHA256:
        print(f"  [OK] abl 镜像校验通过（匹配社区验证 SM8750 8E 哈希: {digest[:16]}...）")
    else:
        if not args.allow_custom_abl_sha256:
            raise BackupFailure(
                f"abl 镜像 SHA-256 ({digest}) 与默认验证基准 ({KNOWN_SM8750_ABL_SHA256}) 不一致。\n"
                "若你确认这是可信新版 SM8750 (8E) 工程 ABL，请显式加 --allow-custom-abl-sha256 重新运行。"
            )
        print(f"  ⚠️  [显式放行] 使用自定义哈希 SM8750 ABL: {digest}")

    # 核心三件套必须齐全，否则临时提权/授权流程无法完成。
    for k, label in (("ksu", "KernelSU"), ("shark", "Shark (base.apk)"), ("shizuku", "Shizuku")):
        if not apks[k]:
            raise BackupFailure(
                f"缺少必需的 {label}。请先运行 scripts/fetch_official_assets.py --out ./work 获取 Shizuku 等备选 APK，"
                "并确认 --extracted 指向含 KernelSU.apk / base.apk 的目录。"
            )
        validate_apk_file(apks[k], label, args.allow_unverified_apks)

    for k, label in (("ksunext", "KernelSU-Next"), ("omr", "Oplus-Multi-Root")):
        if apks[k]:
            validate_apk_file(apks[k], label, args.allow_unverified_apks)
    return abl_img, digest, apks


def detect_adb_device(args: argparse.Namespace) -> str:
    print("\n=== 第 2 步：检测平板 ADB 连接、机型白名单与安全红线 ===")
    try:
        res = run_cmd(["adb", "devices"], echo=False)
    except subprocess.TimeoutExpired as exc:
        raise BackupFailure("adb devices 超时") from exc
    lines = [l.strip() for l in res.stdout.splitlines()[1:] if l.strip()]
    online = [l.split()[0] for l in lines if len(l.split()) >= 2 and l.split()[1] == "device"]
    if not online:
        raise BackupFailure("未检测到已授权 ADB 设备。请连线、开 USB 调试并在平板上点击允许。")

    if args.serial:
        if args.serial not in online:
            raise BackupFailure(f"指定序列号 {args.serial} 不在线（当前在线: {online}）。")
        serial = args.serial
    else:
        if len(online) > 1:
            raise BackupFailure(f"检测到多台 ADB 设备 {online}，请使用 --serial 指定目标平板！")
        serial = online[0]

    def getprop(p: str) -> str:
        try:
            return adb(serial, "shell", "getprop", p, echo=False, timeout=20).stdout.strip()
        except subprocess.TimeoutExpired:
            return ""

    primary = getprop("ro.product.model")
    model_props = {
        p: getprop(p)
        for p in ("ro.product.vendor.model", "ro.product.odm.model", "ro.product.system.model")
    }
    models = {v for v in [primary, *model_props.values()] if v}
    market = getprop("ro.product.marketname")
    android_ver = getprop("ro.build.version.release")
    oplusrom = getprop("ro.build.version.oplusrom")
    display_id = getprop("ro.build.display.id")
    ota_ver = getprop("ro.build.version.ota")
    slot_suffix = getprop("ro.boot.slot_suffix")
    oem_allowed = getprop("sys.oem_unlock_allowed")
    uname_r = adb(serial, "shell", "uname", "-r", echo=False).stdout.strip()

    print(f"  序列号:      {serial}")
    print(f"  机型代号:    {primary} (全部型号属性: {model_props})")
    print(f"  产品名称:    {market}")
    print(f"  系统版本:    Android {android_ver} / oplusrom {oplusrom or '(空)'} / display {display_id or '(空)'} / ota {ota_ver or '(空)'}")
    print(f"  内核版本:    {uname_r}")
    print(f"  当前活动槽:  {slot_suffix or '(空)'}")
    print(f"  OEM 解锁:    {'已开启 (1)' if oem_allowed == '1' else f'未开启 ({oem_allowed or 0})'}")

    if primary not in ALLOWED_MODELS:
        raise BackupFailure(
            f"主型号属性 ro.product.model={primary!r} 不在白名单 {sorted(ALLOWED_MODELS)} 中，为防变砖已中止！"
        )
    conflicting = {k: v for k, v in model_props.items() if v and v not in ALLOWED_MODELS}
    if conflicting:
        raise BackupFailure(f"机型属性冲突/含非白名单值 {conflicting}，无法确认目标设备，已中止！")

    os_ok, os_detail = check_os_version(android_ver, oplusrom, display_id, ota_ver)
    if not os_ok:
        raise BackupFailure(f"系统版本门禁拦截：{os_detail}。禁止继续解锁/刷写。")
    print(f"  [OK] 系统版本门禁通过: {os_detail}")

    if not slot_suffix:
        raise BackupFailure("无法读取 ro.boot.slot_suffix（空值），不能确认当前为 A 槽，按未知状态中止。")
    if slot_suffix != "_a":
        print(f"\n⚠️  [严重拦截] 当前活动槽为 {slot_suffix!r}（不是 _a）！")
        print("   安装原生 macOS 必须在 A 槽；请先在原厂安卓用同版本完整全量包「本地安装」切回 A 槽！")
        if not args.allow_slot_b:
            raise BackupFailure("默认拒绝在 B 槽/非 A 槽执行。如确需仅在 B 槽只读备份，请显式传 --allow-slot-b。")
        if not ask_yes(f"你显式指定了 --allow-slot-b（当前槽 {slot_suffix}），确认已了解风险并继续？"):
            raise BackupFailure("已取消。")

    if not args.backup_only and oem_allowed != "1":
        print("\n⚠️  未检测到『OEM 解锁』开启！请在平板：设置 → 开发者选项 → 打开【OEM 解锁】。")
        if not ask_yes("我已在平板打开【OEM 解锁】，重新检测并继续？"):
            raise BackupFailure("请先打开 OEM 解锁后再运行。")
        if getprop("sys.oem_unlock_allowed") != "1":
            raise BackupFailure("重新检测 OEM 解锁仍为关闭状态，已安全退出。")

    return serial


def install_apk(serial: str, apk: Path, label: str) -> None:
    print(f"\n  安装 {label} ({apk.name}) ...")
    try:
        res = adb(serial, "install", "-r", str(apk), timeout=180)
    except subprocess.TimeoutExpired as exc:
        raise BackupFailure(f"{label} adb install 超时") from exc
    if res.returncode != 0 or "Failure" in (res.stdout + res.stderr) or "Success" not in (res.stdout + res.stderr):
        remote = f"{REMOTE_TMP}/{apk.name}"
        try:
            adb(serial, "push", str(apk), remote, timeout=180)
            res2 = adb(serial, "shell", f"pm install -r {remote}", timeout=180)
            adb(serial, "shell", f"rm -f {remote}", echo=False)
        except subprocess.TimeoutExpired as exc:
            raise BackupFailure(f"{label} 安装超时") from exc
        if res2.returncode != 0 or "Failure" in (res2.stdout + res2.stderr) or "Success" not in (res2.stdout + res2.stderr):
            raise BackupFailure(
                f"{label} 安装失败:\n{res.stdout}\n{res.stderr}\n{res2.stdout}\n{res2.stderr}"
            )
    print(f"  [OK] {label} 安装完成")


def ensure_temp_root(serial: str, apks: dict[str, Path | None]) -> None:
    print("\n=== 第 3 步：获取临时 Root（仅用于当前会话冷备份与刷写 abl） ===")
    chk = su_shell(serial, "id", echo=False)
    if chk.returncode == 0 and "uid=0" in chk.stdout:
        print(f"  [OK] 设备已具备 Shell root: {chk.stdout.strip()}")
        return

    if apks["ksu"]:
        install_apk(serial, apks["ksu"], "KernelSU 管理器")
    if apks["shizuku"]:
        install_apk(serial, apks["shizuku"], "Shizuku")
        adb(serial, "shell", "am start -n moe.shizuku.privileged.api/moe.shizuku.manager.MainActivity", echo=False)
        time.sleep(2)
        print("  尝试通过 USB ADB 直接激活 Shizuku 服务...")
        shiz = adb(
            serial,
            "shell",
            "sh /storage/emulated/0/Android/data/moe.shizuku.privileged.api/start.sh",
            timeout=30,
        )
        if shiz.returncode == 0 and "exit with 0" in (shiz.stdout + shiz.stderr):
            print("  [OK] Shizuku 已通过 USB ADB 免配对激活成功！")
        else:
            print("  [提示] 如未自动激活，先在平板上点开一次 Shizuku 或使用无线调试激活即可。")
    if apks["shark"]:
        install_apk(serial, apks["shark"], "Shark 临时提权工具")

    if apks["omr"] and ask_yes("是否同时安装备用提权工具 Oplus-Multi-Root？（实验性备用，本脚本不自动操作它）"):
        install_apk(serial, apks["omr"], "Oplus-Multi-Root (备用)")
    if apks["ksunext"] and ask_yes("是否同时安装备用管理器 KernelSU-Next？（实验性备用，本脚本不自动操作它）"):
        install_apk(serial, apks["ksunext"], "KernelSU-Next (备用)")

    adb(serial, "shell", "input keyevent KEYCODE_WAKEUP", echo=False)
    adb(serial, "shell", "am start -n com.shark.kty/com.shark.kty.MainActivity", echo=False)

    print("\n请在平板屏幕上操作：")
    print("  1. 在 Shark 里允许 Shizuku 授权 → 点击『一键越狱 / 获取临时 Root』；")
    print("     ⚠️  常见实测现象：第一次点击常报 exit=13 / KernelSU module not loaded，直接再点一次即可成功！")
    print("  2. 提权成功后，打开 KernelSU 管理器 → 底部『超级用户』→ 给『Shell (com.android.shell)』打开授权开关。")
    print("  3. ⚠️  请勿给安卓刷永久 Root（不要在 KernelSU 点修补/安装 init_boot）。")

    for attempt in range(1, 6):
        input(f"\n完成提权并在 KernelSU 授予 Shell root 后按回车校验（第 {attempt}/5 次）...")
        chk = su_shell(serial, "id")
        if chk.returncode == 0 and "uid=0" in chk.stdout:
            print(f"  [OK] Shell root 校验通过: {chk.stdout.strip()}")
            return
        print(f"  [!] 暂未检测到 uid=0（输出: {chk.stdout.strip()} {chk.stderr.strip()}），请确认授权后重试。")

    raise BackupFailure("多次校验仍未获得 root，已安全退出（未改动任何分区）。")


def su_dd(serial: str, src: str, dst: str) -> bool:
    cmd = f"dd if={src} of={dst} bs=4096 2>&1; rc=$?; sync; echo DD_EXIT=$rc"
    try:
        res = su_shell(serial, cmd, timeout=180)
    except subprocess.TimeoutExpired:
        print("  [错误] dd 执行超时（180 秒）")
        return False
    out = res.stdout + "\n" + res.stderr
    if re.search(r"DD_EXIT=0\s*$", out, re.MULTILINE) is None:
        print(f"  [错误] dd 失败:\n{out}")
        return False
    if re.search(r"DD_EXIT=(?!0\b)\d+", out):
        print(f"  [错误] dd 返回非零状态:\n{out}")
        return False
    return True


def cleanup_remote(serial: str, paths: list[str]) -> None:
    for path in paths:
        try:
            su_shell(serial, f"rm -f {path}", echo=False, timeout=30)
        except Exception:
            pass


def read_device_sha(serial: str, source: str, count_blocks: int | None = None) -> str | None:
    """SHA-256 of a device file or partition, or None if output is missing/malformed."""
    if count_blocks is not None:
        cmd = f"dd if={source} bs=4096 count={int(count_blocks)} 2>/dev/null | sha256sum"
    else:
        cmd = f"sha256sum {source} 2>/dev/null"
    try:
        res = su_shell(serial, cmd, timeout=120, echo=False)
    except Exception as exc:
        print(f"  [错误] 设备端读取哈希异常 ({source}): {exc}")
        return None
    m = re.search(r"(?<![0-9a-fA-F])([0-9a-fA-F]{64})(?![0-9a-fA-F])", res.stdout)
    if not m:
        print(f"  [错误] 设备端未返回合法 64 位 SHA-256 ({source}): stdout={res.stdout!r} stderr={res.stderr!r}")
        return None
    return m.group(1).lower()


def get_partition_size(serial: str, part: str) -> int | None:
    dev = f"/dev/block/by-name/{part}"
    cmd = (
        f"size=$(blockdev --getsize64 {dev} 2>/dev/null); "
        f"[ -n \"$size\" ] && [ \"$size\" -gt 0 ] 2>/dev/null || "
        f"size=$(( $(cat /sys/class/block/$(basename $(readlink {dev}))/size 2>/dev/null || echo 0) * 512 )); "
        f"echo PART_SIZE_BYTES=$size"
    )
    try:
        res = su_shell(serial, cmd, timeout=30, echo=False)
    except Exception as exc:
        print(f"  [错误] 读取 {part} 分区容量异常: {exc}")
        return None
    m = re.search(r"PART_SIZE_BYTES=(\d+)", res.stdout)
    if not m:
        print(f"  [错误] 无法读取 {part} 分区容量: stdout={res.stdout!r} stderr={res.stderr!r}")
        return None
    size = int(m.group(1))
    return size if size > 0 else None


def list_block_names(serial: str) -> list[str] | None:
    try:
        res = su_shell(serial, "ls -1 /dev/block/by-name/ 2>/dev/null", timeout=30, echo=False)
    except Exception as exc:
        print(f"  [错误] 枚举分区失败: {exc}")
        return None
    if res.returncode != 0:
        print(f"  [错误] 枚举分区返回非零: {res.stderr.strip()}")
        return None
    names = [
        line.strip()
        for line in res.stdout.splitlines()
        if re.fullmatch(r"[A-Za-z0-9_.-]+", line.strip())
    ]
    return names or None


def backup_one_partition(
    serial: str,
    part: str,
    local_path: Path,
    remote_path: str,
    keep_remote: bool,
) -> str:
    """dd partition to /data/local/tmp, adb pull, then verify device-side SHA == local SHA."""
    try:
        print(f"\n  [备份] {part} -> {local_path.name} ...")
        if not su_dd(serial, f"/dev/block/by-name/{part}", remote_path):
            raise BackupFailure(f"dd 读取 {part} 失败")
        # adb pull runs as the shell user; make this single temp file readable
        # for the pull, then tighten it again immediately.
        su_shell(serial, f"chmod 644 {remote_path}", echo=False, timeout=30)
        pull_res = adb(serial, "pull", remote_path, str(local_path), timeout=300, echo=False)
        if keep_remote:
            su_shell(serial, f"chmod 600 {remote_path}", echo=False, timeout=30)
        if pull_res.returncode != 0 or not local_path.is_file() or local_path.stat().st_size <= 0:
            raise BackupFailure(f"adb pull {part} 失败: {pull_res.stdout} {pull_res.stderr}")
        os.chmod(local_path, 0o600)
        local_sha = sha256_file(local_path)
        remote_sha = read_device_sha(serial, remote_path)
        if remote_sha is None:
            raise BackupFailure(f"无法核对设备端 {part} 备份哈希（sha256sum 输出异常）")
        if remote_sha != local_sha:
            raise BackupFailure(
                f"{part} 本地拉取文件与设备端远程备份 SHA-256 不一致（本地 {local_sha}，设备 {remote_sha}）"
            )
        if not keep_remote:
            su_shell(serial, f"rm -f {remote_path}", echo=False, timeout=30)
        print(
            f"    [OK] {part}: {local_path.stat().st_size:,} 字节，设备端与本地 SHA-256 一致 ({local_sha[:16]}...)"
        )
        return local_sha
    except BaseException:
        cleanup_remote(serial, [remote_path])
        raise


def restore_abl_pair(serial: str, backup_files: dict[str, Path], stock_hashes: dict[str, str]) -> bool:
    """Restore BOTH abl slots from verified device-side backups and verify each."""
    all_ok = True
    for part in ABL_PARTITIONS:
        dev = f"/dev/block/by-name/{part}"
        remote_bak = f"{REMOTE_TMP}/{part}.bak"
        print(f"  [还原] 用设备端原厂备份恢复 {part} ...")
        if not su_dd(serial, remote_bak, dev):
            print(f"  🛑 [严重] 恢复 {part} 的 dd 命令失败！")
            all_ok = False
            continue
        got = read_device_sha(serial, dev)
        expected = stock_hashes.get(part)
        if got is None or expected is None or got != expected:
            print(f"  🛑 [严重] {part} 恢复后回读校验失败（设备 {got} / 原厂备份 {expected}）")
            all_ok = False
        else:
            print(f"  [OK] {part} 已恢复为原厂备份并通过整分区回读校验 ({got[:16]}...)")
    return all_ok


def flash_abl_pair(
    serial: str,
    remote_abl: str,
    abl_sha256: str,
    backup_files: dict[str, Path],
    stock_hashes: dict[str, str],
) -> None:
    blocks = EXPECTED_ABL_SIZE // 4096
    try:
        for part in ABL_PARTITIONS:
            dev = f"/dev/block/by-name/{part}"
            print(f"\n  [刷写] 正在写入 {part} <- 工程 abl ...")
            if not su_dd(serial, remote_abl, dev):
                raise RuntimeError(f"{part} 写入命令失败")
            got = read_device_sha(serial, dev, count_blocks=blocks)
            if got is None:
                raise RuntimeError(f"{part} 回读哈希输出异常/缺失，不能确认写入结果")
            if got != abl_sha256:
                raise RuntimeError(f"{part} 回读 SHA-256 不一致：设备 {got} != 期望 {abl_sha256}")
            print(f"  [OK] {part} 写入并回读整分区 SHA-256 完全一致")
    except BaseException as exc:
        message = str(exc) or exc.__class__.__name__
        print(f"\n  [!] 刷写事务失败：{message}")
        print("  [!] 立即启动双槽自动还原（abl_a 与 abl_b 都从设备端原厂备份恢复并回读验证）...")
        rollback_ok = restore_abl_pair(serial, backup_files, stock_hashes)
        if rollback_ok:
            print("  [OK] 双槽均已恢复为原厂 abl 并通过回读校验。")
        else:
            print("\n  🛑🛑 [需要人工介入] 自动还原未能全部验证成功！设备端临时备份已保留，请勿重启/断电：")
            for part in ABL_PARTITIONS:
                print(
                    f"     adb -s {serial} shell \"su -c 'dd if={REMOTE_TMP}/{part}.bak of=/dev/block/by-name/{part} bs=4096; sync'\""
                )
            print(f"     本地原厂备份目录也完整保留；恢复后核对 BACKUP-SHA256SUMS.txt。")
        raise FlashFailure(message, rollback_ok) from exc


def backup_and_optionally_flash(
    serial: str,
    backup_root: Path,
    abl_img: Path | None,
    abl_sha256: str,
    backup_only: bool,
) -> Path:
    print("\n=== 第 4 步：强制黄金冷备份 + 双槽 abl 事务刷写与回读校验 ===")
    available = list_block_names(serial)
    if not available:
        raise BackupFailure("无法枚举 /dev/block/by-name/（root 或 adb 异常），未做任何写入。")
    available_set = set(available)
    missing_groups = [
        f"{label}（任一: {'/'.join(candidates)}）"
        for label, candidates in MANDATORY_PARTITION_GROUPS.items()
        if not any(name in available_set for name in candidates)
    ]
    if missing_groups:
        raise BackupFailure(f"设备缺少必须备份的关键分区: {', '.join(missing_groups)}；为安全中止，未写入任何分区。")
    print("  [OK] 关键分区均存在：abl_a/b、persist、ocdt、engineering_cdt、boot_a/init_boot_a/vendor_boot_a/dtbo_a、vbmeta*")

    extra_parts: list[str] = []
    for name in CORE_EXTRA_BACKUP_PARTS:
        if name in available_set and name not in extra_parts:
            extra_parts.append(name)
    for name in sorted(available_set):
        if name.startswith("vbmeta") and name not in extra_parts:
            extra_parts.append(name)
    print(f"  [范围] 额外备份 {len(extra_parts)} 个分区: {', '.join(extra_parts)}")

    ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    safe_serial = re.sub(r"[^A-Za-z0-9_.-]", "_", serial)
    bdir = backup_root / f"{safe_serial}_{ts}"
    bdir.mkdir(parents=True, exist_ok=True)
    os.chmod(bdir, 0o700)

    backup_files: dict[str, Path] = {}
    stock_hashes: dict[str, str] = {}
    sha_records: list[str] = []
    manifest: dict = {
        "schema": 1,
        "timestamp": ts,
        "serial": serial,
        "status": "in_progress",
        "partitions": {},
        "abl_partition_sizes": {},
        "failed_part": None,
    }
    remote_abl_backups = [f"{REMOTE_TMP}/abl_a.bak", f"{REMOTE_TMP}/abl_b.bak"]
    try:
        # 1) 原厂 abl_a / abl_b：必须成功并保留设备端副本直到双槽刷写/还原闭环。
        for part in ABL_PARTITIONS:
            local_bak = bdir / f"stock_{part}.img"
            digest = backup_one_partition(serial, part, local_bak, f"{REMOTE_TMP}/{part}.bak", keep_remote=True)
            backup_files[part] = local_bak
            stock_hashes[part] = digest
            sha_records.append(f"{digest}  {local_bak.name}")
            manifest["partitions"][part] = {"file": local_bak.name, "size": local_bak.stat().st_size, "sha256": digest}
            if local_bak.stat().st_size != EXPECTED_ABL_SIZE:
                raise BackupFailure(
                    f"原厂 {part} 备份大小 {local_bak.stat().st_size:,} != 期望 {EXPECTED_ABL_SIZE:,}；设备分区模型与脚本假设不符，中止。"
                )

        # 2) 其余关键分区：存在的每一个都必须备份成功，否则绝不进入刷写。
        for part in extra_parts:
            local_extra = bdir / f"stock_{part}.img"
            digest = backup_one_partition(serial, part, local_extra, f"{REMOTE_TMP}/extra_{part}.img", keep_remote=False)
            sha_records.append(f"{digest}  {local_extra.name}")
            manifest["partitions"][part] = {"file": local_extra.name, "size": local_extra.stat().st_size, "sha256": digest}

        # 3) 设备信息（原脚本用 shell 管道曾出现空白；这里逐项 getprop 后再本地整理）。
        info_lines = [f"Timestamp: {ts}", f"Serial: {serial}", "=== uname -a ==="]
        info_lines.append(adb(serial, "shell", "uname", "-a", echo=False).stdout.strip())
        info_lines.append("=== /dev/block/by-name (ls -la) ===")
        info_lines.append(adb(serial, "shell", "ls", "-la", "/dev/block/by-name/", echo=False).stdout.strip())
        info_lines.append("=== key props ===")
        for prop in (
            "ro.product.model", "ro.product.vendor.model", "ro.product.odm.model", "ro.product.system.model",
            "ro.product.marketname", "ro.build.version.release", "ro.build.version.oplusrom",
            "ro.build.display.id", "ro.build.version.ota", "ro.boot.slot_suffix", "sys.oem_unlock_allowed",
        ):
            info_lines.append(f"[{prop}]: [{adb(serial, 'shell', 'getprop', prop, echo=False).stdout.strip()}]")
        info_file = bdir / "device-info.txt"
        info_file.write_text("\n".join(info_lines) + "\n", encoding="utf-8")
        os.chmod(info_file, 0o600)

        # 4) 只有真正写入前才要求分区容量精确匹配；仅备份模式允许只读收集信息。
        if not backup_only and abl_img is not None:
            for part in ABL_PARTITIONS:
                psize = get_partition_size(serial, part)
                manifest["abl_partition_sizes"][part] = psize
                if psize != EXPECTED_ABL_SIZE:
                    raise BackupFailure(
                        f"{part} 实际分区容量为 {psize!r} 字节，与工程 ABL 精确大小 {EXPECTED_ABL_SIZE:,} 不一致；"
                        "当前脚本拒绝在容量未知/不匹配时覆盖写入。未写入任何分区。"
                    )
                print(f"  [OK] {part} 实际分区容量 = {psize:,} 字节（与 1 MiB 镜像精确一致）")

        sums_file = bdir / "BACKUP-SHA256SUMS.txt"
        sums_file.write_text("\n".join(sha_records) + "\n", encoding="utf-8")
        os.chmod(sums_file, 0o600)
        manifest["status"] = "complete"
        manifest_path = bdir / "backup-manifest.json"
        manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        os.chmod(manifest_path, 0o600)
        print(f"\n✅ 全套黄金冷备份已完成（每项均与设备端哈希核对），请永久保留该目录（权限已收紧，切勿外泄！）:\n   {bdir.resolve()}")
    except BaseException as exc:
        manifest["status"] = "failed"
        manifest["error"] = str(exc)
        try:
            (bdir / "backup-manifest.json").write_text(
                json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
            )
            os.chmod(bdir / "backup-manifest.json", 0o600)
        except Exception:
            pass
        cleanup_remote(serial, remote_abl_backups)
        if isinstance(exc, BackupFailure):
            raise
        raise BackupFailure(f"冷备份失败，未写入任何分区: {exc}") from exc

    if backup_only or abl_img is None:
        cleanup_remote(serial, remote_abl_backups)
        return bdir

    if not ask_yes("确认现在将工程 abl 写入 abl_a 和 abl_b 双槽？（绝不动 ocdt、persist 与 init_boot）"):
        cleanup_remote(serial, remote_abl_backups)
        raise BackupFailure("已取消写入，黄金冷备份已安全保留。")

    remote_abl = f"{REMOTE_TMP}/abl_ubl_ready.img"
    try:
        print(f"\n  [推送] 将已验证的 {abl_img.name} 推送到设备临时目录 ...")
        try:
            push_res = adb(serial, "push", str(abl_img), remote_abl, timeout=180)
        except subprocess.TimeoutExpired as exc:
            raise BackupFailure("推送 abl 载荷超时") from exc
        if push_res.returncode != 0:
            raise BackupFailure(f"推送 {abl_img.name} 失败:\n{push_res.stdout}\n{push_res.stderr}")
        remote_sha = read_device_sha(serial, remote_abl)
        if remote_sha != abl_sha256:
            raise BackupFailure(f"设备端载荷 SHA-256 不一致（设备 {remote_sha} != 本地 {abl_sha256}），拒绝刷写")
        print(f"  [OK] 设备端载荷 SHA-256 与本地一致 ({abl_sha256[:16]}...)")

        flash_abl_pair(serial, remote_abl, abl_sha256, backup_files, stock_hashes)
        manifest["status"] = "flashed_and_verified"
        manifest["abl_sha256"] = abl_sha256
        try:
            manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        except Exception:
            pass
        print("\n✅ abl_a / abl_b 双槽刷写与整分区回读校验全部通过！")
        cleanup_remote(serial, [remote_abl, *remote_abl_backups])
        return bdir
    except FlashFailure as exc:
        manifest["status"] = "rolled_back" if exc.rollback_ok else "rollback_failed"
        manifest["error"] = str(exc)
        try:
            manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        except Exception:
            pass
        if exc.rollback_ok:
            cleanup_remote(serial, [remote_abl, *remote_abl_backups])
        else:
            # 保留设备端与本地原厂备份供人工恢复；工程载荷已无用，可清理。
            cleanup_remote(serial, [remote_abl])
        raise
    except BaseException:
        # 推送/校验阶段失败时尚未写入任何分区，清理临时文件即可。
        cleanup_remote(serial, [remote_abl, *remote_abl_backups])
        raise


def reboot_and_unlock(serial: str, bdir: Path) -> bool | None:
    print("\n=== 第 5 步：重启进入 Bootloader Fastboot 并解锁 ===")
    if not ask_yes("现在自动重启平板进入 Bootloader Fastboot？"):
        print(f"已暂停。稍后可手动运行 `adb -s {serial} reboot bootloader` 再执行 `fastboot flashing unlock`。")
        return None

    adb(serial, "reboot", "bootloader")
    print(f"等待序列号为 {serial} 的平板进入 Fastboot（最多 90 秒）...")
    fb_serial = None
    seen: list[str] = []
    for _ in range(45):
        time.sleep(2)
        try:
            r = run_cmd(["fastboot", "devices"], echo=False, timeout=20)
        except subprocess.TimeoutExpired:
            continue
        seen = []
        for line in r.stdout.splitlines():
            parts = line.strip().split()
            if len(parts) >= 2 and parts[1] == "fastboot":
                seen.append(parts[0])
                if parts[0].casefold() == serial.casefold():
                    fb_serial = parts[0]
        if fb_serial:
            break
    if not fb_serial:
        raise BackupFailure(
            f"超时未检测到序列号 {serial} 的 Fastboot 设备（当前看到: {seen or '无'}）。"
            "请核对数据线或长按 电源键+音量下键 10 秒进入；不会对其他设备执行解锁。"
        )
    print(f"  [OK] 已绑定到同一序列号的 Fastboot 设备: {fb_serial}")

    def getvar(name: str) -> str | None:
        try:
            res = fastboot(fb_serial, "getvar", name, echo=False, timeout=30)
        except subprocess.TimeoutExpired:
            return None
        return parse_fastboot_vars(res.stdout + "\n" + res.stderr).get(name.lower())

    is_userspace = getvar("is-userspace")
    cur_slot = getvar("current-slot")
    unlocked = getvar("unlocked")
    print(f"  is-userspace: {is_userspace!r}   current-slot: {cur_slot!r}   unlocked: {unlocked!r}")

    if is_userspace is None or is_userspace.lower() != "no":
        raise BackupFailure(f"is-userspace={is_userspace!r}，不是 Bootloader Fastboot（必须精确为 no），已安全停止！")
    if cur_slot is None or cur_slot.lower() != "a":
        raise BackupFailure(f"current-slot={cur_slot!r}，不是 A 槽（必须精确为 a），已安全停止！")
    if unlocked is None or unlocked.lower() not in ("yes", "no"):
        raise BackupFailure(f"unlocked={unlocked!r} 无法解析，已安全停止！")
    if unlocked.lower() == "yes":
        print("  [OK] 设备已经处于 unlocked: yes，无需重复下发解锁命令。")
        return True

    print("\n⚠️  即将执行 `fastboot flashing unlock`（会清空平板全部用户数据！）")
    print(">>> 平板出现解锁确认画面后：按【两下音量下键】选中 Unlock，再按【一下电源键】确认！")
    if not ask_yes("确认执行 fastboot flashing unlock？"):
        raise BackupFailure("已取消解锁。")

    try:
        ul = fastboot(fb_serial, "flashing", "unlock", timeout=180)
    except subprocess.TimeoutExpired:
        print("  [!] fastboot flashing unlock 等待超时；请查看平板屏幕状态，脚本不会宣告成功。")
        return False
    print(ul.stdout)
    print(ul.stderr)
    if ul.returncode != 0:
        print(f"  ❌ fastboot flashing unlock 返回非零退出码 {ul.returncode}。")
        return False

    print("解锁命令已返回，正在等待并核实设备真的变为 unlocked: yes（最多 90 秒）...")
    for _ in range(45):
        fb_present = False
        try:
            listing = run_cmd(["fastboot", "devices"], echo=False, timeout=10).stdout
            fb_present = any(
                len(parts := line.strip().split()) >= 2
                and parts[0].casefold() == serial.casefold()
                and parts[1] == "fastboot"
                for line in listing.splitlines()
            )
        except subprocess.TimeoutExpired:
            fb_present = False

        verified = getvar("unlocked") if fb_present else None
        if verified is not None and verified.lower() == "yes":
            slot_now = getvar("current-slot")
            userspace_now = getvar("is-userspace")
            if (slot_now or "").lower() != "a" or (userspace_now or "").lower() != "no":
                print(f"  ❌ 解锁后状态异常: current-slot={slot_now!r}, is-userspace={userspace_now!r}；请停止并排查。")
                return False
            print("  [OK] 已回读确认 unlocked: yes、current-slot: a、is-userspace: no。")
            print("\n============================================================")
            print("🎉 Bootloader 解锁已由设备回读确认！")
            print(f"黄金冷备份保存位置: {bdir.resolve()}")
            print("============================================================")
            print("下一步：保持/重新进入 Bootloader Fastboot，运行体检脚本核对 no / a / yes，")
            print("然后执行 `fastboot -s <序列号> boot <已验证的 installer.img>`。")
            return True

        if not fb_present:
            # Some builds reboot straight to Android after physical confirmation.
            # Verify from Android's boot properties if ADB is already available.
            try:
                locked = run_cmd(
                    ["adb", "-s", serial, "shell", "getprop", "ro.boot.flash.locked"], echo=False, timeout=10
                ).stdout.strip()
                slot_prop = run_cmd(
                    ["adb", "-s", serial, "shell", "getprop", "ro.boot.slot_suffix"], echo=False, timeout=10
                ).stdout.strip()
            except subprocess.TimeoutExpired:
                locked, slot_prop = "", ""
            if locked == "0" and slot_prop == "_a":
                print("  [OK] 设备已重启进入 Android；ADB 回读 ro.boot.flash.locked=0 且 slot_suffix=_a，确认已解锁。")
                print(f"黄金冷备份保存位置: {bdir.resolve()}")
                print("下一步：按 unlock-and-backup.md 打开 USB 调试，再用体检脚本核对 Fastboot 三项硬指标。")
                return True
        time.sleep(2)

    print("  ❌ 等待超时：未能从设备回读到 unlocked: yes（可能尚未在平板上确认，或命令失败）。")
    print("     请勿按成功处理；在平板确认解锁后重新运行体检脚本核对 unlocked。")
    return False


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="一加平板 2 Pro (OPD2413) / OPPO Pad 4 Pro (OPD2409) 黄金冷备份与 Bootloader 解锁工具"
    )
    parser.add_argument("--extracted", type=Path, default=Path("./work/8e-extracted"), help="解包出的 8E 载荷目录")
    parser.add_argument("--extra-apk-dir", type=Path, default=Path("./work/backup-apk"), help="备选开源 APK 目录（Shizuku 等）")
    parser.add_argument("--abl-img", type=Path, help="可选：显式指定 abl_ubl.img 路径")
    parser.add_argument("--backup-dir", type=Path, default=Path("./work/tablet-backup"), help="黄金冷备份输出根目录")
    parser.add_argument("--serial", type=str, help="可选：多设备时指定 ADB 序列号")
    parser.add_argument("--backup-only", action="store_true", help="仅导出黄金冷备份，不刷写 abl 也不解锁")
    parser.add_argument("--allow-slot-b", action="store_true", help="危险开关：仅允许在 B 槽继续只读备份等（需交互确认）")
    parser.add_argument("--allow-custom-abl-sha256", action="store_true", help="显式接受非默认 SHA-256 的 1 MiB ARM32 ELF ABL（不推荐）")
    parser.add_argument("--allow-unverified-apks", action="store_true", help="显式接受 SHA-256 不在已知基准的 APK（不推荐）")
    return parser


def main() -> int:
    args = build_parser().parse_args()
    try:
        abl_img, abl_sha256, apks = check_local_assets(args)
        serial = detect_adb_device(args)
        ensure_temp_root(serial, apks)
        bdir = backup_and_optionally_flash(serial, args.backup_dir, abl_img, abl_sha256, args.backup_only)
        if args.backup_only:
            return 0
        result = reboot_and_unlock(serial, bdir)
        return 0 if result is not False else 1
    except BackupFailure as exc:
        print(f"\n🛑 [中止] {exc}", file=sys.stderr)
        return 1
    except FlashFailure as exc:
        print(f"\n🛑 [刷写失败] {exc}", file=sys.stderr)
        if not exc.rollback_ok:
            print("自动还原未全部成功：请按上方提示人工恢复，不要重启或断电。", file=sys.stderr)
        return 1
    except subprocess.TimeoutExpired as exc:
        print(f"\n🛑 [超时中止] 命令超时: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        print("\n[中止] 用户按 Ctrl+C 退出。")
        sys.exit(130)
    except BackupFailure as exc:
        print(f"\n🛑 [中止] {exc}", file=sys.stderr)
        sys.exit(1)
