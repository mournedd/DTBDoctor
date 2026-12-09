"""OpenDTBVault synchronisation and indexing."""
from __future__ import annotations

import hashlib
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
        _git("fetch", "origin", cwd=local, timeout=timeout)
        _git("reset", "--hard", "origin/main", cwd=local, timeout=timeout)
    else:
        local.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run(["git", "clone", "--depth", "1", remote, str(local)], check=True, timeout=timeout)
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


def verify_sha256sums(vault_path: Path) -> tuple[list[str], list[str]]:
    sums_path = vault_path / "SHA256SUMS"
    ok: list[str] = []
    bad: list[str] = []
    if not sums_path.exists():
        return ok, bad
    with open(sums_path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            parts = line.split(None, 1)
            if len(parts) != 2:
                continue
            expected, relpath = parts
            fpath = vault_path / relpath
            if not fpath.exists():
                bad.append(relpath)
                continue
            actual = file_sha256(fpath)
            if actual == expected:
                ok.append(relpath)
            else:
                bad.append(relpath)
    return ok, bad


def sync(vault_path: Optional[Path] = None, db: Optional[Database] = None, force: bool = False, verify_checksums: bool = True) -> Path:
    vault_path = vault_path or DEFAULT_VAULT_PATH
    db = db or Database()
    vault_path = clone_or_update(local=vault_path)
    commit = get_git_commit(vault_path)
    state = db.get_sync_state()
    if not force and state.get("commit_hash") == commit:
        return vault_path

    # Enforce checksum verification to detect corruption or tampering
    if verify_checksums:
        ok, bad = verify_sha256sums(vault_path)
        if bad:
            raise RuntimeError(f"Vault checksum verification failed for {len(bad)} file(s): {', '.join(bad[:5])}")

    db.clear_all()
    db.import_index_tsv(vault_path / "index.tsv")
    db.import_consoles_tsv(vault_path / "consoles.tsv")
    db.import_panels_tsv(vault_path / "panels.tsv")
    db.import_sha256sums(vault_path / "SHA256SUMS")
    db.set_sync_state(commit, str(vault_path))
    return vault_path


def find_file_in_vault(relpath: str, vault_path: Optional[Path] = None) -> Optional[Path]:
    vault_path = vault_path or DEFAULT_VAULT_PATH
    p = vault_path / relpath
    if p.exists():
        return p
    return None
