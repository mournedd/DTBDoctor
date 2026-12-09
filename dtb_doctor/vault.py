"""OpenDTBVault synchronisation and indexing."""
from __future__ import annotations

import csv
import hashlib
import re
import os
import subprocess
from pathlib import Path
from typing import Optional

from .db import Database

DEFAULT_VAULT_PATH = Path.home() / ".cache" / "dtb-doctor" / "opendtbvault"


def _git(*args: str, cwd: Path, timeout: int = 60) -> subprocess.CompletedProcess:
    return subprocess.run(["git", *args], cwd=str(cwd), capture_output=True, text=True, timeout=timeout)


def clone_or_update(remote: str = "https://github.com/andr36oid/opendtbvault.git", local: Optional[Path] = None, timeout: int = 120) -> Path:
    local = local or DEFAULT_VAULT_PATH
    if local.exists() and (local / ".git").exists():
        fetch_result = _git("fetch", "origin", cwd=local, timeout=timeout)
        if fetch_result.returncode != 0:
            raise RuntimeError(f"Git fetch failed: {fetch_result.stderr}")
        reset_result = _git("reset", "--hard", "origin/main", cwd=local, timeout=timeout)
        if reset_result.returncode != 0:
            raise RuntimeError(f"Git reset failed: {reset_result.stderr}")
    else:
        local.parent.mkdir(parents=True, exist_ok=True)
        result = subprocess.run(["git", "clone", "--depth", "1", remote, str(local)], 
                               check=True, capture_output=True, text=True, timeout=timeout)
        if result.returncode != 0:
            raise RuntimeError(f"Git clone failed: {result.stderr}")
    return local


def get_git_commit(vault_path: Path) -> str:
    result = _git("rev-parse", "HEAD", cwd=vault_path)
    if result.returncode != 0:
        return "unknown"
    return result.stdout.strip()


def file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _safe_file(root: Path, relpath: str) -> Optional[Path]:
    relative = Path(relpath)
    if relative.is_absolute() or ".." in relative.parts or not relative.parts:
        return None
    candidate = root / relative
    try:
        if not candidate.resolve().is_relative_to(root.resolve()):
            return None
        if any((root.joinpath(*relative.parts[:i])).is_symlink()
               for i in range(1, len(relative.parts) + 1)):
            return None
        return candidate if candidate.is_file() else None
    except (OSError, RuntimeError, ValueError):
        return None


def verify_sha256sums(vault_path: Path) -> tuple[list[str], list[str]]:
    ok, bad = [], []
    manifest = _safe_file(vault_path, "SHA256SUMS")
    if manifest is None:
        return [], ["SHA256SUMS (missing or unsafe)"]
    seen = set()
    with manifest.open(encoding="utf-8") as stream:
        for number, line in enumerate(stream, 1):
            if not line.strip():
                continue
            match = re.fullmatch(r"([0-9a-fA-F]{64})  (.+)", line.rstrip("\r\n"))
            if not match:
                bad.append(f"SHA256SUMS line {number} (malformed)")
                continue
            digest, path = match.groups()
            if path in seen:
                bad.append(f"{path} (duplicate manifest entry)")
                continue
            seen.add(path)
            file = _safe_file(vault_path, path)
            if file is None or file_sha256(file) != digest.lower():
                bad.append(path)
            else:
                ok.append(path)
    if not seen:
        bad.append("SHA256SUMS (empty)")
    return ok, bad


def _verify_index(vault_path: Path, verified: list[str]) -> None:
    index = _safe_file(vault_path, "index.tsv")
    manifest = _safe_file(vault_path, "SHA256SUMS")
    if index is None or manifest is None:
        raise RuntimeError("Missing or unsafe vault index/manifest")
    verified_set = set(verified)
    expected = {}
    for line in manifest.read_text(encoding="utf-8").splitlines():
        if line.strip():
            expected[line[66:]] = line[:64].lower()
    seen = set()
    with index.open(encoding="utf-8", newline="") as stream:
        for row in csv.DictReader(stream, delimiter="\t"):
            path = row.get("path", "")
            if path in seen or path not in verified_set or row.get("sha256", "").lower() != expected.get(path):
                raise RuntimeError(f"Vault index checksum or path mismatch: {path}")
            seen.add(path)
    if not seen or seen != verified_set:
        raise RuntimeError("Vault index and checksum manifest do not cover the same files")


def sync(vault_path: Optional[Path] = None, db: Optional[Database] = None, force: bool = False, verify_checksums: bool = True) -> Path:
    """Verify the reference data before importing it transactionally."""
    vault_path = clone_or_update(local=vault_path or DEFAULT_VAULT_PATH)
    commit = get_git_commit(vault_path)
    if commit == "unknown":
        raise RuntimeError("Cannot determine vault revision")
    if verify_checksums:
        ok, bad = verify_sha256sums(vault_path)
        if bad:
            raise RuntimeError(f"Vault checksum verification failed for {len(bad)} file(s): {', '.join(bad[:5])}")
        _verify_index(vault_path, ok)
    for name in ("index.tsv", "consoles.tsv", "panels.tsv", "SHA256SUMS"):
        if _safe_file(vault_path, name) is None:
            raise RuntimeError(f"Missing or unsafe vault metadata: {name}")
    owned_db = db is None
    db = db or Database()
    try:
        state = db.get_sync_state()
        if not force and state.get("commit_hash") == commit and state.get("vault_path") == str(vault_path):
            return vault_path
        db.sync_transactional(vault_path / "index.tsv", vault_path / "consoles.tsv",
                              vault_path / "panels.tsv", vault_path / "SHA256SUMS",
                              commit, str(vault_path))
        return vault_path
    finally:
        if owned_db:
            db.close()


def find_file_in_vault(relpath: str, vault_path: Optional[Path] = None) -> Optional[Path]:
    vault_path = vault_path or DEFAULT_VAULT_PATH
    return _safe_file(vault_path, relpath)
