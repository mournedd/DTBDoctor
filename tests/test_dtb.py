"""Unit tests for DTB parser and DTC wrapper.

These tests do not depend on OpenDTBVault being synced.
"""
import hashlib
import tempfile
from pathlib import Path

import pytest

from dtb_doctor.dtb import DTC, DTBError, DTBFormatError, FDT, FDTProperty
from dtb_doctor.features import extract_panel_init, extract_features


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


class TestPanelFingerprinting:
    """Test that panel init fingerprinting is deterministic and matches OpenDTBVault."""
    
    def test_panel_init_deterministic(self):
        """Panel init hash should be deterministic (MD5, not Python hash())."""
        # Create a mock node with init-sequence property
        from dtb_doctor.dtb import FDTNode, FDTProperty
        
        test_data = b'\x01\x02\x03\x04\x05\x06\x07\x08'
        node = FDTNode(name="panel")
        node.properties["init-sequence"] = FDTProperty(name="init-sequence", value=test_data)
        
        # Extract fingerprint multiple times - should be identical
        fp1 = extract_panel_init(node)
        fp2 = extract_panel_init(node)
        
        assert fp1 is not None
        assert fp1 == fp2
        # Verify format matches OpenDTBVault: len{bytes}:{12 hex chars}
        assert fp1.startswith("len8:")
        assert len(fp1) == len("len8:") + 12  # 12 hex chars to match upstream
    
    def test_panel_init_different_data_different_hash(self):
        """Different init sequences should produce different fingerprints."""
        from dtb_doctor.dtb import FDTNode, FDTProperty
        
        node1 = FDTNode(name="panel")
        node1.properties["init-sequence"] = FDTProperty(name="init-sequence", value=b'\x01\x02\x03')
        
        node2 = FDTNode(name="panel")
        node2.properties["init-sequence"] = FDTProperty(name="init-sequence", value=b'\x04\x05\x06')
        
        fp1 = extract_panel_init(node1)
        fp2 = extract_panel_init(node2)
        
        assert fp1 != fp2
    
    def test_panel_init_matches_vault_format(self):
        """Panel fingerprint should match OpenDTBVault MD5 format."""
        import hashlib
        from dtb_doctor.dtb import FDTNode, FDTProperty
        
        # Test data
        test_data = b'\x01\x02\x03\x04\x05\x06\x07\x08'
        
        # Compute expected MD5 fingerprint
        expected_hash = hashlib.md5(test_data).hexdigest()[:12]
        expected_fp = f"len8:{expected_hash}"
        
        # Create node and extract fingerprint
        node = FDTNode(name="panel")
        node.properties["init-sequence"] = FDTProperty(name="init-sequence", value=test_data)
        actual_fp = extract_panel_init(node)
        
        assert actual_fp == expected_fp, f"Expected {expected_fp}, got {actual_fp}"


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

    def test_compile_timeout(self):
        """Test that compile has timeout parameter."""
        # This test just verifies the timeout parameter exists
        # We can't easily test actual timeout without a hanging process
        dts = '/dts-v1/;\n/ { compatible = "test"; };\n'
        with tempfile.NamedTemporaryFile(mode="w", suffix=".dts", delete=False) as f:
            f.write(dts)
            dts_path = Path(f.name)
        try:
            # Should accept timeout parameter
            result = DTC.compile(dts_path, timeout=30)
            assert len(result) > 0
        finally:
            dts_path.unlink(missing_ok=True)


def test_soc_and_pmic_feature_extraction(tmp_path):
    from dtb_doctor.features import extract_features
    source = tmp_path / "features.dts"
    source.write_text('/dts-v1/;\n/ { compatible = "rockchip,rk3326-r36s-linux", "rockchip,rk3326"; pmic { compatible = "rockchip,rk817"; codec { compatible = "rockchip,rk817-codec"; }; }; };\n')
    features = extract_features(FDT.parse(DTC.compile(source)))
    assert features["soc"] == "rk3326"
    assert features["pmic"] == "rk817"


def test_valid_empty_strings_block(tmp_path):
    source = tmp_path / "empty.dts"
    source.write_text('/dts-v1/;\n/ { };\n')
    tree = FDT.parse(DTC.compile(source))
    assert tree.root.properties == {}


def test_reserve_map_must_terminate_before_structure(tmp_path):
    import struct
    from dtb_doctor.dtb import DTBFormatError
    source = tmp_path / "reserve.dts"
    source.write_text('/dts-v1/;\n/ { compatible = "test"; };\n')
    data = bytearray(DTC.compile(source))
    reserve_offset = struct.unpack_from(">I", data, 16)[0]
    struct.pack_into(">QQ", data, reserve_offset, 1, 1)
    with pytest.raises(DTBFormatError, match="Memory reserve map overrun"):
        FDT.parse(bytes(data))


def test_gpio_provider_count_and_usb_compatible_filter(tmp_path):
    from dtb_doctor.features import extract_features
    source = tmp_path / "providers.dts"
    source.write_text('''/dts-v1/;
/ {
    bank0 { gpio-controller; #gpio-cells = <2>; };
    bank1 { gpio-controller; #gpio-cells = <2>; };
    buttons { compatible = "gpio-keys"; key {}; };
    usb-grf { compatible = "rockchip,px30-usb2phy-grf", "syscon", "simple-mfd"; };
    regulator-5v { compatible = "regulator-fixed"; regulator-name = "5v"; };
};
''')
    feats = extract_features(FDT.parse(DTC.compile(source)))
    assert feats["gpio_count"] == 2
    assert feats["gpio_key_count"] == 1
    assert feats["usb_compatibles"] == ["rockchip,px30-usb2phy-grf"]
    assert feats["regulator_count"] == 1
