"""Unit tests for FastAPI endpoints.

These tests verify API security measures including file size limits,
type validation, and error handling.
"""
import io
import tempfile
from pathlib import Path

import pytest
from httpx import AsyncClient, ASGITransport

from dtb_doctor.api import app, MAX_FILE_SIZE, ALLOWED_EXTENSIONS
from dtb_doctor.dtb import DTC


def make_test_dtb() -> bytes:
    """Create a minimal test DTB."""
    dts = '/dts-v1/;\n/ { compatible = "test,device"; model = "Test"; };\n'
    with tempfile.NamedTemporaryFile(mode="w", suffix=".dts", delete=False) as f:
        f.write(dts)
        dts_path = Path(f.name)
    try:
        return DTC.compile(dts_path)
    finally:
        dts_path.unlink(missing_ok=True)


@pytest.mark.asyncio
class TestAPIUploadLimits:
    """Test API upload validation."""
    
    async def test_rejects_invalid_file_type(self):
        """Should reject files with invalid extensions."""
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            # Try to upload a .txt file
            files = {"file": ("test.txt", b"not a dtb", "text/plain")}
            response = await client.post("/api/identify", files=files)
            assert response.status_code == 400
            assert "Invalid file type" in response.json()["detail"]
    
    async def test_identify_valid_dtb(self):
        """Should accept valid DTB files."""
        dtb_data = make_test_dtb()
        
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            files = {"file": ("test.dtb", dtb_data, "application/octet-stream")}
            response = await client.post("/api/identify", files=files)
            # Should not return 400 or 413
            assert response.status_code != 400
            assert response.status_code != 413
    
    async def test_rejects_oversized_file(self):
        """Should reject files exceeding size limit."""
        # Create a file larger than MAX_FILE_SIZE
        oversized_data = b"\x00" * (MAX_FILE_SIZE + 1)
        
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            files = {"file": ("large.dtb", oversized_data, "application/octet-stream")}
            response = await client.post("/api/identify", files=files)
            assert response.status_code == 413
            assert "too large" in response.json()["detail"].lower()
    
    async def test_compare_validates_both_files(self):
        """Should validate both files in compare endpoint."""
        dtb_data = make_test_dtb()
        
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            # First file invalid
            files = {
                "file_a": ("test.txt", b"not a dtb", "text/plain"),
                "file_b": ("test.dtb", dtb_data, "application/octet-stream")
            }
            response = await client.post("/api/compare", files=files)
            assert response.status_code == 400
            assert "Invalid file type" in response.json()["detail"]
    
    async def test_diagnose_validates_file(self):
        """Should validate file in diagnose endpoint."""
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            files = {"file": ("test.txt", b"not a dtb", "text/plain")}
            response = await client.post("/api/diagnose", files=files)
            assert response.status_code == 400
            assert "Invalid file type" in response.json()["detail"]


@pytest.mark.asyncio
class TestAPISyncEndpoint:
    """Test sync endpoint warnings."""
    
    async def test_sync_returns_warning(self):
        """Sync endpoint should return warning about resource usage."""
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            response = await client.post("/api/sync")
            # May succeed or fail depending on vault state, but should include warning
            if response.status_code == 200:
                data = response.json()
                assert "warning" in data


class TestSecurityConstants:
    """Test that security constants are properly defined."""
    
    def test_max_file_size_defined(self):
        """MAX_FILE_SIZE should be defined and reasonable."""
        assert MAX_FILE_SIZE > 0
        assert MAX_FILE_SIZE <= 100 * 1024 * 1024  # <= 100 MB
    
    def test_allowed_extensions_defined(self):
        """ALLOWED_EXTENSIONS should include expected types (DTS disabled on public API)."""
        assert ".dtb" in ALLOWED_EXTENSIONS
        assert ".dtbo" in ALLOWED_EXTENSIONS
        # DTS disabled on public API for security (requires filesystem isolation)
        assert ".dts" not in ALLOWED_EXTENSIONS
