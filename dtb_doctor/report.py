"""Boot report analysis with secure archive handling."""
from __future__ import annotations

import io
import re
import tarfile
import tempfile
import zipfile
from pathlib import Path
from typing import Any


class UnsafeArchiveError(Exception):
    pass


MAX_TOTAL_SIZE = 50 * 1024 * 1024  # 50 MB
MAX_FILE_SIZE = 5 * 1024 * 1024    # 5 MB per file
MAX_FILES = 200


def _check_path(member_name: str) -> bool:
    """Prevent path traversal."""
    p = Path(member_name)
    try:
        p.resolve().relative_to(Path("/"))
    except ValueError:
        return False
    return ".." not in member_name.split("/")


def extract_archive_safe(archive_path: Path) -> dict[str, bytes]:
    """Securely extract a zip or tar archive, returning filename -> content mapping."""
    total_size = 0
    extracted: dict[str, bytes] = {}
    suffix = archive_path.suffix.lower()

    if suffix == ".zip":
        with zipfile.ZipFile(archive_path, "r") as zf:
            for info in zf.infolist():
                if info.is_dir():
                    continue
                if not _check_path(info.filename):
                    raise UnsafeArchiveError(f"Path traversal detected: {info.filename}")
                if len(extracted) >= MAX_FILES:
                    raise UnsafeArchiveError("Too many files in archive")
                if info.file_size > MAX_FILE_SIZE:
                    raise UnsafeArchiveError(f"File too large: {info.filename}")
                total_size += info.file_size
                if total_size > MAX_TOTAL_SIZE:
                    raise UnsafeArchiveError("Archive total size too large")
                data = zf.read(info.filename)
                extracted[Path(info.filename).name] = data

    elif suffix in (".tar", ".gz", ".bz2", ".xz"):
        mode = "r"
        if suffix == ".gz":
            mode = "r:gz"
        elif suffix == ".bz2":
            mode = "r:bz2"
        elif suffix == ".xz":
            mode = "r:xz"
        with tarfile.open(archive_path, mode) as tf:
            for member in tf.getmembers():
                if not member.isfile():
                    continue
                if not _check_path(member.name):
                    raise UnsafeArchiveError(f"Path traversal detected: {member.name}")
                if len(extracted) >= MAX_FILES:
                    raise UnsafeArchiveError("Too many files in archive")
                if member.size > MAX_FILE_SIZE:
                    raise UnsafeArchiveError(f"File too large: {member.name}")
                total_size += member.size
                if total_size > MAX_TOTAL_SIZE:
                    raise UnsafeArchiveError("Archive total size too large")
                f = tf.extractfile(member)
                if f:
                    data = f.read()
                    extracted[Path(member.name).name] = data
    else:
        raise UnsafeArchiveError(f"Unsupported archive format: {suffix}")

    return extracted


DMESG_PATTERNS = {
    "fdt": re.compile(r"OF:.*error|of_platform_populate.*fail|Failed to create device tree node", re.I),
    "panel": re.compile(r"panel|dsi|lcd.*fail|failed to get.*panel", re.I),
    "usb": re.compile(r"usb.*error|dwc3.*fail|usb_phy.*fail|vbus", re.I),
    "audio": re.compile(r"sound|codec|i2s.*error|asoc.*fail|es8156.*fail", re.I),
    "mmc": re.compile(r"sdhci|mmc.*error|card-detect|sdio.*fail", re.I),
    "regulator": re.compile(r"regulator.*error|vcc.*fail|supply.*not found", re.I),
    "thermal": re.compile(r"thermal.*crit|cpu.*overheat|throttle", re.I),
}


def analyse_dmesg(text: str) -> list[dict[str, Any]]:
    findings = []
    for category, pattern in DMESG_PATTERNS.items():
        matches = pattern.findall(text)
        if matches:
            # Collect unique lines
            lines = [line for line in text.splitlines() if pattern.search(line)]
            for line in lines[:5]:
                findings.append({
                    "source": "dmesg",
                    "category": category,
                    "line": line.strip(),
                    "severity": "warning",
                })
    return findings


def analyse_logcat(text: str) -> list[dict[str, Any]]:
    findings = []
    patterns = {
        "audio": re.compile(r"AudioFlinger|audio_hw|soundtrigger", re.I),
        "display": re.compile(r"SurfaceFlinger|display|hwcomposer", re.I),
        "usb": re.compile(r"usb|adb|rndis", re.I),
    }
    for category, pattern in patterns.items():
        lines = [line for line in text.splitlines() if pattern.search(line)]
        for line in lines[:5]:
            findings.append({
                "source": "logcat",
                "category": category,
                "line": line.strip(),
                "severity": "info",
            })
    return findings


def analyse_boot_report(archive_path: Path) -> dict[str, Any]:
    try:
        files = extract_archive_safe(archive_path)
    except UnsafeArchiveError as e:
        return {"status": "error", "error": str(e)}

    all_findings: list[dict[str, Any]] = []
    for name, data in files.items():
        text = data.decode("utf-8", errors="replace")
        lower = name.lower()
        if "dmesg" in lower:
            all_findings.extend(analyse_dmesg(text))
        elif "logcat" in lower:
            all_findings.extend(analyse_logcat(text))

    return {
        "status": "ok",
        "files_found": list(files.keys()),
        "findings": all_findings,
        "diagnostic_commands": [
            "dmesg | grep -iE 'error|fail|warn'",
            "cat /sys/kernel/debug/gpio",
            "ls /proc/device-tree/",
            "cat /proc/device-tree/model",
            "find /proc/device-tree -type f | xargs grep -l compatible",
        ],
    }
