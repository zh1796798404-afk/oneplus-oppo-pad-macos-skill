#!/usr/bin/env python3
"""Shared, dependency-free helpers for the OnePlus Pad 2 Pro / OPPO Pad 4 Pro skill.

All safety decisions live here so every entry-point script applies the same
fail-closed rules (model whitelist, OS version policy, Fastboot variable parsing,
checksum parsing).
"""

from __future__ import annotations

import hashlib
import re
from pathlib import Path

# Models covered by the unlock / cold-backup / flash workflow.
FLASH_ALLOWED_MODELS = frozenset({"OPD2413", "OPD2409"})

# Upstream installer.img can also recognise OPD2415 (OnePlus Pad 3), but this
# skill's unlock + ABL workflow is only validated for the two models above.
INSTALLER_COMPATIBLE_MODELS = frozenset({"OPD2413", "OPD2409", "OPD2415"})

SUPPORTED_ANDROID_MAJORS = frozenset({15, 16})
_HEX64 = re.compile(r"^[0-9a-f]{64}$")


class CheckError(ValueError):
    """Raised when a safety-relevant value is missing or malformed."""


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def normalize_sha256(value: str) -> str:
    """Return a lowercase 64-hex SHA-256 or raise CheckError."""
    digest = (value or "").strip().lower()
    if not _HEX64.fullmatch(digest):
        raise CheckError(f"不是合法的 SHA-256（需要 64 位十六进制）: {value!r}")
    return digest


def parse_fastboot_vars(text: str) -> dict[str, str]:
    """Parse `fastboot getvar` output (stdout + stderr).

    Handles optional ``(bootloader) `` prefixes, CRLF line endings, and values
    such as ``no`` / ``yes`` / ``a``. Unknown or malformed lines are ignored;
    callers must treat a missing key as a hard failure.
    """
    result: dict[str, str] = {}
    for raw in (text or "").splitlines():
        line = raw.strip()
        if line.lower().startswith("(bootloader)"):
            line = line[len("(bootloader)") :].strip()
        m = re.match(r"^([A-Za-z][A-Za-z0-9_.-]*)\s*:\s*(.*)$", line)
        if not m:
            continue
        key = m.group(1).lower()
        value = m.group(2).strip()
        if key not in result:
            result[key] = value
    return result


def parse_sha256sum_manifest(text: str) -> dict[str, str]:
    """Parse `sha256sum`-style lines into {normalized relative name: digest}."""
    entries: dict[str, str] = {}
    for raw in (text or "").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        parts = line.split(None, 1)
        if len(parts) != 2:
            continue
        digest = parts[0].lower()
        if not _HEX64.fullmatch(digest):
            continue
        name = parts[1].strip().lstrip("*").replace("\\", "/")
        while name.startswith("./"):
            name = name[2:]
        if name:
            entries[name] = digest
    return entries


def _leading_major(value: str) -> int | None:
    m = re.match(r"^\s*[vV]?(\d{1,3})(?:\.|$)", value or "")
    return int(m.group(1)) if m else None


def _oplusrom_major(value: str) -> int | None:
    """Parse V16.x / 16.x / ColorOS V16.x / OPlusROM 16.x style properties."""
    m = re.match(
        r"^\s*(?:(?:coloros|oplusrom|oxygenos)[\s_:\-]*)?[vV]?(\d{1,3})(?:\.|$)",
        value or "",
        re.IGNORECASE,
    )
    return int(m.group(1)) if m else None


def _explicit_coloros_major(value: str) -> int | None:
    """Return an explicitly stated ColorOS/ROM major >= 15, else None.

    OPPO/OnePlus build strings contain internal generation counters such as
    ``OPD2413_11.C.34`` which are NOT the ColorOS major version. We therefore
    only treat explicit ``ColorOS 17`` markers or a leading version token
    >= 15 (e.g. ``OPD2413_17.0.0.100``) as a declared major >= 15.
    """
    low = (value or "").lower()
    m = re.search(r"coloros[\s_-]*v?(\d{1,3})(?:\.|\b)", low)
    if m:
        major = int(m.group(1))
        if major >= 15:
            return major
    m = re.search(r"(?:^|[_\-\s])v?(\d{1,3})\.", low)
    if m:
        major = int(m.group(1))
        if major >= 15:
            return major
    return None


def explicit_blocked_rom_major(*values: str) -> int | None:
    """Return the first explicitly declared ColorOS/ROM major >= 17, if any."""
    for value in values:
        major = _explicit_coloros_major(value)
        if major is not None and major >= 17:
            return major
    return None


def check_os_version(
    android_release: str,
    oplusrom: str = "",
    display_id: str = "",
    ota: str = "",
) -> tuple[bool, str]:
    """Fail-closed policy check for stock Android / ColorOS version.

    Allowed: Android 15/16 (ColorOS 15/16) with no explicit ColorOS >= 17 marker.
    Blocked: Android/ColorOS 17+, other majors, missing/unparseable release.
    """
    android_major = _leading_major(android_release)

    # Explicit ColorOS >= 17 markers in any ROM property win over everything.
    for label, value in (
        ("oplusrom", oplusrom),
        ("display.id", display_id),
        ("ota", ota),
    ):
        declared = _explicit_coloros_major(value)
        if declared is not None and declared >= 17:
            return (
                False,
                f"{label}={value!r} 声明了 ColorOS/ROM {declared}（ColorOS 17 或更高）",
            )

    if android_major is None:
        return (
            False,
            f"无法从 ro.build.version.release={android_release!r} 判断 Android 主版本，按未知版本拒绝",
        )
    if android_major >= 17:
        return False, f"检测到 Android {android_major}（ColorOS 17 或更高）"
    if android_major not in SUPPORTED_ANDROID_MAJORS:
        return (
            False,
            f"Android {android_major} 不在已验证范围（仅支持 Android/ColorOS 15、16）",
        )

    # ro.build.version.oplusrom normally starts with the ColorOS major (V16.x).
    if (oplusrom or "").strip():
        oplus_major = _oplusrom_major(oplusrom)
        low = oplusrom.lower()
        if oplus_major is not None and oplus_major >= 17:
            return False, f"oplusrom={oplusrom!r} 指向 ColorOS {oplus_major}"
        if (oplus_major is not None and oplus_major < 15) or (
            "coloros" in low and oplus_major is None
        ):
            return False, f"oplusrom={oplusrom!r} 版本无法确认在支持范围内"

    detail = f"Android {android_major}"
    if (oplusrom or "").strip():
        detail += f" / ROM {oplusrom.strip()}"
    return True, detail


def manifest_errors(directory: Path, required: tuple[str, ...] | list[str] | None = None) -> list[str]:
    """Verify every entry of directory/SHA256SUMS.txt. Returns a list of errors.

    If required names are supplied, each must be present in the manifest.
    """
    errors: list[str] = []
    manifest = directory / "SHA256SUMS.txt"
    if not manifest.is_file():
        return [f"缺少校验清单: {manifest}"]
    entries = parse_sha256sum_manifest(manifest.read_text(encoding="utf-8", errors="replace"))
    if not entries:
        return [f"校验清单为空或格式无效: {manifest}"]
    for name in required or []:
        if name not in entries:
            errors.append(f"校验清单未包含必需文件: {name}")
    for name, expected in entries.items():
        candidate = directory / name
        if not candidate.is_file():
            errors.append(f"校验清单中的文件不存在: {name}")
            continue
        actual = sha256_file(candidate)
        if actual != expected:
            errors.append(f"SHA-256 不匹配: {name}（实际 {actual} != 期望 {expected}）")
    return errors
