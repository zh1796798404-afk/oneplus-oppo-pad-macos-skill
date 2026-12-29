#!/usr/bin/env python3
"""
跨平台 SM8750 (8E) 解锁工具包纯静态解包与校验脚本（macOS / Linux / Windows）
================================================================================
以纯只读二进制方式从社区 PyInstaller 单文件 `.exe`（或 `.zip`）静态提取内部文件，
无需 Windows 电脑、无需虚拟机、绝不执行任何 `.exe`。

防变砖校验（全部硬失败，exit 非零）：
  1. 提取出的 `abl_ubl.img` 必须精确 1,048,576 字节 (1 MiB)，且是 32 位小端 ARM ELF 可执行文件；
  2. 拒绝包含 SM8850 / 8E5 特征的镜像或文件名；
  3. SHA-256 必须匹配已知 SM8750 (8E) 工程 ABL；未知哈希默认硬失败，
     只有显式传 --allow-custom-abl-sha256 才接受并醒目告警（刷写脚本仍需同样显式放行）；
  4. 必须同时提取出 KernelSU.apk 与 base.apk（或 Shark.apk）；
  5. 对提取出的所有 `.apk` 运行 zipfile.testzip() CRC 完整性检查；
  6. 对归档条目设置单文件/总量上限，防止畸形归档或解压炸弹写爆磁盘。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import struct
import sys
import zipfile
import zlib
from pathlib import Path

PYI_MAGIC = b"MEI\x0c\x0b\x0a\x0b\x0e"
EXPECTED_ABL_SIZE = 1048576
KNOWN_SM8750_ABL_SHA256 = "2ecda4c71c893b27863aade8c74d273720a94ef0b89188dc9cb4d313ccf20a72"
USEFUL_SUFFIXES = (".img", ".apk", ".bin", ".txt", ".md")
MAX_ENTRY_BYTES = 256 * 1024 * 1024
MAX_TOTAL_BYTES = 1024 * 1024 * 1024


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def safe_rel_path(name: str) -> Path:
    cleaned = name.replace("\\", "/").lstrip("/")
    parts = [p for p in Path(cleaned).parts if p not in ("", ".", "..")]
    if not parts:
        raise ValueError(f"非法归档文件名: {name!r}")
    return Path(*parts)


def is_arm32_elf_executable(data: bytes) -> bool:
    if len(data) < 52 or not data.startswith(b"\x7fELF"):
        return False
    ei_class, ei_data = data[4], data[5]
    if ei_class != 1 or ei_data != 1:  # ELFCLASS32 + ELFDATA2LSB
        return False
    e_type, e_machine = struct.unpack_from("<HH", data, 16)
    return e_type == 2 and e_machine == 40  # ET_EXEC + EM_ARM


def _write_payload(dest: Path, payload: bytes) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_bytes(payload)


def extract_pyinstaller_exe(
    exe_path: Path, out_dir: Path, extract_all: bool
) -> list[Path]:
    raw = exe_path.read_bytes()
    cookie_pos = raw.rfind(PYI_MAGIC)
    if cookie_pos < 0:
        raise RuntimeError(
            "未在文件中找到 PyInstaller 归档标记 (MEI cookie)。"
            "若这不是 PyInstaller 打包的 .exe，请确认输入文件是否正确，或改传 .zip 压缩包。"
        )

    remaining = len(raw) - cookie_pos
    if remaining >= 88:
        cookie_size = 88
        _, pkg_len, toc_off, toc_len, pyver = struct.unpack_from(
            "!8siiii", raw, cookie_pos
        )
    elif remaining >= 24:
        cookie_size = 24
        _, pkg_len, toc_off, toc_len, pyver = struct.unpack_from(
            "!8siiii", raw, cookie_pos
        )
    else:
        raise RuntimeError(f"PyInstaller cookie 长度异常 ({remaining} 字节)")

    overlay_end = cookie_pos + cookie_size
    overlay_start = overlay_end - pkg_len
    if (
        pkg_len <= 0
        or overlay_start < 0
        or toc_off < 0
        or toc_len <= 0
        or toc_off + toc_len > pkg_len
    ):
        raise RuntimeError(
            f"PyInstaller 归档边界异常 (overlay_start={overlay_start}, toc_off={toc_off}, toc_len={toc_len})"
        )

    print(f"[信息] 识别到 PyInstaller CArchive (Python {pyver}, 归档 {pkg_len:,} 字节)")
    toc_pos = overlay_start + toc_off
    toc_end = toc_pos + toc_len
    extracted: list[Path] = []
    total_written = 0

    cursor = toc_pos
    while cursor < toc_end:
        if cursor + 18 > toc_end:
            raise RuntimeError(f"TOC 条目越界 (cursor={cursor})")
        entry_size, dpos, dlen, ulen, cflag, typecode = struct.unpack_from(
            "!iIIIBB", raw, cursor
        )
        if entry_size <= 18 or cursor + entry_size > toc_end:
            raise RuntimeError(f"TOC 条目偏移损坏 (cursor={cursor}, entry_size={entry_size})")
        name_bytes = raw[cursor + 18 : cursor + entry_size].split(b"\x00", 1)[0]
        name = name_bytes.decode("utf-8", errors="replace")
        cursor += entry_size

        lower = name.lower()
        want = extract_all or lower.endswith(USEFUL_SUFFIXES) or "abl" in lower
        if not want:
            continue
        if dlen > MAX_ENTRY_BYTES or ulen > MAX_ENTRY_BYTES:
            raise RuntimeError(
                f"条目 {name!r} 声明大小超过单文件上限 {MAX_ENTRY_BYTES:,} 字节，拒绝解压"
            )
        if dpos < 0 or dlen < 0 or dpos + dlen > pkg_len:
            raise RuntimeError(f"条目 {name!r} 数据偏移越界 (dpos={dpos}, dlen={dlen})")

        payload = raw[overlay_start + dpos : overlay_start + dpos + dlen]
        if cflag == 1:
            try:
                dec = zlib.decompressobj()
                payload = dec.decompress(payload, MAX_ENTRY_BYTES + 1)
                if len(payload) > MAX_ENTRY_BYTES or dec.unconsumed_tail:
                    raise RuntimeError(f"条目 {name!r} 解压后超过单文件上限 {MAX_ENTRY_BYTES:,} 字节")
                payload += dec.flush()
            except zlib.error as exc:
                raise RuntimeError(f"条目 {name!r} zlib 解压失败: {exc}") from exc
        if ulen and len(payload) != ulen:
            raise RuntimeError(f"条目 {name} 解压长度不符: got {len(payload)} != expected {ulen}")
        if total_written + len(payload) > MAX_TOTAL_BYTES:
            raise RuntimeError(f"提取总量超过上限 {MAX_TOTAL_BYTES:,} 字节，拒绝继续")

        rel = safe_rel_path(name)
        dest = out_dir / rel
        _write_payload(dest, payload)
        total_written += len(payload)
        extracted.append(dest)
        print(f"  [提取] {rel} ({len(payload):,} 字节, type={typecode})")

    return extracted


def extract_zip_pack(zip_path: Path, out_dir: Path, extract_all: bool) -> list[Path]:
    extracted: list[Path] = []
    total_written = 0
    with zipfile.ZipFile(zip_path, "r") as zf:
        for info in zf.infolist():
            if info.is_dir():
                continue
            lower = info.filename.lower()
            want = extract_all or lower.endswith(USEFUL_SUFFIXES) or "abl" in lower
            if not want:
                continue
            if info.file_size > MAX_ENTRY_BYTES:
                raise RuntimeError(
                    f"条目 {info.filename!r} 声明大小 {info.file_size:,} 超过单文件上限 {MAX_ENTRY_BYTES:,}"
                )
            rel = safe_rel_path(info.filename)
            dest = out_dir / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            chunks: list[bytes] = []
            written = 0
            with zf.open(info, "r") as src:
                while True:
                    chunk = src.read(1024 * 1024)
                    if not chunk:
                        break
                    written += len(chunk)
                    if written > MAX_ENTRY_BYTES:
                        raise RuntimeError(
                            f"条目 {info.filename!r} 实际解压超过单文件上限 {MAX_ENTRY_BYTES:,}"
                        )
                    if total_written + written > MAX_TOTAL_BYTES:
                        raise RuntimeError(f"提取总量超过上限 {MAX_TOTAL_BYTES:,} 字节，拒绝继续")
                    chunks.append(chunk)
            payload = b"".join(chunks)
            dest.write_bytes(payload)
            total_written += len(payload)
            extracted.append(dest)
            print(f"  [提取] {rel} ({len(payload):,} 字节)")
    return extracted


def validate_outputs(files: list[Path], allow_custom_abl: bool) -> int:
    print("\n=== 载荷安全与完整性校验 ===")
    issues = 0
    abl_found = False
    names = {p.name.lower() for p in files}

    for path in files:
        lower = path.name.lower()
        if lower.endswith(".apk"):
            try:
                with zipfile.ZipFile(path, "r") as zf:
                    bad = zf.testzip()
                if bad is not None:
                    print(f"  ❌ APK 损坏 ({path.name}): 内部条目 {bad} CRC 失败")
                    issues += 1
                elif path.stat().st_size == 0:
                    print(f"  ❌ APK 为空文件: {path.name}")
                    issues += 1
                else:
                    print(f"  ✅ APK ZIP/CRC 完整: {path.name} ({path.stat().st_size / (1024 * 1024):.2f} MiB)")
            except Exception as exc:
                print(f"  ❌ APK 无法打开 ({path.name}): {exc}")
                issues += 1

        elif lower.endswith(".img") and "abl" in lower:
            abl_found = True
            data = path.read_bytes()
            digest = sha256_bytes(data)
            print(f"  检查 ABL 镜像: {path.name} ({len(data):,} 字节, sha256={digest})")
            if len(data) != EXPECTED_ABL_SIZE:
                print(f"    ❌ 大小异常！期望 {EXPECTED_ABL_SIZE:,} 字节 (1 MiB)，实际 {len(data):,} 字节")
                issues += 1
            if not is_arm32_elf_executable(data):
                print("    ❌ 不是合法的 32 位小端 ARM ELF 可执行文件（需要 ELF32/LSB/ET_EXEC/EM_ARM）")
                issues += 1
            lower_ascii = data.lower()
            if b"sm8850" in lower_ascii or "8e5" in path.name.lower():
                print("    🛑 [致命拦截] 镜像包含 SM8850 / 8E5 特征！严禁用于 SM8750 (8E) 平板！")
                issues += 1
            if digest == KNOWN_SM8750_ABL_SHA256:
                print("    ✅ SHA-256 与社区验证的 SM8750 (8E) 工程 abl_ubl.img 完全一致")
            elif allow_custom_abl:
                print("    ⚠️  [显式放行] SHA-256 不在已知基准；因你传了 --allow-custom-abl-sha256，按自定义镜像处理。")
                print("       这不代表它已验证：刷写脚本仍需再次显式放行，任何后果由操作者承担。")
            else:
                print("    ❌ SHA-256 与已知 SM8750 (8E) 工程 ABL 基准不一致，拒绝把它当作已验证载荷。")
                print("       若你确实有可信来源的新版 SM8750 ABL，请先自行核对哈希/来源，再显式加 --allow-custom-abl-sha256。")
                issues += 1

    if not abl_found:
        print("  ❌ 未找到名称含 `abl` 的 `.img` 镜像；可先加 --all 查看归档内全部条目")
        issues += 1
    if "kernelsu.apk" not in names:
        print("  ❌ 缺少必需的 KernelSU.apk（管理器）")
        issues += 1
    if not ({"base.apk", "shark.apk"} & names):
        print("  ❌ 缺少必需的 base.apk（Shark 提权工具）")
        issues += 1
    return issues


def main() -> int:
    parser = argparse.ArgumentParser(description="纯 Python 静态解包 SM8750 (8E) 解锁 .exe / .zip 工具")
    parser.add_argument("archive", type=Path, help="待解包的社区 8E 解锁 .exe 或 .zip 路径")
    parser.add_argument("--out", type=Path, default=Path("./work/8e-extracted"), help="提取输出目录")
    parser.add_argument("--all", action="store_true", help="提取归档内全部条目（默认只提取 .img/.apk/.bin/.txt/.md）")
    parser.add_argument(
        "--allow-custom-abl-sha256",
        action="store_true",
        help="显式接受未知 SHA-256 的 1 MiB ARM32 ELF ABL（仍做结构检查；不推荐）",
    )
    args = parser.parse_args()

    if not args.archive.is_file():
        print(f"[错误] 文件不存在: {args.archive}", file=sys.stderr)
        return 1
    if "8e5" in args.archive.name.lower() or "8850" in args.archive.name.lower():
        print(
            f"🛑 [致命拦截] 输入文件名含 8E5/8850 ({args.archive.name})！"
            "一加平板 2 Pro / OPPO Pad 4 Pro 是骁龙 8E (SM8750)，绝不能使用 8E5 解锁文件！",
            file=sys.stderr,
        )
        return 1

    args.out.mkdir(parents=True, exist_ok=True)
    print(f"输入文件: {args.archive} ({args.archive.stat().st_size:,} 字节)")
    print(f"输出目录: {args.out.resolve()}\n")
    try:
        if zipfile.is_zipfile(args.archive):
            files = extract_zip_pack(args.archive, args.out, args.all)
        else:
            files = extract_pyinstaller_exe(args.archive, args.out, args.all)
        if not files:
            print("[错误] 未提取到任何匹配文件，可尝试添加 --all 查看归档内容。", file=sys.stderr)
            return 1
        manifest = {
            "source_archive": args.archive.name,
            "files": [
                {"path": str(p.relative_to(args.out)), "size": p.stat().st_size, "sha256": sha256_file(p)}
                for p in files
            ],
        }
        (args.out / "extraction-manifest.json").write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
    except (RuntimeError, ValueError, OSError, zipfile.BadZipFile, zlib.error) as exc:
        print(f"\n❌ [解包失败] {exc}", file=sys.stderr)
        return 1

    issues = validate_outputs(files, args.allow_custom_abl_sha256)
    if issues:
        print(f"\n❌ 检测到 {issues} 项校验问题，未通过，请勿刷入！", file=sys.stderr)
        return 1
    print(f"\n🎉 静态解包与全部硬性校验通过！文件位于: {args.out.resolve()}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
