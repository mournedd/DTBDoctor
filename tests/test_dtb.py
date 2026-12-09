"""Tests for DTB parser and DTC wrapper."""
import struct
import tempfile
from pathlib import Path

import pytest

from dtb_doctor.dtb import DTC, DTBFormatError, FDT, FDTNode, FDTProperty


def make_minimal_dtb() -> bytes:
    """Build a minimal valid DTB using dtc."""
    dts = """/dts-v1/;
/ {
    compatible = "test,device";
    model = "Test Device";
    child {
    };
};
"""
    import tempfile
    from dtb_doctor.dtb import DTC
    with tempfile.NamedTemporaryFile(mode="w", suffix=".dts", delete=False) as f:
        f.write(dts)
        dts_path = Path(f.name)
    try:
        return DTC.compile(dts_path)
    finally:
        dts_path.unlink(missing_ok=True)


class TestFDT:
    def test_parse_minimal(self):
        data = make_minimal_dtb()
        fdt = FDT.parse(data)
        assert fdt.root.name == ""
        assert fdt.root.get_string("compatible") == "test,device"
        assert fdt.root.get_string("model") == "Test Device"
        assert "child" in fdt.root.children

    def test_bad_magic(self):
        data = b"\x00" * 40
        with pytest.raises(DTBFormatError):
            FDT.parse(data)

    def test_phandle_resolution(self):
        # Parse a real DTB that has phandles
        vault = Path.home() / ".cache" / "dtb-doctor" / "opendtbvault"
        candidates = list(vault.rglob("*.dtb"))
        assert candidates
        fdt = FDT.from_file(candidates[0])
        phandles = fdt.resolve_phandles()
        assert len(phandles) > 0

    def test_find_by_compatible(self):
        data = make_minimal_dtb()
        fdt = FDT.parse(data)
        nodes = fdt.root.find_by_compatible("test,device")
        assert len(nodes) == 1


class TestDTC:
    def test_available(self):
        assert DTC.available()

    def test_decompile_compile_roundtrip(self):
        vault = Path.home() / ".cache" / "dtb-doctor" / "opendtbvault"
        candidates = list(vault.rglob("*.dtb"))
        assert candidates
        dtb = candidates[0]
        dts = DTC.decompile(dtb)
        assert "/dts-v1/" in dts
        with tempfile.NamedTemporaryFile(mode="w", suffix=".dts", delete=False) as f:
            f.write(dts)
            dts_path = Path(f.name)
        try:
            dtb_bytes = DTC.compile(dts_path)
            assert len(dtb_bytes) > 40
            fdt = FDT.parse(dtb_bytes)
            assert fdt.root is not None
        finally:
            dts_path.unlink(missing_ok=True)

    def test_validate(self):
        vault = Path.home() / ".cache" / "dtb-doctor" / "opendtbvault"
        candidates = list(vault.rglob("*.dtb"))
        assert candidates
        assert DTC.validate(candidates[0])
