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
    """Synchronize vault with atomic database updates.
    
    On failure, preserves the previous valid database state.
    """
    import shutil
    import tempfile
    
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

    # Atomic database update: backup old state, restore on failure
    db_path = db.db_path if hasattr(db, 'db_path') else None
    backup_path = None
    
    try:
        # Create backup if database exists
        if db_path and db_path.exists():
            backup_fd, backup_path = tempfile.mkstemp(suffix='.db.backup')
            os.close(backup_fd)
            shutil.copy2(db_path, backup_path)
        
        # Perform database update
        db.clear_all()
        db.import_index_tsv(vault_path / "index.tsv")
        db.import_consoles_tsv(vault_path / "consoles.tsv")
        db.import_panels_tsv(vault_path / "panels.tsv")
        db.import_sha256sums(vault_path / "SHA256SUMS")
        db.set_sync_state(commit, str(vault_path))
        
    except Exception as e:
        # Restore backup on failure
        if backup_path and db_path:
            try:
                shutil.copy2(backup_path, db_path)
            except Exception:
                pass  # Best effort restore
        raise RuntimeError(f"Database sync failed: {e}")
    finally:
        # Clean up backup
        if backup_path and os.path.exists(backup_path):
            try:
                os.unlink(backup_path)
            except Exception:
                pass
    
    return vault_path


def find_file_in_vault(relpath: str, vault_path: Optional[Path] = None) -> Optional[Path]:
    vault_path = vault_path or DEFAULT_VAULT_PATH
    p = vault_path / relpath
    if p.exists():
        return p
    return None
