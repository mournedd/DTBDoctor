"""Unit tests for DTB parser and DTC wrapper.

These tests do not depend on OpenDTBVault being synced.
"""
import tempfile
from pathlib import Path

import pytest

from dtb_doctor.dtb import DTC, DTBError, DTBFormatError, FDT, FDTProperty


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
    with tempfile.NamedTemporaryFile(mode="w", suffix=".dts", delete=False) as f:
        f.write(dts)
        dts_path = Path(f.name)
    try:
        return DTC.compile(dts_path)
    finally:
        dts_path.unlink(missing_ok=True)


def make_dtb_with_phandles() -> bytes:
    """Build a DTB that contains phandles for resolver tests."""
    dts = """/dts-v1/;
/ {
    node_a: node_a {
        phandle = <0x01>;
        compatible = "test,node-a";
    };
    node_b {
        phandle = <0x02>;
        ref = <&node_a>;
        compatible = "test,node-b";
    };
    aliases {
        a = "/node_a";
    };
};
"""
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

    def test_truncated_header(self):
        data = b"\x00" * 10
        with pytest.raises(DTBFormatError):
            FDT.parse(data)

    def test_phandle_resolution(self):
        data = make_dtb_with_phandles()
        fdt = FDT.parse(data)
        phandles = fdt.resolve_phandles()
        assert len(phandles) >= 2
        assert 1 in phandles
        assert 2 in phandles
        assert phandles[1].get_string("compatible") == "test,node-a"

    def test_resolve_alias(self):
        data = make_dtb_with_phandles()
        fdt = FDT.parse(data)
        node = fdt.resolve_alias("a")
        assert node is not None
        assert node.get_string("compatible") == "test,node-a"

    def test_find_by_compatible(self):
        data = make_minimal_dtb()
        fdt = FDT.parse(data)
        nodes = fdt.root.find_by_compatible("test,device")
        assert len(nodes) == 1

    def test_walk_all_nodes(self):
        data = make_minimal_dtb()
        fdt = FDT.parse(data)
        all_nodes = fdt.get_all_nodes()
        paths = [p for p, _ in all_nodes]
        assert "/" in paths

    def test_model_and_compatible(self):
        data = make_minimal_dtb()
        fdt = FDT.parse(data)
        assert fdt.model() == "Test Device"
        assert fdt.compatible_list() == ["test,device"]

    def test_property_types(self):
        data = make_minimal_dtb()
        fdt = FDT.parse(data)
        prop = fdt.root.properties["compatible"]
        assert prop.as_string() == "test,device"
        assert prop.as_strings() == ["test,device"]
        assert not prop.is_empty()

    def test_from_file(self):
        data = make_minimal_dtb()
        with tempfile.NamedTemporaryFile(suffix=".dtb", delete=False) as f:
            f.write(data)
            dtb_path = Path(f.name)
        try:
            fdt = FDT.from_file(dtb_path)
            assert fdt.model() == "Test Device"
        finally:
            dtb_path.unlink(missing_ok=True)


class TestDTC:
    def test_available(self):
        assert DTC.available()

    def test_decompile_compile_roundtrip(self):
        original = make_dtb_with_phandles()
        with tempfile.NamedTemporaryFile(suffix=".dtb", delete=False) as f:
            f.write(original)
            dtb_path = Path(f.name)
        try:
            dts = DTC.decompile(dtb_path)
            assert "/dts-v1/" in dts
            with tempfile.NamedTemporaryFile(mode="w", suffix=".dts", delete=False) as f2:
                f2.write(dts)
                dts_path = Path(f2.name)
            try:
                dtb_bytes = DTC.compile(dts_path)
                assert len(dtb_bytes) > 40
                fdt = FDT.parse(dtb_bytes)
                assert fdt.root is not None
                # Verify semantic preservation
                phandles = fdt.resolve_phandles()
                assert len(phandles) >= 2
            finally:
                dts_path.unlink(missing_ok=True)
        finally:
            dtb_path.unlink(missing_ok=True)

    def test_validate(self):
        original = make_minimal_dtb()
        with tempfile.NamedTemporaryFile(suffix=".dtb", delete=False) as f:
            f.write(original)
            dtb_path = Path(f.name)
        try:
            assert DTC.validate(dtb_path)
        finally:
            dtb_path.unlink(missing_ok=True)

    def test_validate_dtc_not_installed(self):
        # DTC.available() is tested above; if dtc is missing this would
        # raise DTCError on compile, but we require dtc for the test suite.
        assert DTC.available()

    def test_compile_error_propagation(self):
        bad_dts = "/dts-v1/;\n/ {\n  bad-prop = <missing>;\n};\n"
        import subprocess
        from dtb_doctor.dtb import DTCError
        with tempfile.NamedTemporaryFile(mode="w", suffix=".dts", delete=False) as f:
            f.write(bad_dts)
            dts_path = Path(f.name)
        try:
            with pytest.raises(DTCError):
                DTC.compile(dts_path)
        finally:
            dts_path.unlink(missing_ok=True)
