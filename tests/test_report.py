"""Unit tests for boot report analysis and archive security."""
import tempfile
import zipfile
from pathlib import Path

import pytest

from dtb_doctor.report import (
    UnsafeArchiveError,
    extract_archive_safe,
    MAX_FILE_SIZE,
    MAX_TOTAL_SIZE,
    MAX_FILES,
)


class TestArchiveSecurity:
    """Test archive extraction security measures."""
    
    def test_rejects_path_traversal(self):
        """Should reject archives with path traversal attempts."""
        with tempfile.NamedTemporaryFile(suffix=".zip", delete=False) as f:
            zip_path = Path(f.name)
        
        try:
            # Create a zip with path traversal
            with zipfile.ZipFile(zip_path, "w") as zf:
                zf.writestr("../../../etc/passwd", "malicious content")
            
            with pytest.raises(UnsafeArchiveError) as exc_info:
                extract_archive_safe(zip_path)
            
            assert "Path traversal" in str(exc_info.value)
        finally:
            zip_path.unlink(missing_ok=True)
    
    def test_rejects_absolute_paths(self):
        """Should reject archives with absolute paths."""
        with tempfile.NamedTemporaryFile(suffix=".zip", delete=False) as f:
            zip_path = Path(f.name)
        
        try:
            with zipfile.ZipFile(zip_path, "w") as zf:
                zf.writestr("/etc/passwd", "malicious content")
            
            with pytest.raises(UnsafeArchiveError) as exc_info:
                extract_archive_safe(zip_path)
            
            assert "Path traversal" in str(exc_info.value)
        finally:
            zip_path.unlink(missing_ok=True)
    
    def test_extracts_valid_archive(self):
        """Should successfully extract valid archives."""
        with tempfile.NamedTemporaryFile(suffix=".zip", delete=False) as f:
            zip_path = Path(f.name)
        
        try:
            with zipfile.ZipFile(zip_path, "w") as zf:
                zf.writestr("dmesg.txt", "test log content")
                zf.writestr("logcat.txt", "test logcat content")
            
            extracted = extract_archive_safe(zip_path)
            
            assert "dmesg.txt" in extracted
            assert "logcat.txt" in extracted
            assert extracted["dmesg.txt"] == b"test log content"
        finally:
            zip_path.unlink(missing_ok=True)
    
    def test_limits_file_count(self):
        """Should enforce file count limit."""
        with tempfile.NamedTemporaryFile(suffix=".zip", delete=False) as f:
            zip_path = Path(f.name)
        
        try:
            with zipfile.ZipFile(zip_path, "w") as zf:
                # Create MAX_FILES + 1 files
                for i in range(MAX_FILES + 1):
                    zf.writestr(f"file{i}.txt", f"content {i}")
            
            with pytest.raises(UnsafeArchiveError) as exc_info:
                extract_archive_safe(zip_path)
            
            assert "Too many files" in str(exc_info.value)
        finally:
            zip_path.unlink(missing_ok=True)
    
    def test_limits_file_size(self):
        """Should enforce per-file size limit."""
        with tempfile.NamedTemporaryFile(suffix=".zip", delete=False) as f:
            zip_path = Path(f.name)
        
        try:
            with zipfile.ZipFile(zip_path, "w") as zf:
                # Create a file larger than MAX_FILE_SIZE
                large_content = b"x" * (MAX_FILE_SIZE + 1)
                zf.writestr("large.txt", large_content)
            
            with pytest.raises(UnsafeArchiveError) as exc_info:
                extract_archive_safe(zip_path)
            
            assert "too large" in str(exc_info.value).lower()
        finally:
            zip_path.unlink(missing_ok=True)
    
    def test_limits_total_size(self):
        """Should enforce total archive size limit."""
        with tempfile.NamedTemporaryFile(suffix=".zip", delete=False) as f:
            zip_path = Path(f.name)
        
        try:
            with zipfile.ZipFile(zip_path, "w") as zf:
                # Create multiple files that exceed total size when combined
                # but are each under the per-file limit
                # MAX_FILE_SIZE=5MB, MAX_TOTAL_SIZE=50MB
                # Create 11 files of 5MB each = 55MB total (exceeds 50MB limit)
                file_size = MAX_FILE_SIZE - 1024  # Just under per-file limit
                for i in range(11):
                    zf.writestr(f"file{i}.txt", b"x" * file_size)
            
            with pytest.raises(UnsafeArchiveError) as exc_info:
                extract_archive_safe(zip_path)
            
            assert "total size" in str(exc_info.value).lower()
        finally:
            zip_path.unlink(missing_ok=True)


class TestTarArchiveSecurity:
    """Test tar archive extraction security."""
    
    def test_rejects_symlinks(self):
        """Should reject tar archives containing symlinks."""
        import tarfile
        
        with tempfile.NamedTemporaryFile(suffix=".tar", delete=False) as f:
            tar_path = Path(f.name)
        
        try:
            with tarfile.open(tar_path, "w") as tf:
                # Create a symlink
                info = tarfile.TarInfo(name="symlink")
                info.type = tarfile.SYMTYPE
                info.linkname = "/etc/passwd"
                tf.addfile(info)
            
            # Symlinks should be skipped or rejected
            extracted = extract_archive_safe(tar_path)
            # Should not contain the symlink
            assert "symlink" not in extracted
        finally:
            tar_path.unlink(missing_ok=True)
    
    def test_extracts_valid_tar(self):
        """Should successfully extract valid tar archives."""
        import tarfile
        import io
        
        with tempfile.NamedTemporaryFile(suffix=".tar", delete=False) as f:
            tar_path = Path(f.name)
        
        try:
            with tarfile.open(tar_path, "w") as tf:
                # Add a regular file
                data = b"test content"
                info = tarfile.TarInfo(name="test.txt")
                info.size = len(data)
                tf.addfile(info, io.BytesIO(data))
            
            extracted = extract_archive_safe(tar_path)
            assert "test.txt" in extracted
            assert extracted["test.txt"] == data
        finally:
            tar_path.unlink(missing_ok=True)
