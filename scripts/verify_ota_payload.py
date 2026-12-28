#!/usr/bin/env python3
"""
OPPO / 一加官方完整全量包 (Full OTA .zip) 真校验脚本
======================================================
为什么需要这个脚本？
  OPPO / 一加全量包文件名常是一串 32 位十六进制字符（如 c2a594cf...zip），
  那是服务器 UUID，并不是整包 MD5！直接对比文件 MD5 必然对不上。

本脚本直接读取压缩包内的：
  1. `META-INF/com/android/metadata`（确认设备型号、OTA 类型是否为完整包、精确版本号）
  2. `payload_properties.txt`（读取官方 `FILE_HASH` Base64 SHA-256 与 `FILE_SIZE`）
  3. 流式计算 `payload.bin` 真实 SHA-256 与字节长度，进行密码学级校验。
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import sys
import zipfile
from pathlib import Path


def parse_kv(text: str) -> dict[str, str]:
    result: dict[str, str] = {}
    for line in text.splitlines():
        if "=" in line:
            k, v = line.split("=", 1)
            result[k.strip()] = v.strip()
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description="校验 OPPO / 一加全量包内 payload.bin 的真实 SHA-256")
    parser.add_argument("ota_zip", type=Path, help="官方完整全量包 .zip 路径")
    args = parser.parse_args()

    if not args.ota_zip.is_file():
        sys.exit(f"[错误] 文件不存在: {args.ota_zip}")

    print(f"正在校验全量包: {args.ota_zip} ({args.ota_zip.stat().st_size / (1024 ** 3):.2f} GiB)")

    with zipfile.ZipFile(args.ota_zip, "r") as zf:
        names = set(zf.namelist())

        if "META-INF/com/android/metadata" in names:
            meta = parse_kv(zf.read("META-INF/com/android/metadata").decode("utf-8", errors="replace"))
            print("\n=== 官方元数据 (metadata) ===")
            for key in ("ota-type", "pre-device", "post-build", "post-build-incremental", "ota_version"):
                if key in meta:
                    print(f"  {key:24s}: {meta[key]}")
            if meta.get("ota-type") and meta["ota-type"].upper() != "AB":
                print(f"  ⚠️  ota-type 不是 AB ({meta['ota-type']})，请确认是否为标准 A/B 完整包。")
            post_build = meta.get("post-build", "")
            if "/17/" in post_build or "_17." in post_build:
                print("  🛑 [警告] 元数据疑似 ColorOS 17 / Android 17！请勿使用 ColorOS 17 全量包！")

        if "payload_properties.txt" not in names or "payload.bin" not in names:
            sys.exit("[错误] 压缩包缺少 payload_properties.txt 或 payload.bin，不是标准 A/B 完整全量包！")

        props = parse_kv(zf.read("payload_properties.txt").decode("utf-8", errors="replace"))
        expected_b64 = props.get("FILE_HASH", "")
        expected_size = int(props.get("FILE_SIZE", "0"))
        if not expected_b64 or not expected_size:
            sys.exit(f"[错误] payload_properties.txt 缺少 FILE_HASH 或 FILE_SIZE: {props}")

        expected_hex = base64.b64decode(expected_b64).hex()
        info = zf.getinfo("payload.bin")
        print(f"\n=== 校验 payload.bin ({info.file_size / (1024 ** 3):.2f} GiB) ===")
        print(f"  期望大小:   {expected_size:,} 字节")
        print(f"  期望 SHA256: {expected_hex}")

        if info.file_size != expected_size:
            sys.exit(f"❌ 大小不匹配！压缩包内 payload.bin 为 {info.file_size:,} 字节 != 期望 {expected_size:,} 字节")

        h = hashlib.sha256()
        done = 0
        last_pct = -1
        with zf.open(info, "r") as stream:
            while chunk := stream.read(4 * 1024 * 1024):
                h.update(chunk)
                done += len(chunk)
                pct = done * 100 // expected_size
                if pct >= last_pct + 10:
                    print(f"  计算进度: {pct}% ...", flush=True)
                    last_pct = pct

        actual_hex = h.hexdigest()
        print(f"  实测 SHA256: {actual_hex}")

        if actual_hex != expected_hex:
            sys.exit("❌ 校验失败！payload.bin 损坏或下载不完整，严禁刷入！")

        print("\n✅ 校验通过：payload.bin 真实 SHA-256 与官方清单完全一致，可安全推送到 /sdcard/ 进行本地安装！")


if __name__ == "__main__":
    main()
