#!/usr/bin/env python3
"""Fail-closed validator for OPPO / OnePlus full A/B OTA zip packages.

两层结论，绝不混为一谈：
  1. 包内一致性：payload.bin 的大小/CRC/SHA-256 是否与同包的
     payload_properties.txt 一致（只能发现下载截断/损坏，不能证明来源）。
  2. 来源认证：把外部可信渠道公布的 payload SHA-256 通过 --expected-sha256
     传入并匹配，才打印“已认证”。

策略门禁（全部硬拦截，任一不满足即非零退出）：
  * META-INF/com/android/metadata 必须存在且含 ota-type=AB、pre-device、post-build；
  * pre-device 必须精确等于 --device；post-build 必须精确等于 --expect-build；
  * 任何属性显式声明 ColorOS 17+ 即拒绝；
  * ota-type 必须为 AB，显式声明增量（incremental）即拒绝；
  * 未提供 --expected-sha256 且未显式传 --accept-unauthenticated-source 时拒绝
    宣告成功（exit 3），避免把“自洽”误当成“官方正品”。
"""

from __future__ import annotations

import argparse
import base64
import binascii
import hashlib
import re
import sys
import zipfile
from pathlib import Path

from pad_common import CheckError, explicit_blocked_rom_major, normalize_sha256

EXIT_FAIL = 1
EXIT_NEEDS_SOURCE_ACK = 3


def parse_kv(text: str) -> dict[str, str]:
    result: dict[str, str] = {}
    for line in text.splitlines():
        if "=" in line:
            k, v = line.split("=", 1)
            result[k.strip()] = v.strip()
    return result


def fail(message: str) -> int:
    print(f"\n❌ [拦截] {message}", file=sys.stderr)
    return EXIT_FAIL


def validate_metadata(meta: dict[str, str] | None, expected_device: str, expected_build: str) -> str | None:
    """Return an error string, or None if metadata passes every policy gate."""
    if meta is None:
        return "缺少 META-INF/com/android/metadata，无法确认包类型、机型和版本"

    ota_type = meta.get("ota-type", "")
    if not ota_type:
        return "metadata 缺少 ota-type 字段"
    if ota_type.upper() != "AB":
        return f"ota-type={ota_type!r}，不是标准 A/B 全量包（必须为 AB）"
    for key in ("ota-incremental", "incremental"):
        if meta.get(key, "").strip().lower() in {"1", "true", "yes"}:
            return f"metadata 声明 {key}={meta.get(key)!r}，这是增量包，不是完整全量包"
    if "incremental" in ota_type.lower():
        return f"ota-type={ota_type!r} 声明为增量 OTA"

    pre_device = meta.get("pre-device", "").strip()
    if not pre_device:
        return "metadata 缺少 pre-device，无法确认机型"
    # Real packages occasionally list comma/colon separated target names; require
    # the expected model as one exact token, not a loose substring.
    device_tokens = [t for t in re.split(r"[\s,;:]+", pre_device) if t]
    if expected_device not in device_tokens:
        return f"机型不匹配：metadata pre-device={pre_device!r}，期望 {expected_device!r}"

    post_build = meta.get("post-build", "").strip()
    if not post_build:
        return "metadata 缺少 post-build，无法确认目标版本"
    if post_build.casefold() != expected_build.strip().casefold():
        return (
            "目标版本不匹配：metadata post-build="
            f"{post_build!r}，期望当前平板版本 {expected_build!r}；必须使用与当前系统精确同版本的完整包"
        )

    blocked_major = explicit_blocked_rom_major(
        post_build, meta.get("post-build-incremental", ""), meta.get("post-security-patch-level", "")
    )
    if blocked_major is not None:
        return f"目标版本声明了 ColorOS/ROM {blocked_major}（ColorOS 17+ 禁止刷新）: {post_build!r}"
    if "coloros17" in post_build.lower().replace(" ", ""):
        return f"目标版本显式包含 ColorOS 17 标记: {post_build!r}"
    return None


def verify_package(
    ota_zip: Path,
    expected_device: str,
    expected_build: str,
    expected_payload_sha256: str | None,
) -> int:
    if not ota_zip.is_file():
        return fail(f"文件不存在: {ota_zip}")

    expected_external: str | None = None
    if expected_payload_sha256 is not None:
        try:
            expected_external = normalize_sha256(expected_payload_sha256)
        except CheckError as exc:
            return fail(str(exc))

    print(f"待校验全量包: {ota_zip} ({ota_zip.stat().st_size / (1024 ** 3):.2f} GiB)")
    try:
        with zipfile.ZipFile(ota_zip, "r") as zf:
            names = set(zf.namelist())
            meta: dict[str, str] | None = None
            if "META-INF/com/android/metadata" in names:
                meta = parse_kv(
                    zf.read("META-INF/com/android/metadata").decode("utf-8", errors="replace")
                )
                print("\n=== OTA metadata ===")
                for key in (
                    "ota-type",
                    "pre-device",
                    "post-build",
                    "post-build-incremental",
                    "ota_version",
                ):
                    if key in meta:
                        print(f"  {key:24s}: {meta[key]}")

            problem = validate_metadata(meta, expected_device, expected_build)
            if problem:
                return fail(problem)

            if "payload_properties.txt" not in names or "payload.bin" not in names:
                return fail("压缩包缺少 payload_properties.txt 或 payload.bin，不是标准 A/B 全量包")

            props = parse_kv(zf.read("payload_properties.txt").decode("utf-8", errors="replace"))
            expected_b64 = props.get("FILE_HASH", "")
            size_text = props.get("FILE_SIZE", "")
            if not expected_b64 or not size_text:
                return fail(f"payload_properties.txt 缺少 FILE_HASH 或 FILE_SIZE: {props}")
            try:
                internal_digest = base64.b64decode(expected_b64, validate=True)
                expected_size = int(size_text)
            except (binascii.Error, ValueError) as exc:
                return fail(f"payload_properties.txt 的 FILE_HASH/FILE_SIZE 格式非法: {exc}")
            if len(internal_digest) != 32 or expected_size <= 0:
                return fail("FILE_HASH 解码后不是 32 字节 SHA-256，或 FILE_SIZE 非正数")
            internal_hex = internal_digest.hex()

            info = zf.getinfo("payload.bin")
            print(f"\n=== 读取 payload.bin ({info.file_size / (1024 ** 3):.2f} GiB) ===")
            print(f"  包内 FILE_SIZE : {expected_size:,} 字节")
            print(f"  包内 FILE_HASH : {internal_hex}")
            if info.file_size != expected_size:
                return fail(
                    f"大小不匹配：payload.bin 为 {info.file_size:,} 字节 != 包内 FILE_SIZE {expected_size:,}"
                )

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
            print(f"  实测 SHA256    : {actual_hex}")
            if done != expected_size or actual_hex != internal_hex:
                return fail("payload.bin 已损坏或被截断（实测大小/SHA-256 与包内清单不一致），严禁刷入")
    except (zipfile.BadZipFile, OSError, EOFError) as exc:
        return fail(f"无法读取 OTA 压缩包: {exc}")

    print("\n[通过] 包内一致性：payload.bin 字节数、CRC 与 SHA-256 均与同包清单自洽。")
    if expected_external is not None:
        if actual_hex != expected_external:
            return fail(
                "payload.bin 与外部提供的可信 SHA-256 不一致：\n"
                f"  实测       = {actual_hex}\n  外部可信值 = {expected_external}\n"
                "这可能是下载到了被替换/重打包的文件，或可信值对应另一个版本。"
            )
        print("[认证] 来源认证：payload.bin SHA-256 与外部提供的可信值一致。")
        print(
            "\n✅ 校验通过：metadata 门禁、包内完整性与外部可信 SHA-256 全部匹配。"
            "\n   下一步仍需按 slot-b-to-slot-a.md 规范推送并由平板原厂升级器验签安装。"
        )
        return 0

    print(
        "\n⚠️  [未认证来源] 以上只证明包内数据与包内清单自洽（防截断/损坏），"
        "\n    无法证明它由 OPPO / 一加官方发布：能同时改 payload 和同包清单的人可以伪造这一结果。"
        "\n    要完成来源认证，请从独立可信渠道取得 payload.bin 的 SHA-256 后传 --expected-sha256 <64位十六进制>。"
    )
    return EXIT_NEEDS_SOURCE_ACK


def main() -> int:
    parser = argparse.ArgumentParser(
        description="校验 OPPO / 一加 A/B 全量包：metadata 硬门禁 + payload 完整性/可信哈希"
    )
    parser.add_argument("ota_zip", type=Path, help="完整全量包 .zip 路径")
    parser.add_argument(
        "--device", required=True, choices=["OPD2413", "OPD2409"], help="当前平板型号（必须精确匹配）"
    )
    parser.add_argument(
        "--expect-build", required=True, help="当前平板精确版本号（如 ro.build.display.id / 设置里的完整版本号）"
    )
    parser.add_argument(
        "--expected-sha256",
        help="可选但推荐的独立可信渠道公布的 payload.bin SHA-256（64 位十六进制）",
    )
    parser.add_argument(
        "--accept-unauthenticated-source",
        action="store_true",
        help="明确接受‘仅包内自洽、未认证来源’并继续；不带此开关时未认证只返回 exit 3",
    )
    args = parser.parse_args()

    code = verify_package(args.ota_zip, args.device, args.expect_build, args.expected_sha256)
    if code == EXIT_NEEDS_SOURCE_ACK:
        if args.accept_unauthenticated_source:
            print(
                "\n[继续] 已显式传 --accept-unauthenticated-source："
                "仅凭包内自洽继续本地安装；来源真实性由你自行确认。"
            )
            return 0
        print(
            "\n[停止] 未提供 --expected-sha256 且未显式接受未认证来源（--accept-unauthenticated-source）。"
            "\n      不要把它当成‘官方正品已认证’。确认下载来源可信、只是想做防截断检查时，"
            "\n      才显式追加 --accept-unauthenticated-source 复跑。",
            file=sys.stderr,
        )
    return code


if __name__ == "__main__":
    sys.exit(main())
