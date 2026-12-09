"""Unit tests for patch generation.

These tests verify that patches are generated correctly and safely.
"""
import tempfile
from pathlib import Path

import pytest

from dtb_doctor.dtb import DTC, FDT
from dtb_doctor.patch import (
    apply_property_change,
    build_patch,
    create_hotfix_zip,
    validate_compiled_dtb,
)


def make_test_dtb_with_multiple_status() -> bytes:
    """Create a DTB with multiple nodes having 'status' property."""
    dts = """/dts-v1/;
/ {
    compatible = "test,device";
    model = "Test Device";
    
    node_a {
        status = "okay";
        compatible = "test,node-a";
    };
    
    node_b {
        status = "disabled";
        compatible = "test,node-b";
    };
    
    child_node {
        node_c {
            status = "okay";
            compatible = "test,node-c";
        };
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


class TestPropertyChange:
    """Test apply_property_change function."""
    
    def test_changes_correct_node(self):
        """Property change should only affect the specified node path."""
        dts = """/dts-v1/;
/ {
    node_a {
        status = "okay";
    };
    node_b {
        status = "disabled";
    };
};
"""
        # Change status in node_b only
        result = apply_property_change(dts, "/node_b", "status", '"reserved"')
        
        # Verify node_a is unchanged
        assert 'node_a {\n        status = "okay";' in result
        # Verify node_b is changed
        assert 'node_b {\n        status = "reserved";' in result
    
    def test_changes_nested_node(self):
        """Property change should work with nested node paths."""
        dts = """/dts-v1/;
/ {
    parent {
        child {
            status = "okay";
        };
    };
    other {
        status = "disabled";
    };
};
"""
        result = apply_property_change(dts, "/parent/child", "status", '"reserved"')
        
        # Verify parent/child is changed
        assert 'child {\n            status = "reserved";' in result
        # Verify other is unchanged
        assert 'other {\n        status = "disabled";' in result
    
    def test_raises_on_missing_property(self):
        """Should raise error if property not found in specified node."""
        dts = """/dts-v1/;
/ {
    node_a {
        status = "okay";
    };
};
"""
        with pytest.raises(ValueError, match="Could not locate property"):
            apply_property_change(dts, "/node_a", "nonexistent", '"value"')
    
    def test_raises_on_missing_node(self):
        """Should raise error if node path not found."""
        dts = """/dts-v1/;
/ {
    node_a {
        status = "okay";
    };
};
"""
        with pytest.raises(ValueError, match="Could not locate property"):
            apply_property_change(dts, "/nonexistent", "status", '"value"')


class TestPatchValidation:
    """Test patch validation logic."""
    
    def test_validates_expected_changes(self):
        """Validation should verify only expected properties changed."""
        original_dtb = make_test_dtb_with_multiple_status()
        
        with tempfile.NamedTemporaryFile(suffix=".dtb", delete=False) as f:
            f.write(original_dtb)
            orig_path = Path(f.name)
        
        try:
            # Create a patched DTB
            original_dts = DTC.decompile(orig_path)
            patched_dts = apply_property_change(original_dts, "/node_a", "status", '"reserved"')
            
            with tempfile.NamedTemporaryFile(mode="w", suffix=".dts", delete=False) as f2:
                f2.write(patched_dts)
                patched_dts_path = Path(f2.name)
            
            try:
                patched_dtb = DTC.compile(patched_dts_path)
                
                # Validate with expected changes
                expected = [{"node": "/node_a", "property": "status", "value": '"reserved"'}]
                result = validate_compiled_dtb(orig_path, patched_dtb, expected)
                
                assert result["semantic_check_ok"] is True
                assert len(result["errors"]) == 0
            finally:
                patched_dts_path.unlink(missing_ok=True)
        finally:
            orig_path.unlink(missing_ok=True)
    
    def test_detects_unexpected_changes(self):
        """Validation should detect when unexpected properties changed."""
        original_dtb = make_test_dtb_with_multiple_status()
        
        with tempfile.NamedTemporaryFile(suffix=".dtb", delete=False) as f:
            f.write(original_dtb)
            orig_path = Path(f.name)
        
        try:
            # Create a patched DTB that changes TWO properties
            original_dts = DTC.decompile(orig_path)
            patched_dts = apply_property_change(original_dts, "/node_a", "status", '"reserved"')
            # Also change node_b (unexpected!)
            patched_dts = apply_property_change(patched_dts, "/node_b", "status", '"reserved"')
            
            with tempfile.NamedTemporaryFile(mode="w", suffix=".dts", delete=False) as f2:
                f2.write(patched_dts)
                patched_dts_path = Path(f2.name)
            
            try:
                patched_dtb = DTC.compile(patched_dts_path)
                
                # Validate expecting only node_a to change
                expected = [{"node": "/node_a", "property": "status", "value": '"reserved"'}]
                result = validate_compiled_dtb(orig_path, patched_dtb, expected)
                
                assert result["semantic_check_ok"] is False
                assert any("Unexpected" in err for err in result["errors"])
            finally:
                patched_dts_path.unlink(missing_ok=True)
        finally:
            orig_path.unlink(missing_ok=True)


class TestBuildPatch:
    """Test full patch building workflow."""
    
    def test_build_patch_with_recipe(self):
        """Test building a patch from a recipe."""
        original_dtb = make_test_dtb_with_multiple_status()
        
        with tempfile.NamedTemporaryFile(suffix=".dtb", delete=False) as f:
            f.write(original_dtb)
            orig_path = Path(f.name)
        
        recipe = {
            "changes": [
                {"node": "/node_a", "property": "status", "value": '"reserved"'}
            ]
        }
        
        try:
            result = build_patch(orig_path, recipe)
            
            assert result["patched_dtb"] is not None
            assert result["validation"]["compile_ok"] is True
            assert result["validation"]["semantic_check_ok"] is True
        finally:
            orig_path.unlink(missing_ok=True)
    
    def test_build_patch_rejects_invalid_recipe(self):
        """Test that invalid recipes are caught."""
        original_dtb = make_test_dtb_with_multiple_status()
        
        with tempfile.NamedTemporaryFile(suffix=".dtb", delete=False) as f:
            f.write(original_dtb)
            orig_path = Path(f.name)
        
        # Recipe with non-existent node
        recipe = {
            "changes": [
                {"node": "/nonexistent", "property": "status", "value": '"reserved"'}
            ]
        }
        
        try:
            # Should raise ValueError for non-existent node
            with pytest.raises(ValueError, match="Could not locate property"):
                build_patch(orig_path, recipe)
        finally:
            orig_path.unlink(missing_ok=True)
    
    def test_validation_rejects_incorrect_values(self):
        """Validation should reject patches with incorrect property values."""
        original_dtb = make_test_dtb_with_multiple_status()
        
        with tempfile.NamedTemporaryFile(suffix=".dtb", delete=False) as f:
            f.write(original_dtb)
            orig_path = Path(f.name)
        
        try:
            original_dts = DTC.decompile(orig_path)
            # Apply a change to node_a
            patched_dts = apply_property_change(original_dts, "/node_a", "status", '"reserved"')
            
            with tempfile.NamedTemporaryFile(mode="w", suffix=".dts", delete=False) as f2:
                f2.write(patched_dts)
                patched_dts_path = Path(f2.name)
            
            try:
                patched_dtb = DTC.compile(patched_dts_path)
                
                # Validate with WRONG expected value
                expected = [{"node": "/node_a", "property": "status", "value": '"wrong_value"'}]
                result = validate_compiled_dtb(orig_path, patched_dtb, expected)
                
                assert result["compile_ok"] is True
                assert result["semantic_check_ok"] is False
                assert any("Incorrect requested value" in err for err in result["errors"])
            finally:
                patched_dts_path.unlink(missing_ok=True)
        finally:
            orig_path.unlink(missing_ok=True)
    
    def test_failed_validation_prevents_zip_creation(self):
        """ZIP export should fail when validation fails."""
        original_dtb = make_test_dtb_with_multiple_status()
        
        with tempfile.NamedTemporaryFile(suffix=".dtb", delete=False) as f:
            f.write(original_dtb)
            orig_path = Path(f.name)
        
        # Create a path for the ZIP (but don't create the file yet)
        zip_path = Path(tempfile.mktemp(suffix=".zip"))
        
        try:
            # Create an invalid validation report
            invalid_report = {
                "compile_ok": True,
                "decompile_ok": True,
                "semantic_check_ok": False,
                "errors": ["Test validation error"],
                "memory_reservations_changed": False,
                "nodes_added": 0,
                "nodes_removed": 0,
            }
            
            # Should raise ValueError
            with pytest.raises(ValueError, match="Cannot export invalid patch"):
                create_hotfix_zip(orig_path, b"fake_dtb_data", invalid_report, zip_path)
            
            # ZIP should not be created
            assert not zip_path.exists()
        finally:
            orig_path.unlink(missing_ok=True)
            if zip_path.exists():
                zip_path.unlink(missing_ok=True)
    
    def test_memory_reservation_change_prevents_export(self):
        """Memory reservation changes should prevent ZIP export."""
        original_dtb = make_test_dtb_with_multiple_status()
        
        with tempfile.NamedTemporaryFile(suffix=".dtb", delete=False) as f:
            f.write(original_dtb)
            orig_path = Path(f.name)
        
        zip_path = Path(tempfile.mktemp(suffix=".zip"))
        
        try:
            # Create a report with memory reservation changes
            invalid_report = {
                "compile_ok": True,
                "decompile_ok": True,
                "semantic_check_ok": True,
                "errors": [],
                "memory_reservations_changed": True,  # This should block export
                "nodes_added": 0,
                "nodes_removed": 0,
            }
            
            with pytest.raises(ValueError, match="memory reservations"):
                create_hotfix_zip(orig_path, b"fake_dtb_data", invalid_report, zip_path)
        finally:
            orig_path.unlink(missing_ok=True)
            if zip_path.exists():
                zip_path.unlink(missing_ok=True)


def test_export_revalidates_actual_bytes(tmp_path):
    original = tmp_path / "original.dtb"
    original.write_bytes(make_test_dtb_with_multiple_status())
    recipe = {"changes": [{"node": "/node_a", "property": "status", "value": '"reserved"'}]}
    result = build_patch(original, recipe)
    assert result["validation"]["semantic_check_ok"] is True
    out = tmp_path / "hotfix.zip"
    create_hotfix_zip(original, result["patched_dtb"], result["validation"], out)
    import zipfile
    with zipfile.ZipFile(out) as archive:
        assert archive.read("patched.dtb") == result["patched_dtb"]
        assert archive.read("rollback.dtb") == original.read_bytes()
    with pytest.raises(ValueError, match="hashes"):
        create_hotfix_zip(original, original.read_bytes(), result["validation"], tmp_path / "invalid.zip")
    assert not (tmp_path / "invalid.zip").exists()
