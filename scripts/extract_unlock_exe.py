#!/usr/bin/env python3
"""
跨平台 SM8750 (8E) 解锁工具包纯静态解包与校验脚本（macOS / Linux / Windows）
================================================================================
以纯只读二进制方式从社区 PyInstaller 单文件 `.exe`（或 `.zip`）静态提取内部文件，
无需 Windows 电脑、无需虚拟机、绝不执行任何 `.exe`！

内置防变砖校验：
  1. 校验提取出的 `abl` 镜像必须为精确 1,048,576 字节 (1 MiB) 且为合法 ELF 文件；
  2. 检测并拦截误下的骁龙 8 Elite Gen 5 (SM8850 / 8E5) 镜像；
  3. 核对社区广泛验证的 SM8750 (8E) 工程 ABL SHA-256；
  4. 对提取出的所有 `.apk` 运行 `zipfile.testzip()` 完整性检查。
"""

from __future__ import annotations

import argparse
import hashlib
import struct
import sys
import zipfile
import zlib
from pathlib import Path

PYI_MAGIC = b"MEI\x0c\x0b\x0a\x0b\x0e"
EXPECTED_ABL_SIZE = 1048576
KNOWN_SM8750_ABL_SHA256 = "2ecda4c71c893b27863aade8c74d273720a94ef0b89188dc9cb4d313ccf20a72"
USEFUL_SUFFIXES = (".img", ".apk", ".bin", ".txt", ".md")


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


def extract_pyinstaller_exe(exe_path: Path, out_dir: Path, extract_all: bool) -> list[Path]:
    raw = exe_path.read_bytes()
    cookie_pos = raw.rfind(PYI_MAGIC)
    if cookie_pos < 0:
        raise RuntimeError(
            "未在文件中找到 PyInstaller 归档标记 (MEI cookie)。"
            "若这不是 PyInstaller 打包的 .exe，请确认输入文件是否正确，或改传 .zip 压缩包。"
        )

    # PyInstaller 2.1+ cookie = 88 bytes (magic 8 + pkg_len 4 + toc_off 4 + toc_len 4 + pyver 4 + pylibname 64)
    # PyInstaller 2.0  cookie = 24 bytes (magic 8 + pkg_len 4 + toc_off 4 + toc_len 4 + pyver 4)
    remaining = len(raw) - cookie_pos
    if remaining >= 88:
        cookie_size = 88
        _, pkg_len, toc_off, toc_len, pyver = struct.unpack_from("!8siiii", raw, cookie_pos)
    elif remaining >= 24:
        cookie_size = 24
        _, pkg_len, toc_off, toc_len, pyver = struct.unpack_from("!8siiii", raw, cookie_pos)
    else:
        raise RuntimeError(f"PyInstaller cookie 长度异常 ({remaining} 字节)")

    overlay_end = cookie_pos + cookie_size
    overlay_start = overlay_end - pkg_len
    if overlay_start < 0 or toc_off < 0 or toc_len <= 0 or overlay_start + toc_off + toc_len > len(raw):
        raise RuntimeError(
            f"PyInstaller 归档边界异常 (overlay_start={overlay_start}, toc_off={toc_off}, toc_len={toc_len})"
        )

    print(f"[信息] 识别到 PyInstaller CArchive (Python {pyver}, 归档 {pkg_len:,} 字节)")
    toc_pos = overlay_start + toc_off
    toc_end = toc_pos + toc_len
    extracted: list[Path] = []

    cursor = toc_pos
    while cursor < toc_end:
        entry_size, dpos, dlen, ulen, cflag, typecode = struct.unpack_from("!iIIIBB", raw, cursor)
        if entry_size <= 18 or cursor + entry_size > toc_end:
            raise RuntimeError(f"TOC 条目偏移损坏 (cursor={cursor}, entry_size={entry_size})")
        name_bytes = raw[cursor + 18 : cursor + entry_size].split(b"\x00", 1)[0]
        name = name_bytes.decode("utf-8", errors="replace")
        cursor += entry_size

        lower = name.lower()
        want = extract_all or lower.endswith(USEFUL_SUFFIXES) or "abl" in lower
        if not want:
            continue

        payload = raw[overlay_start + dpos : overlay_start + dpos + dlen]
        if cflag == 1:
            payload = zlib.decompress(payload)
        if ulen and len(payload) != ulen:
            raise RuntimeError(f"条目 {name} 解压长度不符: got {len(payload)} != expected {ulen}")

        rel = safe_rel_path(name)
        dest = out_dir / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(payload)
        extracted.append(dest)
        print(f"  [提取] {rel} ({len(payload):,} 字节, type={chr(typecode) if 32 <= typecode < 127 else typecode})")

    return extracted


def extract_zip_pack(zip_path: Path, out_dir: Path, extract_all: bool) -> list[Path]:
    extracted: list[Path] = []
    with zipfile.ZipFile(zip_path, "r") as zf:
        for info in zf.infolist():
            if info.is_dir():
                continue
            lower = info.filename.lower()
            want = extract_all or lower.endswith(USEFUL_SUFFIXES) or "abl" in lower
            if not want:
                continue
            rel = safe_rel_path(info.filename)
            dest = out_dir / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(zf.read(info))
            extracted.append(dest)
            print(f"  [提取] {rel} ({info.file_size:,} 字节)")
    return extracted


def validate_outputs(files: list[Path]) -> int:
    print("\n=== 载荷安全与完整性校验 ===")
    issues = 0
    abl_found = False

    for path in files:
        lower = path.name.lower()
        if lower.endswith(".apk"):
            try:
                with zipfile.ZipFile(path, "r") as zf:
                    bad = zf.testzip()
                if bad is not None:
                    print(f"  ❌ APK 损坏 ({path.name}): 内部条目 {bad} CRC 失败")
                    issues += 1
                else:
                    print(f"  ✅ APK 完整: {path.name} ({path.stat().st_size / (1024 * 1024):.2f} MiB)")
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
            if not data.startswith(b"\x7fELF"):
                print("    ❌ 不是合法 ELF 镜像（缺少 \\x7fELF 文件头）！")
                issues += 1
            lower_ascii = data.lower()
            if b"sm8850" in lower_ascii or "8e5" in path.name.lower():
                print("    🛑 [致命拦截] 镜像包含 SM8850 / 8E5 特征！严禁用于 SM8750 (8E) 平板！")
                issues += 1
            if digest == KNOWN_SM8750_ABL_SHA256:
                print("    ✅ SHA-256 与社区广泛验证的 SM8750 (8E) 工程 abl_ubl.img 完全一致！")
            else:
                print(
                    "    ⚠️  SHA-256 与预设基准不同；若这是更新版本的 SM8750 工程 ABL，请务必二次核对来源后方可刷入。"
                )

    if not abl_found:
        print("  ⚠️  未在提取文件中发现名称含 `abl` 的 `.img` 文件，请加 --all 检查归档内所有条目。")
        issues += 1

    return issues


def main() -> None:
    parser = argparse.ArgumentParser(description="纯 Python 静态解包 SM8750 (8E) 解锁 .exe / .zip 工具")
    parser.add_argument("archive", type=Path, help="待解包的社区 8E 解锁 .exe 或 .zip 路径")
    parser.add_argument("--out", type=Path, default=Path("./work/8e-extracted"), help="提取输出目录")
    parser.add_argument("--all", action="store_true", help="提取归档内全部条目（默认只提取 .img/.apk/.bin/.txt/.md）")
    args = parser.parse_args()

    if not args.archive.is_file():
        sys.exit(f"[错误] 文件不存在: {args.archive}")
    if "8e5" in args.archive.name.lower() or "8850" in args.archive.name.lower():
        sys.exit(
            f"🛑 [致命拦截] 输入文件名含 8E5/8850 ({args.archive.name})！"
            "一加平板 2 Pro / OPPO Pad 4 Pro 是骁龙 8E (SM8750)，绝不能使用 8E5 解锁文件！"
        )

    args.out.mkdir(parents=True, exist_ok=True)
    print(f"输入文件: {args.archive} ({args.archive.stat().st_size:,} 字节)")
    print(f"输出目录: {args.out.resolve()}\n")

    if zipfile.is_zipfile(args.archive):
        files = extract_zip_pack(args.archive, args.out, args.all)
    else:
        files = extract_pyinstaller_exe(args.archive, args.out, args.all)

    if not files:
        sys.exit("[错误] 未提取到任何匹配文件，可尝试添加 --all 查看归档内容。")

    issues = validate_outputs(files)
    if issues:
        sys.exit(f"\n⚠️  检测到 {issues} 项校验问题，请勿刷入异常镜像！")
    print(f"\n🎉 静态解包与全部安全校验通过！文件位于: {args.out.resolve()}")


if __name__ == "__main__":
    main()
