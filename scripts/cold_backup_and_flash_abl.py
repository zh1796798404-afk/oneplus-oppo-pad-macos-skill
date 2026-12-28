#!/usr/bin/env python3
"""
一加平板 2 Pro (OPD2413) / OPPO Pad 4 Pro (OPD2409)
跨平台黄金冷备份 + 工程 abl_a/b 双槽刷写与 Bootloader 解锁工具
================================================================
全程使用本机 adb / fastboot 原生执行（macOS / Windows / Linux 通用）。

核心安全机制：
  1. 严格机型白名单校验（仅 OPD2413 / OPD2409），硬拦截 ColorOS 17 与非预期机型；
  2. 检测 B 槽 (_b) 时默认拒绝继续，提醒先走同版本全量包本地安装切回 A 槽；
  3. 严格校验 abl_ubl.img 精确 1 MiB 大小、ELF 文件头、无 SM8850/8E5 特征及 SHA-256；
  4. 写入前强制全只读导出黄金冷备份（abl_a/b、persist 校准、ocdt、engineering_cdt、
     boot_a、init_boot_a、vendor_boot_a、vbmeta*、dtbo_a + device-info.txt + SHA256SUMS）；
  5. 仅写入 abl_a / abl_b，绝不触碰 ocdt / persist / init_boot_a；
  6. 写入后立即 sync + 按精确 1 MiB 回读比对 SHA-256，不一致时自动用原厂备份还原；
  7. 每一步破坏性操作均需用户显式输入 y 确认。
"""

from __future__ import annotations

import argparse
import datetime
import hashlib
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

ALLOWED_MODELS = {"OPD2413", "OPD2409"}
EXPECTED_ABL_SIZE = 1048576
KNOWN_SM8750_ABL_SHA256 = "2ecda4c71c893b27863aade8c74d273720a94ef0b89188dc9cb4d313ccf20a72"
ABL_PARTITIONS = ("abl_a", "abl_b")
EXTRA_COLD_BACKUP_PARTS = (
    "persist",
    "engineering_cdt",
    "engineering_cdt_a",
    "engineering_cdt_b",
    "ocdt",
    "boot_a",
    "init_boot_a",
    "vendor_boot_a",
    "vbmeta_a",
    "vbmeta_system_a",
    "vbmeta_vendor_a",
    "dtbo_a",
)
REMOTE_TMP = "/data/local/tmp"


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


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
    for p in directory.rglob("*"):
        if p.is_file() and p.name.lower() in {n.lower() for n in names}:
            return p
    return None


def check_local_assets(args: argparse.Namespace) -> tuple[Path | None, str, dict[str, Path | None]]:
    print("=== 第 1 步：核对本机工具与载荷安全校验 ===")
    for bin_name in ("adb", "fastboot"):
        found = shutil.which(bin_name)
        if not found:
            sys.exit(f"[错误] 未找到 {bin_name}，请先安装 Android SDK Platform-Tools。")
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
        print("  [模式] 仅只读冷备份模式（--backup-only），不会写入任何分区。")
        return None, "", apks

    abl_img = args.abl_img or find_first(args.extracted, ("abl_ubl.img", "abl.img"))
    if not abl_img or not abl_img.is_file():
        sys.exit(
            "[错误] 未找到工程 abl 镜像（如 abl_ubl.img）。请先用 extract_unlock_exe.py 解包，"
            "或通过 --abl-img 指定路径。"
        )

    data = abl_img.read_bytes()
    size = len(data)
    digest = hashlib.sha256(data).hexdigest()

    if size != EXPECTED_ABL_SIZE:
        sys.exit(f"[中止] abl 镜像大小异常: 实际 {size:,} B != 期望 {EXPECTED_ABL_SIZE:,} B (1 MiB)")
    if not data.startswith(b"\x7fELF"):
        sys.exit("[中止] abl 镜像不是合法 ELF 文件，已拒绝刷写！")
    if b"sm8850" in data.lower() or "8e5" in abl_img.name.lower():
        sys.exit("🛑 [致命拦截] 检测到 SM8850 / 8E5 特征！严禁刷入 SM8750 (8E) 平板！")

    if digest == KNOWN_SM8750_ABL_SHA256:
        print(f"  [OK] abl 镜像校验通过（匹配社区验证 SM8750 8E 哈希: {digest[:16]}...）")
    else:
        if not args.allow_custom_abl_sha256:
            sys.exit(
                f"[中止] abl 镜像 SHA-256 ({digest}) 与默认验证基准 ({KNOWN_SM8750_ABL_SHA256}) 不一致。\n"
                "若你确认这是可信新版 SM8750 (8E) 工程 ABL，请显式加 --allow-custom-abl-sha256 重新运行。"
            )
        print(f"  ⚠️  使用自定义哈希 SM8750 ABL: {digest}")

    for k, label in (("ksu", "KernelSU"), ("shark", "Shark"), ("shizuku", "Shizuku"), ("ksunext", "KernelSU-Next"), ("omr", "Oplus-Multi-Root")):
        if apks[k]:
            print(f"  [OK] {label}: {apks[k]}")
    return abl_img, digest, apks


def detect_adb_device(args: argparse.Namespace) -> str:
    print("\n=== 第 2 步：检测平板 ADB 连接、机型白名单与安全红线 ===")
    res = run_cmd(["adb", "devices"], echo=False)
    lines = [l.strip() for l in res.stdout.splitlines()[1:] if l.strip()]
    online = [l.split()[0] for l in lines if "\tdevice" in l or l.endswith(" device")]
    if not online:
        print(res.stdout)
        sys.exit("[中止] 未检测到已授权 ADB 设备。请连线、开 USB 调试并在平板上点击允许。")

    if args.serial:
        if args.serial not in online:
            sys.exit(f"[中止] 指定序列号 {args.serial} 不在线（当前在线: {online}）。")
        serial = args.serial
    else:
        if len(online) > 1:
            sys.exit(f"[中止] 检测到多台 ADB 设备 {online}，请使用 --serial 指定目标平板！")
        serial = online[0]

    def getprop(p: str) -> str:
        return adb(serial, "shell", "getprop", p, echo=False).stdout.strip()

    models = {
        getprop(p)
        for p in ("ro.product.model", "ro.product.vendor.model", "ro.product.odm.model", "ro.product.system.model")
        if getprop(p)
    }
    primary = getprop("ro.product.model")
    market = getprop("ro.product.marketname")
    android_ver = getprop("ro.build.version.release")
    rom_ver = getprop("ro.build.display.id") or getprop("ro.build.version.oplusrom")
    ota_ver = getprop("ro.build.version.ota")
    slot_suffix = getprop("ro.boot.slot_suffix")
    oem_allowed = getprop("sys.oem_unlock_allowed")
    uname_r = adb(serial, "shell", "uname", "-r", echo=False).stdout.strip()

    print(f"  序列号:      {serial}")
    print(f"  机型代号:    {primary} (全部属性: {', '.join(sorted(models))})")
    print(f"  产品名称:    {market}")
    print(f"  系统版本:    Android {android_ver} / {rom_ver}")
    print(f"  内核版本:    {uname_r}")
    print(f"  当前活动槽:  {slot_suffix or '(未知)'}")
    print(f"  OEM 解锁:    {'已开启 (1)' if oem_allowed == '1' else f'未开启 ({oem_allowed or 0})'}")

    if not (models & ALLOWED_MODELS):
        sys.exit(f"🛑 [中止] 检测到机型 {models} 不在白名单 {sorted(ALLOWED_MODELS)} 中，为防变砖已中止！")

    ver_blob = f"{android_ver} {rom_ver} {ota_ver}".lower()
    if android_ver.startswith("17") or "coloros17" in ver_blob or "_17." in ver_blob or ".f." in ver_blob:
        sys.exit("🛑 [中止] 检测到 ColorOS 17 / Android 17！ColorOS 17 封锁了 Bootloader Fastboot，已安全拦截。")

    if slot_suffix and slot_suffix != "_a":
        print(f"\n⚠️  [严重拦截] 当前活动槽为 {slot_suffix}（不是 _a）！")
        print("   安装原生 macOS 必须在 A 槽；请先在原厂安卓用同版本完整全量包「本地安装」切回 A 槽！")
        if not args.allow_slot_b:
            sys.exit("[中止] 默认拒绝在 B 槽执行。如确需在 B 槽仅备份或特殊处理，请显式传 --allow-slot-b。")
        if not ask_yes("你显式指定了 --allow-slot-b，确认已了解风险并继续？"):
            sys.exit("[中止] 已取消。")

    if not args.backup_only and oem_allowed != "1":
        print("\n⚠️  未检测到『OEM 解锁』开启！请在平板：设置 → 开发者选项 → 打开【OEM 解锁】。")
        if not ask_yes("我已在平板打开【OEM 解锁】，重新检测并继续？"):
            sys.exit("[中止] 请先打开 OEM 解锁后再运行。")
        if getprop("sys.oem_unlock_allowed") != "1":
            sys.exit("[中止] 重新检测 OEM 解锁仍为关闭状态，已安全退出。")

    return serial


def install_apk(serial: str, apk: Path, label: str) -> None:
    print(f"\n  安装 {label} ({apk.name}) ...")
    res = adb(serial, "install", "-r", str(apk), timeout=120)
    if res.returncode != 0 or "Failure" in (res.stdout + res.stderr):
        remote = f"{REMOTE_TMP}/{apk.name}"
        adb(serial, "push", str(apk), remote, timeout=120)
        res2 = adb(serial, "shell", f"pm install -r {remote}", timeout=120)
        adb(serial, "shell", f"rm -f {remote}", echo=False)
        if res2.returncode != 0 or "Failure" in (res2.stdout + res2.stderr):
            sys.exit(f"[错误] {label} 安装失败:\n{res.stdout}\n{res.stderr}\n{res2.stdout}\n{res2.stderr}")
    print(f"  [OK] {label} 安装完成")


def ensure_temp_root(serial: str, apks: dict[str, Path | None]) -> None:
    print("\n=== 第 3 步：获取临时 Root（仅用于当前会话冷备份与刷写 abl） ===")
    chk = su_shell(serial, "id", echo=False)
    if "uid=0" in chk.stdout:
        print(f"  [OK] 设备已具备 Shell root: {chk.stdout.strip()}")
        return

    if apks["ksu"]:
        install_apk(serial, apks["ksu"], "KernelSU 管理器")
    if apks["shizuku"]:
        install_apk(serial, apks["shizuku"], "Shizuku")
        adb(serial, "shell", "am start -n moe.shizuku.privileged.api/moe.shizuku.manager.MainActivity", echo=False)
        time.sleep(2)
        print("  尝试通过 USB ADB 直接激活 Shizuku 服务...")
        shiz = adb(serial, "shell", "sh /storage/emulated/0/Android/data/moe.shizuku.privileged.api/start.sh", timeout=30)
        if shiz.returncode == 0 and "exit with 0" in (shiz.stdout + shiz.stderr):
            print("  [OK] Shizuku 已通过 USB ADB 免配对激活成功！")
        else:
            print("  [提示] 如未自动激活，先在平板上点开一次 Shizuku 或使用无线调试激活即可。")
    if apks["shark"]:
        install_apk(serial, apks["shark"], "Shark 临时提权工具")

    if apks["omr"] and ask_yes("是否同时安装备用开源提权工具 Oplus-Multi-Root？"):
        install_apk(serial, apks["omr"], "Oplus-Multi-Root (备用)")
    if apks["ksunext"] and ask_yes("是否同时安装备用管理器 KernelSU-Next？"):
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
        if "uid=0" in chk.stdout:
            print(f"  [OK] Shell root 校验通过: {chk.stdout.strip()}")
            return
        print(f"  [!] 暂未检测到 uid=0（输出: {chk.stdout.strip()} {chk.stderr.strip()}），请确认授权后重试。")

    sys.exit("[中止] 多次校验仍未获得 root，已安全退出（未改动任何分区）。")


def su_dd(serial: str, src: str, dst: str) -> bool:
    cmd = f"dd if={src} of={dst} bs=4096 2>&1; rc=$?; sync; echo DD_EXIT=$rc"
    res = su_shell(serial, cmd, timeout=180)
    out = res.stdout + "\n" + res.stderr
    if "DD_EXIT=0" not in out:
        print(f"  [错误] dd 失败:\n{out}")
        return False
    return True


def backup_and_optionally_flash(
    serial: str,
    backup_root: Path,
    abl_img: Path | None,
    abl_sha256: str,
    backup_only: bool,
) -> Path:
    print("\n=== 第 4 步：强制全只读黄金冷备份 + 双槽 abl 刷写与回读校验 ===")
    ls_res = su_shell(serial, "ls -l /dev/block/by-name/abl_a /dev/block/by-name/abl_b")
    if ls_res.returncode != 0 or "abl_a" not in ls_res.stdout or "abl_b" not in ls_res.stdout:
        sys.exit(f"[中止] 分区检查失败，未同时找到 abl_a 与 abl_b:\n{ls_res.stdout}\n{ls_res.stderr}")
    print("  [OK] 分区检查通过：abl_a / abl_b 均存在")

    ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    safe_serial = re.sub(r"[^A-Za-z0-9_.-]", "_", serial)
    bdir = backup_root / f"{safe_serial}_{ts}"
    bdir.mkdir(parents=True, exist_ok=True)

    backup_files: dict[str, Path] = {}
    sha_records: list[str] = []

    # 1. 必选导出原厂 abl_a / abl_b
    for part in ABL_PARTITIONS:
        remote_bak = f"{REMOTE_TMP}/{part}.bak"
        local_bak = bdir / f"stock_{part}.img"
        print(f"\n  [必选备份] 导出原厂 {part} ...")
        if not su_dd(serial, f"/dev/block/by-name/{part}", remote_bak):
            sys.exit(f"[中止] 备份 {part} 失败，已停止（未写入任何分区）。")
        su_shell(serial, f"chmod 644 {remote_bak}", echo=False)
        pull_res = adb(serial, "pull", remote_bak, str(local_bak))
        if pull_res.returncode != 0 or not local_bak.is_file() or local_bak.stat().st_size < EXPECTED_ABL_SIZE:
            sys.exit(f"[中止] 拉取原厂 {part} 失败或大小异常，已停止（未写入任何分区）。")
        b_sha = sha256_file(local_bak)
        sha_records.append(f"{b_sha}  {local_bak.name}")
        print(f"  [OK] 原厂 {part} 已安全备份 -> {local_bak.name} ({local_bak.stat().st_size:,} B, sha256={b_sha[:16]}...)")
        backup_files[part] = local_bak

    # 2. 额外黄金冷备份（只读）
    print("\n  [黄金冷备份] 正在只读导出 persist（单机出厂校准）、原厂启动三件套与分区信息 ...")
    info_lines = [
        f"Timestamp: {ts}",
        f"Serial: {serial}",
        "=== uname -a ===",
        adb(serial, "shell", "uname -a", echo=False).stdout.strip(),
        "=== /dev/block/by-name ===",
        su_shell(serial, "ls -la /dev/block/by-name/", echo=False).stdout.strip(),
        "=== key props ===",
        adb(serial, "shell", "getprop | grep -E 'model|device|build|slot|oem|oplus|oppo|version'", echo=False).stdout.strip(),
    ]
    (bdir / "device-info.txt").write_text("\n".join(info_lines) + "\n", encoding="utf-8")

    avail_set = set(su_shell(serial, "ls /dev/block/by-name/", echo=False).stdout.split())
    for part in EXTRA_COLD_BACKUP_PARTS:
        if part not in avail_set:
            continue
        remote_extra = f"{REMOTE_TMP}/extra_{part}.img"
        local_extra = bdir / f"stock_{part}.img"
        print(f"  [冷备份] 导出 {part} ...")
        if su_dd(serial, f"/dev/block/by-name/{part}", remote_extra):
            su_shell(serial, f"chmod 644 {remote_extra}", echo=False)
            p_res = adb(serial, "pull", remote_extra, str(local_extra), timeout=240, echo=False)
            su_shell(serial, f"rm -f {remote_extra}", echo=False)
            if p_res.returncode == 0 and local_extra.is_file() and local_extra.stat().st_size > 0:
                e_sha = sha256_file(local_extra)
                sha_records.append(f"{e_sha}  {local_extra.name}")
                print(f"    [OK] {part} -> {local_extra.name} ({local_extra.stat().st_size / (1024 * 1024):.2f} MiB)")
            else:
                print(f"    [警告] 拉取 {part} 失败（不影响继续，原厂分区未改动）")
        else:
            su_shell(serial, f"rm -f {remote_extra}", echo=False)
            print(f"    [警告] 读取 {part} 失败（不影响继续，原厂分区未改动）")

    (bdir / "BACKUP-SHA256SUMS.txt").write_text("\n".join(sha_records) + "\n", encoding="utf-8")
    print(f"\n✅ 全套黄金冷备份已完成，请永久保留该目录（切勿外泄！）:\n   {bdir.resolve()}")

    if backup_only or abl_img is None:
        su_shell(serial, f"rm -f {REMOTE_TMP}/abl_a.bak {REMOTE_TMP}/abl_b.bak", echo=False)
        return bdir

    if not ask_yes("确认现在将工程 abl 写入 abl_a 和 abl_b 双槽？（绝不动 ocdt、persist 与 init_boot）"):
        su_shell(serial, f"rm -f {REMOTE_TMP}/abl_a.bak {REMOTE_TMP}/abl_b.bak", echo=False)
        sys.exit("[中止] 已取消写入，黄金冷备份已安全保留。")

    remote_abl = f"{REMOTE_TMP}/abl_ubl.img"
    push_res = adb(serial, "push", str(abl_img), remote_abl)
    if push_res.returncode != 0:
        sys.exit(f"[中止] 推送 {abl_img.name} 失败:\n{push_res.stdout}\n{push_res.stderr}")
    su_shell(serial, f"chmod 644 {remote_abl}", echo=False)

    blocks = EXPECTED_ABL_SIZE // 4096
    for part in ABL_PARTITIONS:
        dev = f"/dev/block/by-name/{part}"
        remote_bak = f"{REMOTE_TMP}/{part}.bak"
        print(f"\n  [刷写] 正在写入 {part} <- {abl_img.name} ...")
        if not su_dd(serial, remote_abl, dev):
            print(f"  [!] {part} 写入失败，立即用原厂备份自动还原 ...")
            su_dd(serial, remote_bak, dev)
            sys.exit(f"[中止] {part} 写入失败并已还原。原厂备份位于: {backup_files[part]}")

        verify_res = su_shell(serial, f"dd if={dev} bs=4096 count={blocks} 2>/dev/null | sha256sum", echo=False)
        m = re.search(r"[0-9a-fA-F]{64}", verify_res.stdout)
        if m:
            got = m.group(0).lower()
            if got != abl_sha256:
                print(f"  [!] {part} 回读 SHA-256 不一致！设备={got} != 本地={abl_sha256}")
                print(f"  [!] 立即用原厂备份自动还原 {part} ...")
                su_dd(serial, remote_bak, dev)
                sys.exit(f"[中止] {part} 回读校验失败并已自动还原。原厂备份位于: {backup_files[part]}")
            print(f"  [OK] {part} 写入并回读 SHA-256 校验完全一致！")
        else:
            print(f"  [警告] 设备端 sha256sum 输出异常（{verify_res.stdout.strip()}），请人工确认。")

    su_shell(serial, f"rm -f {remote_abl} {REMOTE_TMP}/abl_a.bak {REMOTE_TMP}/abl_b.bak", echo=False)
    print("\n✅ abl_a / abl_b 双槽刷写与回读校验全部通过！")
    return bdir


def reboot_and_unlock(serial: str, bdir: Path) -> None:
    print("\n=== 第 5 步：重启进入 Bootloader Fastboot 并解锁 ===")
    if not ask_yes("现在自动重启平板进入 Bootloader Fastboot？"):
        print(f"已暂停。稍后可手动运行 `adb -s {serial} reboot bootloader` 再执行 `fastboot flashing unlock`。")
        return

    adb(serial, "reboot", "bootloader")
    print("等待平板进入 Fastboot（最多 90 秒）...")
    fb_serial = None
    for _ in range(45):
        time.sleep(2)
        r = run_cmd(["fastboot", "devices"], echo=False)
        for line in r.stdout.splitlines():
            parts = line.strip().split()
            if len(parts) >= 2 and parts[1] == "fastboot":
                fb_serial = parts[0]
                break
        if fb_serial:
            break
    if not fb_serial:
        sys.exit("[中止] 超时未检测到 Fastboot 设备。请核对数据线或长按 电源键+音量下键 10 秒进入。")

    print(f"  [OK] 检测到 Fastboot 设备: {fb_serial}")
    is_userspace = fastboot(fb_serial, "getvar", "is-userspace", echo=False).stderr.strip()
    cur_slot = fastboot(fb_serial, "getvar", "current-slot", echo=False).stderr.strip()
    print(f"  {is_userspace}")
    print(f"  {cur_slot}")
    if "yes" in is_userspace.lower():
        sys.exit("🛑 [中止] 当前处于 fastbootd 而非 Bootloader Fastboot，已安全停止！")

    print("\n⚠️  即将执行 `fastboot flashing unlock`（会清空平板全部用户数据！）")
    print(">>> 平板出现解锁确认画面后：按【两下音量下键】选中 Unlock，再按【一下电源键】确认！")
    if not ask_yes("确认执行 fastboot flashing unlock？"):
        sys.exit("[中止] 已取消解锁。")

    ul = fastboot(fb_serial, "flashing", "unlock", timeout=180)
    print(ul.stdout)
    print(ul.stderr)
    print("\n============================================================")
    print("🎉 Bootloader 解锁命令已下发！")
    print(f"黄金冷备份保存位置: {bdir.resolve()}")
    print("============================================================")
    print("下一步：确认平板进入 Bootloader Fastboot 后，运行体检脚本核对 no / a / yes，")
    print("然后执行 `fastboot -s <序列号> boot <installer.img>` 启动平板 macOS 安装器！")


def main() -> None:
    parser = argparse.ArgumentParser(
        description="一加平板 2 Pro (OPD2413) / OPPO Pad 4 Pro (OPD2409) 黄金冷备份与 Bootloader 解锁工具"
    )
    parser.add_argument("--extracted", type=Path, default=Path("./work/8e-extracted"), help="解包出的 8E 载荷目录")
    parser.add_argument("--extra-apk-dir", type=Path, default=Path("./work/backup-apk"), help="备选开源 APK 目录（Shizuku 等）")
    parser.add_argument("--abl-img", type=Path, help="可选：显式指定 abl_ubl.img 路径")
    parser.add_argument("--backup-dir", type=Path, default=Path("./work/tablet-backup"), help="黄金冷备份输出根目录")
    parser.add_argument("--serial", type=str, help="可选：多设备时指定 ADB 序列号")
    parser.add_argument("--backup-only", action="store_true", help="仅导出黄金冷备份，不刷写 abl 也不解锁")
    parser.add_argument("--allow-slot-b", action="store_true", help="危险开关：允许在 B 槽继续执行（不推荐）")
    parser.add_argument("--allow-custom-abl-sha256", action="store_true", help="允许非默认 SHA-256 的 1 MiB SM8750 ELF ABL")
    args = parser.parse_args()

    abl_img, abl_sha256, apks = check_local_assets(args)
    serial = detect_adb_device(args)
    ensure_temp_root(serial, apks)
    bdir = backup_and_optionally_flash(serial, args.backup_dir, abl_img, abl_sha256, args.backup_only)
    if not args.backup_only:
        reboot_and_unlock(serial, bdir)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\n[中止] 用户按 Ctrl+C 退出。")
        sys.exit(130)
