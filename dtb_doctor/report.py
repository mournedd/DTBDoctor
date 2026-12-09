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


# Classify subsystem from component names or whole words, never substrings
# such as "statusbar" matching adb. Wi-Fi adapters are not RNDIS gadgets.
CATEGORY_PATTERNS = [
    ("wireless", re.compile(r"\b(?:wi-?fi|wlan\d*|brcmfmac|cfg80211|rtl8\w*|bluetooth)\b|hardware\.wifi", re.I)),
    ("fdt", re.compile(r"\b(?:OF:|device tree|devicetree|phandle|of_platform)", re.I)),
    ("usb", re.compile(r"\b(?:usb(?:\d+|mode)?|dwc[23]|rndis|gadget|udc|vbus|configfs|adb|libcomposite)\b|usb[_-](?:phy|gadget)|android\.hardware\.usb", re.I)),
    ("audio", re.compile(r"\b(?:sound|codec|i2s|asoc|alsa|rk817-sound|es8156|audioflinger|audiopolicy|soundtrigger|audio)\b|audio_hw", re.I)),
    ("display", re.compile(r"\b(?:panel|dsi|lcd|drm|surfaceflinger|display|hwcomposer|vop|backlight)\b", re.I)),
    ("storage", re.compile(r"\b(?:mmc\d*|sdhci|sdio|ext4|f2fs|mmcblk\d+|dwmmc)\b", re.I)),
    ("power", re.compile(r"\b(?:regulator|supply|pmic|charger|battery|vcc)\b", re.I)),
    ("thermal", re.compile(r"\b(?:thermal|overheat|throttl\w*)\b", re.I)),
]
FAILURE = re.compile(r"\b(?:fail(?:ed|ure|ing|s)?|errors?|timed?[\s-]*out|timeout|unable|cannot|can't|invalid|denied|not found|not responding|not supported|missing|mismatch|disconnect(?:ed|ion)|overcurrent|over-current|undervoltage|overheat\w*)\b", re.I)
CRITICAL = re.compile(r"\b(?:Oops:|BUG:|(?:kernel panic|fatal exception|watchdog bite|thermal shutdown)\b)", re.I)
CLEAN_RESULT = re.compile(r"\b(?:no errors? (?:was |were )?(?:reported|found|detected)|(?:0|zero) errors?)\b", re.I)
AVC = re.compile(r"\bavc:\s+denied\b", re.I)
INIT_SERVICE = re.compile(r"^init: Command '(?:start|stop|restart) [^']+'.*failed: service ([\w.-]+) not found", re.I)
INIT_PROPERTY = re.compile(r"^init: Command .*failed: property '([^']+)' doesn't exist", re.I)
DEFERRED = re.compile(r"probe deferr|deferred probe|(?:error|err|failed|ret|returned|code|probe)[^;\n]{0,35}(?<!\d)-517\b|EPROBE_DEFER", re.I)
LOGCAT_LINE = re.compile(r"^(?:(?:\d{4}-)?\d{2}-\d{2}\s+\d{2}:\d{2}:\d{2}(?:\.\d+)?\s+\d+\s+\d+\s+|(?:\d+\s+\d+\s+)?)([VDIWEFAS])\s+([^:]+):\s*(.*)$")
LOGCAT_BRIEF = re.compile(r"^([VDIWEFAS])/([^(:]+)(?:\(\s*\d+\))?\s*:\s*(.*)$")
KERNEL_LEVEL = re.compile(r"^<([0-7])>")
MAX_FINDINGS_PER_CATEGORY = 15


def _category(message: str) -> str | None:
    for name, pattern in CATEGORY_PATTERNS:
        if pattern.search(message):
            return name
    return None


def _finding(source: str, category: str, line: str, severity: str,
             number: int, message: str, kind: str) -> dict[str, Any]:
    return {
        "source": source, "category": category, "line": line.strip(),
        "severity": severity, "line_number": number, "message": message,
        "finding_type": kind,
        "confidence": "high" if kind == "logged_error" else "medium",
    }


def analyse_dmesg(text: str) -> list[dict[str, Any]]:
    findings = []
    for number, line in enumerate(text.splitlines(), 1):
        message = re.sub(r"^(?:<[0-7]>)?\s*(?:\[\s*\d+(?:\.\d+)?\]\s*)?", "", line).strip()
        category = _category(message)
        level = KERNEL_LEVEL.match(line)
        if AVC.search(message):
            # Permissive audit records describe what policy would deny under
            # enforcement; they do not establish a blocked hardware operation.
            permissive = bool(re.search(r"\bpermissive=1\b", message))
            finding = _finding("dmesg", "selinux", line, "info" if permissive else "warning",
                               number, message, "policy_audit" if permissive else "policy_denial")
            finding["subsystem"] = category
            finding["explanation"] = ("Permissive SELinux policy audit; access was not blocked by this denial."
                                      if permissive else "SELinux policy denial; review the policy and affected process, not the DTB.")
            fields = tuple(re.search(r"\b" + key + r"=(\"[^\"]*\"|\S+)", message).group(1)
                           if re.search(r"\b" + key + r"=(\"[^\"]*\"|\S+)", message) else ""
                           for key in ("scontext", "tcontext", "tclass", "path", "name", "ioctlcmd", "permissive"))
            operation = re.search(r"\{([^}]+)\}", message)
            finding["_group"] = repr((fields, operation.group(1).strip() if operation else ""))
            findings.append(finding)
        elif CRITICAL.search(message):
            findings.append(_finding("dmesg", category or "kernel", line, "critical", number, message, "logged_error"))
        elif CLEAN_RESULT.search(message) and not (level and int(level.group(1)) <= 3):
            continue
        elif INIT_SERVICE.search(message) or INIT_PROPERTY.search(message):
            service = INIT_SERVICE.search(message)
            prop = INIT_PROPERTY.search(message)
            finding = _finding("dmesg", "android_init", line, "warning", number, message, "userspace_configuration")
            finding["subsystem"] = category
            finding["explanation"] = ("An init service is not declared; check whether this is an unused fallback or an active service."
                                      if service else "An init command depends on an unset Android property; check init ordering and configuration.")
            finding["_group"] = ("service:" + service.group(1)) if service else ("property:" + prop.group(1))
            findings.append(finding)
        elif DEFERRED.search(message):
            findings.append(_finding("dmesg", category or "kernel", line, "info", number, message, "configuration_observation"))
        elif (level and int(level.group(1)) <= 3) or (category and FAILURE.search(message)):
            findings.append(_finding("dmesg", category or "kernel", line,
                                     "error" if level and int(level.group(1)) <= 3 else "warning",
                                     number, message, "logged_error" if level and int(level.group(1)) <= 3 else "suspected_runtime"))
        elif level and int(level.group(1)) == 4 and category:
            findings.append(_finding("dmesg", category, line, "warning", number, message, "suspected_runtime"))
    return findings


def analyse_logcat(text: str) -> list[dict[str, Any]]:
    findings = []
    for number, line in enumerate(text.splitlines(), 1):
        parsed = LOGCAT_LINE.match(line.strip()) or LOGCAT_BRIEF.match(line.strip())
        if not parsed:
            continue
        level, tag, message = parsed.groups()
        # Routine lifecycle, permission/analytics events and debug output
        # are not hardware failures.
        if level not in ("W", "E", "F", "A"):
            continue
        category = _category(tag + " " + message)
        if not category and not CRITICAL.search(message):
            continue
        category = category or "android"
        # A missing external Wi-Fi dongle is a configuration observation,
        # not a USB gadget fault.
        if category == "wireless" and re.search(r"\bno USB Wi-Fi adapter found\b", message, re.I):
            findings.append(_finding("logcat", category, line, "info", number, message, "configuration_observation"))
            continue
        if level == "W" and not FAILURE.search(message):
            continue
        severity = "critical" if level in ("F", "A") or CRITICAL.search(message) else "error" if level == "E" else "warning"
        findings.append(_finding("logcat", category, line, severity, number, message,
                                 "logged_error" if severity in ("critical", "error") else "suspected_runtime"))
    return findings


def analyse_boot_report(archive_path: Path, symptom: str | None = None, all_findings: bool = False) -> dict[str, Any]:
    try:
        files = extract_archive_safe(archive_path)
    except (UnsafeArchiveError, OSError, zipfile.BadZipFile, tarfile.TarError, RuntimeError) as exc:
        return {"status": "error", "error": str(exc)}

    candidates: list[dict[str, Any]] = []
    analysed = []
    for name, data in files.items():
        lower = name.lower()
        if "dmesg" in lower or lower in ("kernel.txt", "kernel.log", "kmsg", "kmsg.txt", "last_kmsg"):
            parser = analyse_dmesg
        elif "logcat" in lower:
            parser = analyse_logcat
        else:
            continue
        analysed.append(name)
        for finding in parser(data.decode("utf-8", errors="replace")):
            finding["file"] = name
            finding["previous_boot"] = any(word in lower for word in ("previous", "last_kmsg", "old"))
            candidates.append(finding)

    # Deduplicate repeated messages while keeping different boot contexts
    # separate. Sort errors first, then cap noisy categories.
    unique: dict[tuple, dict[str, Any]] = {}
    for f in candidates:
        key = (f["category"], f["severity"], f.pop("_group", f["message"]), f["previous_boot"])
        if key in unique:
            unique[key]["occurrences"] += 1
        else:
            f["occurrences"] = 1
            unique[key] = f
    order = {"critical": 0, "error": 1, "warning": 2, "info": 3}
    counts: dict[str, int] = {}
    summary: dict[str, dict[str, int]] = {}
    for finding in unique.values():
        group = summary.setdefault(finding["category"], {"unique": 0, "occurrences": 0, "warnings": 0, "errors": 0, "policy_audits": 0})
        group["unique"] += 1
        group["occurrences"] += finding["occurrences"]
        group["warnings"] += int(finding["severity"] == "warning")
        group["errors"] += int(finding["severity"] in ("error", "critical"))
        group["policy_audits"] += finding["occurrences"] if finding["finding_type"] == "policy_audit" else 0
    symptom_findings = [f for f in unique.values()
                        if symptom and (f["category"] == symptom or f.get("subsystem") == symptom)]
    symptom_faults = sum(f["category"] == symptom and f["severity"] in ("critical", "error", "warning")
                         for f in symptom_findings)
    findings = []
    for f in sorted(unique.values(), key=lambda x: (order[x["severity"]], x["previous_boot"])):
        category = f["category"]
        if not all_findings and counts.get(category, 0) >= MAX_FINDINGS_PER_CATEGORY:
            continue
        counts[category] = counts.get(category, 0) + 1
        findings.append(f)

    commands = ["cat /proc/device-tree/model", "dmesg | grep -iE 'error|fail|warn|defer'"]
    categories = {f["category"] for f in findings}
    if symptom:
        categories.add(symptom)
    if "selinux" in categories:
        commands.append("getenforce")
    if "android_init" in categories:
        commands.append("getprop | grep -E 'init.svc|dev.mnt.blk'")
    if "usb" in categories:
        commands.extend([
            "ls -l /sys/class/udc",
            "getprop sys.usb.config",
            "getprop sys.usb.state",
            "ls -l /config/usb_gadget /sys/kernel/config/usb_gadget 2>/dev/null",
            "ip link show",
            "dmesg | grep -iE 'dwc[23]|udc|gadget|rndis|usb|vbus'",
        ])
    if "audio" in categories:
        commands.extend(["cat /proc/asound/cards", "dumpsys audio", "dmesg | grep -iE 'asoc|codec|i2s|audio'"])
    if "display" in categories:
        commands.append("dmesg | grep -iE 'drm|dsi|panel|vop|backlight'")
    if "storage" in categories:
        commands.append("dmesg | grep -iE 'mmc|sdhci|ext4|f2fs'")
    if "wireless" in categories:
        commands.extend(["ip link show", "dumpsys wifi"])
    if "power" in categories:
        commands.append("ls -l /sys/class/power_supply")
    if "controls" in categories:
        commands.append("cat /proc/bus/input/devices")
    commands = list(dict.fromkeys(commands))
    return {
        "status": "ok",
        "files_found": list(files.keys()),
        "files_analysed": analysed,
        "findings": findings,
        "symptom": symptom,
        "symptom_faults": symptom_faults if symptom else None,
        "summary": summary,
        "omitted_findings": len(unique) - len(findings),
        "diagnostic_commands": commands,
        "limitations": ["Log findings are observations, not proof of a DTB root cause.",
                        "Only recognised kernel and Android log formats are analysed.",
                        "No findings does not establish that hardware is working."],
    }
