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
    # Use properties ending in -phandle and -supply to ensure recognition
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
        vmmc-supply = <&node_a>;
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
        vmmc-supply = <&node_a>;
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
        phandle_changes = [p for p in result.changed_properties if "phandle" in p.prop_name or "supply" in p.prop_name]
        # Should have no changes to phandle properties since they point to same logical node
        assert len(phandle_changes) == 0
    
    def test_renumbered_phandles_preserved(self):
        """Renumbering phandle IDs without changing targets should NOT be detected as a change."""
        # Both DTBs have same structure, just different phandle numbers
        # node_a has phandle 1 in dtb_a, phandle 2 in dtb_b
        # node_b references node_a in both cases
        dts_a = "/dts-v1/;\n/ {\n    node_a: node_a {\n        phandle = <1>;\n        compatible = \"a\";\n    };\n    node_b: node_b {\n        phandle = <2>;\n        compatible = \"b\";\n        sound-dai-phandle = <&node_a>;\n    };\n};\n"
        dts_b = "/dts-v1/;\n/ {\n    node_a: node_a {\n        phandle = <2>;\n        compatible = \"a\";\n    };\n    node_b: node_b {\n        phandle = <3>;\n        compatible = \"b\";\n        sound-dai-phandle = <&node_a>;\n    };\n};\n"
        
        with tempfile.NamedTemporaryFile(mode="w", suffix=".dts", delete=False) as f:
            f.write(dts_a)
            f.flush()
            dtb_a = DTC.compile(Path(f.name))
        with tempfile.NamedTemporaryFile(mode="w", suffix=".dts", delete=False) as f:
            f.write(dts_b)
            f.flush()
            dtb_b = DTC.compile(Path(f.name))
        
        fdt_a = FDT.parse(dtb_a)
        fdt_b = FDT.parse(dtb_b)
        result = compare_fdt(fdt_a, fdt_b)
        
        # Should NOT detect changes in phandle properties since targets are the same
        phandle_changes = [p for p in result.changed_properties if "phandle" in p.prop_name or "supply" in p.prop_name]
        assert len(phandle_changes) == 0, f"False positive: phandle renumbering detected as change: {phandle_changes}"
    
    def test_changed_reference_targets_detected(self):
        """Identical phandle numbers referencing different nodes SHOULD be detected."""
        # dtb_a: node_b references node_a (phandle 1)
        # dtb_b: node_b references node_c (phandle 1) - same number, different target!
        dts_a = "/dts-v1/;\n/ {\n    node_a: node_a {\n        phandle = <1>;\n        compatible = \"a\";\n    };\n    node_b: node_b {\n        phandle = <2>;\n        compatible = \"b\";\n        sound-dai-phandle = <&node_a>;\n    };\n};\n"
        dts_b = "/dts-v1/;\n/ {\n    node_c: node_c {\n        phandle = <1>;\n        compatible = \"c\";\n    };\n    node_b: node_b {\n        phandle = <2>;\n        compatible = \"b\";\n        sound-dai-phandle = <&node_c>;\n    };\n};\n"
        
        with tempfile.NamedTemporaryFile(mode="w", suffix=".dts", delete=False) as f:
            f.write(dts_a)
            f.flush()
            dtb_a = DTC.compile(Path(f.name))
        with tempfile.NamedTemporaryFile(mode="w", suffix=".dts", delete=False) as f:
            f.write(dts_b)
            f.flush()
            dtb_b = DTC.compile(Path(f.name))
        
        fdt_a = FDT.parse(dtb_a)
        fdt_b = FDT.parse(dtb_b)
        result = compare_fdt(fdt_a, fdt_b)
        
        # SHOULD detect the change since reference target changed
        phandle_changes = [p for p in result.changed_properties if "phandle" in p.prop_name or "supply" in p.prop_name]
        assert len(phandle_changes) > 0, "Failed to detect changed phandle reference target"
    
    def test_gpio_pin_change_detected(self):
        """Changing GPIO pin number should be detected."""
        dts_a = "/dts-v1/;\n/ {\n    gpio_ctrl: gpio_ctrl {\n        phandle = <1>;\n        compatible = \"gpio\";\n        #gpio-cells = <2>;\n    };\n    dev {\n        gpios = <&gpio_ctrl 5 0>;\n    };\n};\n"
        dts_b = "/dts-v1/;\n/ {\n    gpio_ctrl: gpio_ctrl {\n        phandle = <1>;\n        compatible = \"gpio\";\n        #gpio-cells = <2>;\n    };\n    dev {\n        gpios = <&gpio_ctrl 6 0>;\n    };\n};\n"
        
        with tempfile.NamedTemporaryFile(mode="w", suffix=".dts", delete=False) as f:
            f.write(dts_a)
            f.flush()
            dtb_a = DTC.compile(Path(f.name))
        with tempfile.NamedTemporaryFile(mode="w", suffix=".dts", delete=False) as f:
            f.write(dts_b)
            f.flush()
            dtb_b = DTC.compile(Path(f.name))
        
        fdt_a = FDT.parse(dtb_a)
        fdt_b = FDT.parse(dtb_b)
        result = compare_fdt(fdt_a, fdt_b)
        
        gpio_changes = [p for p in result.changed_properties if p.prop_name == "gpios"]
        assert len(gpio_changes) > 0, "Failed to detect GPIO pin change"
    
    def test_gpio_flags_change_detected(self):
        """Changing GPIO flags should be detected."""
        dts_a = "/dts-v1/;\n/ {\n    gpio_ctrl: gpio_ctrl {\n        phandle = <1>;\n        compatible = \"gpio\";\n        #gpio-cells = <2>;\n    };\n    dev {\n        gpios = <&gpio_ctrl 5 0>;\n    };\n};\n"
        dts_b = "/dts-v1/;\n/ {\n    gpio_ctrl: gpio_ctrl {\n        phandle = <1>;\n        compatible = \"gpio\";\n        #gpio-cells = <2>;\n    };\n    dev {\n        gpios = <&gpio_ctrl 5 1>;\n    };\n};\n"
        
        with tempfile.NamedTemporaryFile(mode="w", suffix=".dts", delete=False) as f:
            f.write(dts_a)
            f.flush()
            dtb_a = DTC.compile(Path(f.name))
        with tempfile.NamedTemporaryFile(mode="w", suffix=".dts", delete=False) as f:
            f.write(dts_b)
            f.flush()
            dtb_b = DTC.compile(Path(f.name))
        
        fdt_a = FDT.parse(dtb_a)
        fdt_b = FDT.parse(dtb_b)
        result = compare_fdt(fdt_a, fdt_b)
        
        gpio_changes = [p for p in result.changed_properties if p.prop_name == "gpios"]
        assert len(gpio_changes) > 0, "Failed to detect GPIO flags change"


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
        # Values should be hex strings (raw bytes)
        assert data_changes[0].old_val != data_changes[0].new_val
        assert isinstance(data_changes[0].old_val, str)
        assert isinstance(data_changes[0].new_val, str)
    



def test_boolean_property_json_safe(tmp_path):
    import json
    a = tmp_path / "a.dts"
    b = tmp_path / "b.dts"
    a.write_text('/dts-v1/;\n/ { test-boolean; };\n')
    b.write_text('/dts-v1/;\n/ { };\n')
    result = compare_fdt(FDT.parse(DTC.compile(a)), FDT.parse(DTC.compile(b)))
    change = next(p for p in result.changed_properties if p.prop_name == "test-boolean")
    assert change.old_val == "" and change.new_val is None
    assert json.loads(json.dumps(change.old_val)) == ""


def test_clock_and_pinctrl_normalization_preserves_arguments(tmp_path):
    source = tmp_path / "test.dts"
    def tree(clock, cfg, arg):
        source.write_text(f'''/dts-v1/;
        / {{
            clk {{ phandle = <{clock}>; #clock-cells = <1>; }};
            cfg {{ phandle = <{cfg}>; }};
            unused {{ linux,phandle = <{cfg + 1}>; }};
            dev {{
                clocks = <{clock} {arg}>;
                pinctrl-0 = <{cfg}>;
                rockchip,pins = <0 5 1 {cfg}>;
            }};
        }};''')
        return FDT.parse(DTC.compile(source))
    a = tree(1, 2, 5)
    b = tree(10, 20, 5)
    assert compare_fdt(a, b).changed_properties == []
    c = tree(10, 20, 6)
    changes = compare_fdt(a, c).changed_properties
    assert len(changes) == 1 and changes[0].prop_name == "clocks"
    assert changes[0].old_val == ["<phandle:/clk>", 5]
    assert changes[0].new_val == ["<phandle:/clk>", 6]


def test_added_phandle_metadata_not_semantic_change(tmp_path):
    source = tmp_path / "test.dts"
    source.write_text('/dts-v1/; / { dev {}; };')
    a = FDT.parse(DTC.compile(source))
    source.write_text('/dts-v1/; / { dev { phandle = <1>; }; };')
    b = FDT.parse(DTC.compile(source))
    assert compare_fdt(a, b).changed_properties == []
