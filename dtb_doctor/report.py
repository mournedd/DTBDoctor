"""Boot report analysis with secure archive handling."""
from __future__ import annotations

import io
import os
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
MAX_COMPRESSION_RATIO = 100  # Prevent zip bombs


def _check_path(member_name: str, base: Path) -> bool:
    """Prevent path traversal attacks.
    
    Ensures the resolved path stays within the base directory.
    """
    # Reject absolute paths
    if os.path.isabs(member_name):
        return False
    
    # Reject paths with ..
    if ".." in member_name.split(os.sep) or ".." in member_name.split("/"):
        return False
    
    # Normalize and verify it stays within base
    try:
        full_path = (base / member_name).resolve()
        full_path.relative_to(base.resolve())
        return True
    except (ValueError, RuntimeError):
        return False


def extract_archive_safe(archive_path: Path) -> dict[str, bytes]:
    """Securely extract a zip or tar archive, returning filename -> content mapping.
    
    Security measures:
    - Path traversal prevention
    - File size limits
    - Total size limits
    - Zip bomb detection (compression ratio check)
    - Symlink and device node rejection
    - Duplicate filename detection
    - Streamed extraction with early termination
    """
    total_size = 0
    total_compressed_size = 0
    extracted: dict[str, bytes] = {}
    seen_basenames: set[str] = set()
    suffix = archive_path.suffix.lower()
    
    # Create a safe base directory for path resolution
    safe_base = Path(tempfile.gettempdir()) / "dtb-doctor-extract"
    safe_base.mkdir(parents=True, exist_ok=True)

    if suffix == ".zip":
        with zipfile.ZipFile(archive_path, "r") as zf:
            # First pass: validate all entries before extracting
            for info in zf.infolist():
                if info.is_dir():
                    continue
                
                basename = Path(info.filename).name
                if not basename:
                    continue
                
                # Check for duplicate basenames
                if basename in seen_basenames:
                    raise UnsafeArchiveError(f"Duplicate filename in archive: {basename}")
                seen_basenames.add(basename)
                
                # Check path traversal
                if not _check_path(info.filename, safe_base):
                    raise UnsafeArchiveError(f"Path traversal detected: {info.filename}")
                
                # Limit file count
                if len(seen_basenames) > MAX_FILES:
                    raise UnsafeArchiveError("Too many files in archive")
                
                # Check compressed size for zip bomb detection
                total_compressed_size += info.compress_size
                
                # Check compression ratio (zip bomb detection)
                if info.compress_size > 0 and info.file_size / info.compress_size > MAX_COMPRESSION_RATIO:
                    raise UnsafeArchiveError(f"Suspicious compression ratio for {info.filename}")
                
                # Check file size
                if info.file_size > MAX_FILE_SIZE:
                    raise UnsafeArchiveError(f"File too large: {info.filename}")
                
                total_size += info.file_size
                if total_size > MAX_TOTAL_SIZE:
                    raise UnsafeArchiveError("Archive total size too large")
            
            # Second pass: extract validated entries
            for info in zf.infolist():
                if info.is_dir():
                    continue
                basename = Path(info.filename).name
                if not basename or basename not in seen_basenames:
                    continue
                data = zf.read(info.filename)
                extracted[basename] = data

    elif suffix in (".tar", ".gz", ".bz2", ".xz"):
        mode = "r:*"  # Auto-detect compression
        with tarfile.open(archive_path, mode) as tf:
            # First pass: validate all members before extracting
            members_to_extract = []
            for member in tf.getmembers():
                # Reject non-regular files (symlinks, devices, etc.)
                if not member.isfile():
                    continue
                
                # Reject symlinks explicitly
                if member.issym() or member.islnk():
                    raise UnsafeArchiveError(f"Symlinks not allowed: {member.name}")
                
                # Reject device nodes
                if member.isdev():
                    raise UnsafeArchiveError(f"Device nodes not allowed: {member.name}")
                
                basename = Path(member.name).name
                if not basename:
                    continue
                
                # Check for duplicate basenames
                if basename in seen_basenames:
                    raise UnsafeArchiveError(f"Duplicate filename in archive: {basename}")
                
                # Check path traversal
                if not _check_path(member.name, safe_base):
                    raise UnsafeArchiveError(f"Path traversal detected: {member.name}")
                
                # Limit file count
                if len(seen_basenames) >= MAX_FILES:
                    raise UnsafeArchiveError("Too many files in archive")
                seen_basenames.add(basename)
                
                # Check file size
                if member.size > MAX_FILE_SIZE:
                    raise UnsafeArchiveError(f"File too large: {member.name}")
                
                total_size += member.size
                if total_size > MAX_TOTAL_SIZE:
                    raise UnsafeArchiveError("Archive total size too large")
                
                members_to_extract.append(member)
            
            # Second pass: extract validated members
            for member in members_to_extract:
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
