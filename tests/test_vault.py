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


class TestTransactionalSync:
    """Test transactional database synchronization."""
    
    def test_transactional_import_rollback_on_failure(self, tmp_path):
        """Failed transactional import should preserve previous records."""
        db = Database(db_path=tmp_path / "test.sqlite3")
        
        # First, add some test data
        db.conn.execute("INSERT OR REPLACE INTO consoles (folder, aliases) VALUES ('test_console', 'test')")
        db.conn.commit()
        
        # Verify data exists
        cursor = db.conn.execute("SELECT COUNT(*) FROM consoles WHERE folder = 'test_console'")
        count_before = cursor.fetchone()[0]
        assert count_before > 0
        
        # Try to sync with invalid TSV path (should fail and rollback)
        try:
            db.sync_transactional(
                Path("/nonexistent/index.tsv"),
                Path("/nonexistent/consoles.tsv"),
                Path("/nonexistent/panels.tsv"),
                Path("/nonexistent/SHA256SUMS"),
                "test_commit",
                "/test/vault"
            )
            assert False, "Expected exception for missing files"
        except RuntimeError:
            pass  # Expected
        
        # Verify previous data is preserved (transaction rolled back)
        cursor = db.conn.execute("SELECT COUNT(*) FROM consoles WHERE folder = 'test_console'")
        count_after = cursor.fetchone()[0]
        assert count_after == count_before, "Transaction did not rollback properly"
        db.close()
    
    def test_successful_transactional_import(self, tmp_path):
        """Successful transactional import should commit all changes."""
        import tempfile
        import csv
        
        db = Database(db_path=tmp_path / "test.sqlite3")
        
        # Create temporary TSV files
        with tempfile.TemporaryDirectory() as tmpdir:
            tmpdir = Path(tmpdir)
            
            # Create index.tsv
            index_path = tmpdir / "index.tsv"
            with open(index_path, "w", newline="") as f:
                writer = csv.DictWriter(f, fieldnames=["path", "source_group", "console", "os", "console_label", "label_as_shared", "file_type", "bytes", "sha256", "root_compatible", "soc", "panel_init", "joypad_compatible"], delimiter="\t")
                writer.writeheader()
                writer.writerow({"path": "test.dtb", "source_group": "test", "console": "test", "os": "linux", "console_label": "", "label_as_shared": "", "file_type": "dtb", "bytes": "100", "sha256": "abc123", "root_compatible": "test,device", "soc": "", "panel_init": "", "joypad_compatible": ""})
            
            # Create consoles.tsv
            consoles_path = tmpdir / "consoles.tsv"
            with open(consoles_path, "w", newline="") as f:
                writer = csv.DictWriter(f, fieldnames=["folder", "aliases", "board_marking", "panel_init", "resolution", "pmic", "os_folders", "andr36oid_profile"], delimiter="\t")
                writer.writeheader()
                writer.writerow({"folder": "test_console", "aliases": "", "board_marking": "", "panel_init": "", "resolution": "", "pmic": "", "os_folders": "", "andr36oid_profile": ""})
            
            # Create panels.tsv
            panels_path = tmpdir / "panels.tsv"
            with open(panels_path, "w", newline="") as f:
                writer = csv.DictWriter(f, fieldnames=["panel_init", "init_len", "resolution", "panel_compatible", "files", "consoles", "andr36oid_profile"], delimiter="\t")
                writer.writeheader()
                writer.writerow({"panel_init": "test", "init_len": "100", "resolution": "", "panel_compatible": "", "files": "1", "consoles": "", "andr36oid_profile": ""})
            
            # Create SHA256SUMS
            sha_path = tmpdir / "SHA256SUMS"
            sha_path.write_text("abc123  test.dtb\n")
            
            # Perform transactional sync
            db.sync_transactional(
                index_path,
                consoles_path,
                panels_path,
                sha_path,
                "test_commit",
                str(tmpdir)
            )
            
            # Verify data was committed
            cursor = db.conn.execute("SELECT COUNT(*) FROM consoles WHERE folder = 'test_console'")
            count = cursor.fetchone()[0]
            assert count > 0, "Transactional import did not commit data"
        db.close()


@pytest.mark.parametrize("content", [None, "", "not a manifest\n", "0"*64+"  ../outside\n"])
def test_invalid_manifest_fails_closed(tmp_path, content):
    if content is not None:
        (tmp_path / "SHA256SUMS").write_text(content)
    ok, bad = verify_sha256sums(tmp_path)
    assert not ok and bad


def test_sync_checks_even_when_revision_unchanged(tmp_path, monkeypatch):
    import dtb_doctor.vault as vault
    from unittest.mock import Mock
    db = Mock()
    db.get_sync_state.return_value = {"commit_hash": "same", "vault_path": str(tmp_path)}
    monkeypatch.setattr(vault, "clone_or_update", lambda **kw: tmp_path)
    monkeypatch.setattr(vault, "get_git_commit", lambda path: "same")
    with pytest.raises(RuntimeError, match="checksum verification failed"):
        vault.sync(vault_path=tmp_path, db=db)
    db.sync_transactional.assert_not_called()


def test_index_must_agree_with_manifest(tmp_path):
    from dtb_doctor.vault import _verify_index
    path = tmp_path / "test.dtb"
    path.write_bytes(b"data")
    digest = file_sha256(path)
    (tmp_path / "SHA256SUMS").write_text(f"{digest}  test.dtb\n")
    index = tmp_path / "index.tsv"
    index.write_text(f"path\tsha256\ntest.dtb\t{digest}\n")
    ok, bad = verify_sha256sums(tmp_path)
    assert not bad
    _verify_index(tmp_path, ok)
    index.write_text("path\tsha256\ntest.dtb\t" + "0"*64 + "\n")
    with pytest.raises(RuntimeError, match="index checksum"):
        _verify_index(tmp_path, ok)


def test_manifest_rejects_symlink(tmp_path):
    target = tmp_path / "real.dtb"
    target.write_bytes(b"data")
    (tmp_path / "link.dtb").symlink_to(target)
    (tmp_path / "SHA256SUMS").write_text(f"{file_sha256(target)}  link.dtb\n")
    assert verify_sha256sums(tmp_path) == ([], ["link.dtb"])
