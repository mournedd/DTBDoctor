"""Unit tests for semantic comparison engine.

These tests verify memory reservation comparison, phandle normalization,
and proper binary property handling.
"""
import tempfile
from pathlib import Path

import pytest

from dtb_doctor.compare import compare_fdt, compare_dtb_files
from dtb_doctor.dtb import DTC, FDT


def make_dtb_with_memory_reservations() -> tuple[bytes, bytes]:
    """Create two DTBs with different memory reservations.
    
    Memory reservations are specified with /memreserve/ directives at the top level.
    """
    dts_a = """/dts-v1/;

/memreserve/ 0x90000000 0x01000000;

/ {
    compatible = "test,device-a";
    model = "Test Device A";
};
"""
    dts_b = """/dts-v1/;

/memreserve/ 0x91000000 0x01000000;

/ {
    compatible = "test,device-b";
    model = "Test Device B";
};
"""
    with tempfile.NamedTemporaryFile(mode="w", suffix=".dts", delete=False) as f:
        f.write(dts_a)
        dts_a_path = Path(f.name)
    with tempfile.NamedTemporaryFile(mode="w", suffix=".dts", delete=False) as f:
        f.write(dts_b)
        dts_b_path = Path(f.name)
    
    try:
        dtb_a = DTC.compile(dts_a_path)
        dtb_b = DTC.compile(dts_b_path)
        return dtb_a, dtb_b
    finally:
        dts_a_path.unlink(missing_ok=True)
        dts_b_path.unlink(missing_ok=True)


def make_dtb_with_phandles() -> tuple[bytes, bytes]:
    """Create two DTBs with same structure but different phandle values."""
    # These should be semantically equivalent despite different phandle numbers
    # Use a property name ending in -phandle to ensure it's recognized as a phandle reference
    dts_a = """/dts-v1/;
/ {
    compatible = "test,device";
    
    node_a: node_a {
        phandle = <0x01>;
        compatible = "test,node-a";
    };
    
    node_b {
        phandle = <0x02>;
        compatible = "test,node-b";
        sound-dai-phandle = <&node_a>;
    };
};
"""
    dts_b = """/dts-v1/;
/ {
    compatible = "test,device";
    
    node_a: node_a {
        phandle = <0x10>;  /* Different phandle value */
        compatible = "test,node-a";
    };
    
    node_b {
        phandle = <0x20>;  /* Different phandle value */
        compatible = "test,node-b";
        sound-dai-phandle = <&node_a>;
    };
};
"""
    with tempfile.NamedTemporaryFile(mode="w", suffix=".dts", delete=False) as f:
        f.write(dts_a)
        dts_a_path = Path(f.name)
    with tempfile.NamedTemporaryFile(mode="w", suffix=".dts", delete=False) as f:
        f.write(dts_b)
        dts_b_path = Path(f.name)
    
    try:
        dtb_a = DTC.compile(dts_a_path)
        dtb_b = DTC.compile(dts_b_path)
        return dtb_a, dtb_b
    finally:
        dts_a_path.unlink(missing_ok=True)
        dts_b_path.unlink(missing_ok=True)


def make_dtb_with_binary_property() -> tuple[bytes, bytes]:
    """Create DTBs with binary (non-string) properties."""
    dts_a = """/dts-v1/;
/ {
    compatible = "test,device";
    test-data = [01 02 03 04 05 06 07 08];
};
"""
    dts_b = """/dts-v1/;
/ {
    compatible = "test,device";
    test-data = [01 02 03 04 05 06 07 09];  /* Last byte different */
};
"""
    with tempfile.NamedTemporaryFile(mode="w", suffix=".dts", delete=False) as f:
        f.write(dts_a)
        dts_a_path = Path(f.name)
    with tempfile.NamedTemporaryFile(mode="w", suffix=".dts", delete=False) as f:
        f.write(dts_b)
        dts_b_path = Path(f.name)
    
    try:
        dtb_a = DTC.compile(dts_a_path)
        dtb_b = DTC.compile(dts_b_path)
        return dtb_a, dtb_b
    finally:
        dts_a_path.unlink(missing_ok=True)
        dts_b_path.unlink(missing_ok=True)


class TestMemoryReservations:
    """Test memory reservation comparison."""
    
    def test_detects_memory_reservation_changes(self):
        """Should detect when memory reservations differ."""
        dtb_a, dtb_b = make_dtb_with_memory_reservations()
        
        fdt_a = FDT.parse(dtb_a)
        fdt_b = FDT.parse(dtb_b)
        
        result = compare_fdt(fdt_a, fdt_b)
        
        assert result.memory_reservation_changed is True
        assert len(result.memory_reservations_a) > 0
        assert len(result.memory_reservations_b) > 0
        assert result.memory_reservations_a != result.memory_reservations_b


class TestPhandleNormalization:
    """Test phandle reference normalization."""
    
    def test_normalizes_phandle_references(self):
        """Should treat DTBs with different phandle values as equivalent if structure is same."""
        dtb_a, dtb_b = make_dtb_with_phandles()
        
        fdt_a = FDT.parse(dtb_a)
        fdt_b = FDT.parse(dtb_b)
        
        result = compare_fdt(fdt_a, fdt_b)
        
        # The phandle references should be normalized, so no differences in phandle properties
        phandle_changes = [p for p in result.changed_properties if "phandle" in p.prop_name]
        # Should have no changes to phandle properties since they point to same logical node
        assert len(phandle_changes) == 0


class TestBinaryProperties:
    """Test binary property comparison."""
    
    def test_detects_binary_property_changes(self):
        """Should correctly compare binary properties."""
        dtb_a, dtb_b = make_dtb_with_binary_property()
        
        fdt_a = FDT.parse(dtb_a)
        fdt_b = FDT.parse(dtb_b)
        
        result = compare_fdt(fdt_a, fdt_b)
        
        # Should detect the change in test-data
        data_changes = [p for p in result.changed_properties if p.prop_name == "test-data"]
        assert len(data_changes) == 1
        # Values should be hex strings
        assert data_changes[0].old_val != data_changes[0].new_val
    
    def test_binary_properties_not_decoded_as_strings(self):
        """Binary properties should be decoded as u32 list or hex, not strings."""
        dtb_a, dtb_b = make_dtb_with_binary_property()
        
        fdt_a = FDT.parse(dtb_a)
        fdt_b = FDT.parse(dtb_b)
        
        result = compare_fdt(fdt_a, fdt_b)
        
        # Binary data should be represented as u32 list or hex string, not string list
        for prop_diff in result.changed_properties:
            if prop_diff.prop_name == "test-data":
                # Should be either list of ints (u32) or hex string
                assert isinstance(prop_diff.old_val, (list, str))
                assert isinstance(prop_diff.new_val, (list, str))
                # Should NOT be a list of strings
                if isinstance(prop_diff.old_val, list):
                    assert not all(isinstance(v, str) for v in prop_diff.old_val)
