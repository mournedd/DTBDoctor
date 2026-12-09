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
            assert response.status_code == 200
            assert isinstance(response.json()["results"], list)
    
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
    
    async def test_sync_disabled_by_default(self, monkeypatch):
        monkeypatch.delenv("DTB_DOCTOR_ADMIN_KEY", raising=False)
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            response = await client.post("/api/sync")
            assert response.status_code == 503

    async def test_sync_rejects_wrong_key(self, monkeypatch):
        monkeypatch.setenv("DTB_DOCTOR_ADMIN_KEY", "test-key")
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            response = await client.post("/api/sync", data={"admin_key": "wrong"})
            assert response.status_code == 403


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


@pytest.mark.asyncio
@pytest.mark.parametrize("endpoint", ["identify", "diagnose", "compare"])
async def test_malformed_dtb_returns_400(endpoint):
    bad = ("bad.dtb", b"not a DTB", "application/octet-stream")
    files = {"file_a": bad, "file_b": bad} if endpoint == "compare" else {"file": bad}
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.post("/api/" + endpoint, files=files)
        assert response.status_code == 400
        assert "detail" in response.json()


@pytest.mark.asyncio
async def test_request_limit_without_content_length(monkeypatch):
    import dtb_doctor.api as api
    monkeypatch.setattr(api, "MAX_FILE_SIZE", 1024)

    async def chunks():
        yield b"--test\r\nContent-Disposition: form-data; name=\"file\"; filename=\"test.dtb\"\r\n\r\n"
        for _ in range(70):
            yield b"x" * 1024
        yield b"\r\n--test--\r\n"

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.post("/api/diagnose", content=chunks(),
                                     headers={"content-type": "multipart/form-data; boundary=test"})
        assert response.status_code == 413


@pytest.mark.asyncio
async def test_api_compare_identical_dtb():
    blob = make_test_dtb()
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.post("/api/compare", files={"file_a": ("a.dtb", blob), "file_b": ("b.dtb", blob)})
        assert response.status_code == 200
        assert response.json()["changed_properties"] == []
        assert response.json()["added_nodes"] == []
        assert response.json()["removed_nodes"] == []


@pytest.mark.asyncio
async def test_browser_has_structured_results_and_safe_rendering():
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.get("/")
        assert response.status_code == 200
        page = response.text
        assert "function identifyView" in page
        assert "function comparisonView" in page
        assert "function diagnoseView" in page
        assert "Download JSON" in page
        assert "Overlay/symbol metadata" in page
        assert "if(!response.ok)" in page
        assert "innerHTML" not in page
