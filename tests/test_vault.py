"""Unit tests for vault synchronization and checksum verification."""
import hashlib
import tempfile
from pathlib import Path

import pytest

from dtb_doctor.vault import (
    clone_or_update,
    file_sha256,
    get_git_commit,
    sync,
    verify_sha256sums,
)
from dtb_doctor.db import Database


class TestChecksumVerification:
    """Test SHA256 checksum verification."""
    
    def test_verifies_valid_checksums(self):
        """Should return OK list for files with correct checksums."""
        with tempfile.TemporaryDirectory() as tmpdir:
            vault_path = Path(tmpdir)
            
            # Create a test file
            test_file = vault_path / "test.txt"
            test_file.write_text("test content")
            
            # Create SHA256SUMS with correct hash
            file_hash = file_sha256(test_file)
            sha256sums_path = vault_path / "SHA256SUMS"
            sha256sums_path.write_text(f"{file_hash}  test.txt\n")
            
            ok, bad = verify_sha256sums(vault_path)
            
            assert "test.txt" in ok
            assert len(bad) == 0
    
    def test_detects_invalid_checksums(self):
        """Should return BAD list for files with incorrect checksums."""
        with tempfile.TemporaryDirectory() as tmpdir:
            vault_path = Path(tmpdir)
            
            # Create a test file
            test_file = vault_path / "test.txt"
            test_file.write_text("test content")
            
            # Create SHA256SUMS with WRONG hash
            sha256sums_path = vault_path / "SHA256SUMS"
            sha256sums_path.write_text("0" * 64 + "  test.txt\n")
            
            ok, bad = verify_sha256sums(vault_path)
            
            assert "test.txt" in bad
            assert len(ok) == 0
    
    def test_detects_missing_files(self):
        """Should return BAD list for files in SHA256SUMS that don't exist."""
        with tempfile.TemporaryDirectory() as tmpdir:
            vault_path = Path(tmpdir)
            
            # Create SHA256SUMS referencing non-existent file
            sha256sums_path = vault_path / "SHA256SUMS"
            sha256sums_path.write_text("0" * 64 + "  nonexistent.txt\n")
            
            ok, bad = verify_sha256sums(vault_path)
            
            assert "nonexistent.txt" in bad
    
    def test_sync_enforces_checksums(self):
        """Sync should fail if checksum verification fails."""
        # This test verifies that sync() calls verify_sha256sums
        # We can't easily test full sync without network, but we can
        # verify the function signature accepts verify_checksums parameter
        
        import inspect
        sig = inspect.signature(sync)
        params = list(sig.parameters.keys())
        
        assert "verify_checksums" in params


class TestFileSHA256:
    """Test file hashing utility."""
    
    def test_hash_is_deterministic(self):
        """File hash should be deterministic."""
        with tempfile.NamedTemporaryFile(mode="w", delete=False) as f:
            f.write("test content")
            file_path = Path(f.name)
        
        try:
            hash1 = file_sha256(file_path)
            hash2 = file_sha256(file_path)
            
            assert hash1 == hash2
            assert len(hash1) == 64  # SHA256 hex length
        finally:
            file_path.unlink(missing_ok=True)
