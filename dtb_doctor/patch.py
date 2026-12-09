"""Safe patch generation and validation."""
from __future__ import annotations

import difflib
import hashlib
import json
import tempfile
import zipfile
from pathlib import Path
from typing import Any, Optional

from .compare import compare_fdt
from .dtb import DTC, FDT


def generate_dts_diff(original_dts: str, patched_dts: str, label_a: str = "a", label_b: str = "b") -> str:
    return "".join(difflib.unified_diff(
        original_dts.splitlines(keepends=True),
        patched_dts.splitlines(keepends=True),
        fromfile=f"{label_a}.dts",
        tofile=f"{label_b}.dts",
    ))


def validate_compiled_dtb(original_path: Path, patched_dtb_bytes: bytes, expected_changes: Optional[list[dict]] = None) -> dict[str, Any]:
    """Validate a patched DTB with fail-closed semantics.
    
    Compares raw property bytes, rejects unexpected node/memory changes,
    and verifies all validation stages. Fails closed on any uncertainty.
    """
    result = {
        "compile_ok": True,
        "decompile_ok": True,
        "semantic_check_ok": True,
        "sha256_original": "",
        "sha256_patched": "",
        "differences_summary": {},
        "changed_properties": [],
        "memory_reservations_changed": False,
        "nodes_added": 0,
        "nodes_removed": 0,
        "warnings": [],
        "errors": [],
    }
    original_dtb = FDT.from_file(original_path)
    result["sha256_original"] = hashlib.sha256(original_path.read_bytes()).hexdigest()
    result["sha256_patched"] = hashlib.sha256(patched_dtb_bytes).hexdigest()

    with tempfile.NamedTemporaryFile(suffix=".dtb", delete=False) as tmp:
        tmp.write(patched_dtb_bytes)
        tmp_path = Path(tmp.name)

    dts_path: Optional[Path] = None
    try:
        # Decompile patched
        patched_dts = DTC.decompile(tmp_path)
        # Recompile to verify roundtrip
        with tempfile.NamedTemporaryFile(mode="w", suffix=".dts", delete=False) as dts_tmp:
            dts_tmp.write(patched_dts)
            dts_path = Path(dts_tmp.name)
        roundtrip = DTC.compile(dts_path)
        # Parse roundtrip for comparison
        round_fdt = FDT.parse(roundtrip)

        diff = compare_fdt(original_dtb, round_fdt)
        result["differences_summary"] = diff.subsystem_summary
        result["changed_properties"] = [
            {"path": p.node_path, "prop": p.prop_name, "diff_type": p.diff_type,
             "old_raw": p.old_val, "new_raw": p.new_val}
            for p in diff.changed_properties
        ]
        result["nodes_added"] = len(diff.added_nodes)
        result["nodes_removed"] = len(diff.removed_nodes)
        
        # Check memory reservations
        if set(original_dtb.mem_reserve_map) != set(round_fdt.mem_reserve_map):
            result["memory_reservations_changed"] = True
            result["semantic_check_ok"] = False
            result["errors"].append("Memory reservations changed - not allowed in patches")
        
        # Check for unexpected node additions/removals
        if diff.added_nodes:
            result["semantic_check_ok"] = False
            result["errors"].append(f"Unexpected nodes added: {len(diff.added_nodes)}")
        if diff.removed_nodes:
            result["semantic_check_ok"] = False
            result["errors"].append(f"Unexpected nodes removed: {len(diff.removed_nodes)}")
        
        # Verify only expected changes were made (fail closed)
        if expected_changes:
            expected_set = {(c.get("node", ""), c.get("property", "")) for c in expected_changes}
            actual_set = {(p.node_path, p.prop_name) for p in diff.changed_properties}
            
            unexpected = actual_set - expected_set
            if unexpected:
                result["semantic_check_ok"] = False
                result["errors"].append(f"Unexpected property changes: {sorted(unexpected)}")
            
            missing = expected_set - actual_set
            if missing:
                result["semantic_check_ok"] = False
                result["errors"].append(f"Expected changes not found: {sorted(missing)}")
        else:
            # No expected changes provided - any change is suspicious
            if diff.changed_properties or diff.added_nodes or diff.removed_nodes:
                result["semantic_check_ok"] = False
                result["errors"].append("Changes detected but no expected changes provided for validation")
                
    except Exception as e:
        result["decompile_ok"] = False
        result["semantic_check_ok"] = False
        result["errors"].append(f"Validation error: {e}")
    finally:
        tmp_path.unlink(missing_ok=True)
        if dts_path is not None:
            dts_path.unlink(missing_ok=True)

    return result


def create_hotfix_zip(original_path: Path, patched_dtb_bytes: bytes, report: dict[str, Any], out_path: Path):
    """Create hotfix ZIP package.
    
    Enforces ALL validation stages. Does not allow bypassing validation.
    
    Args:
        original_path: Path to original DTB file
        patched_dtb_bytes: Patched DTB binary data
        report: Validation report from validate_compiled_dtb()
        out_path: Output ZIP file path
    """
    # Enforce ALL validation stages - no bypass allowed
    if not report.get("compile_ok"):
        raise ValueError("Cannot export: compilation failed")
    if not report.get("decompile_ok"):
        raise ValueError("Cannot export: decompile verification failed")
    if not report.get("semantic_check_ok"):
        errors = report.get("errors", ["semantic validation failed"])
        raise ValueError(f"Cannot export invalid patch: {', '.join(errors)}")
    if report.get("memory_reservations_changed"):
        raise ValueError("Cannot export: memory reservations changed")
    if report.get("nodes_added", 0) > 0 or report.get("nodes_removed", 0) > 0:
        raise ValueError("Cannot export: unexpected node changes")
    
    with zipfile.ZipFile(out_path, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("patched.dtb", patched_dtb_bytes)
        zf.writestr("rollback.dtb", original_path.read_bytes())
        zf.writestr("validation_report.json", json.dumps(report, indent=2))
        # Create README inside
        readme = (
            "DTB Doctor Hotfix Package\n"
            "=========================\n\n"
            "Files:\n"
            "- patched.dtb: compiled replacement device tree\n"
            "- rollback.dtb: original device tree for recovery\n"
            "- validation_report.json: compilation and semantic check results\n\n"
            "WARNING: Patches are experimental. Verify on test hardware before deploying.\n"
            "Do not flash directly to boot partitions without a recovery plan.\n"
        )
        zf.writestr("README.txt", readme)


def apply_property_change(dts_text: str, node_path: str, prop_name: str, new_value: str) -> str:
    """Apply a property change to a specific node in DTS text.
    
    Uses a state machine to track node scope and only modify properties
    within the correct node path.
    """
    import re
    
    lines = dts_text.splitlines(keepends=True)
    target_parts = [p for p in node_path.split('/') if p]  # Remove empty strings
    current_path = []
    output_lines = []
    replaced = False
    in_target_node = False
    brace_depth = 0
    target_brace_depth = 0
    
    for line in lines:
        stripped = line.strip()
        
        # Track node entry
        if stripped.endswith('{') and not stripped.startswith('/'):
            # Extract node name from line (handle labels like "node_name: name@0 {")
            node_match = re.match(r'^(?:([\w@_.-]+):\s*)?([\w@_.-]+)\s*\{', stripped)
            if node_match:
                node_name = node_match.group(2)
                if node_name and node_name not in ('/dts-v1/',):
                    current_path.append(node_name)
                    brace_depth += 1
                    
                    # Check if we're at the target node
                    if current_path == target_parts:
                        in_target_node = True
                        target_brace_depth = brace_depth
        
        # Track node exit (handles both "}" and "};")
        if stripped == '}' or stripped == '};':
            if in_target_node and brace_depth == target_brace_depth:
                in_target_node = False
            if current_path:
                current_path.pop()
            brace_depth = max(0, brace_depth - 1)
        
        # Try to replace property if we're in the target node
        if in_target_node and brace_depth == target_brace_depth:
            # Match property assignment: prop_name = value;
            prop_pattern = re.compile(r'^(\s*' + re.escape(prop_name) + r'\s*=\s*)([^;]+)(;.*)$')
            match = prop_pattern.match(line)
            if match:
                # Preserve indentation and semicolon
                indent = match.group(1)
                semicolon = match.group(3)
                new_line = f"{indent}{new_value}{semicolon}"
                output_lines.append(new_line)
                replaced = True
                continue
        
        output_lines.append(line)
    
    if not replaced:
        raise ValueError(f"Could not locate property '{prop_name}' in node '{node_path}'")
    
    return ''.join(output_lines)


def build_patch(original_path: Path, recipe: dict[str, Any]) -> dict[str, Any]:
    """Apply a diagnostic recipe to generate a patched DTB with full validation."""
    if not DTC.available():
        raise RuntimeError("dtc is required for patch generation")
    original_dts = DTC.decompile(original_path)
    patched_dts = original_dts

    changes = recipe.get("changes", [])
    expected_changes = []
    
    for change in changes:
        node_path = change.get("node", "")
        prop_name = change.get("property", "")
        new_value = change.get("value", "")
        if not node_path or not prop_name:
            continue
        patched_dts = apply_property_change(patched_dts, node_path, prop_name, new_value)
        expected_changes.append({"node": node_path, "property": prop_name})

    with tempfile.NamedTemporaryFile(mode="w", suffix=".dts", delete=False) as dts_tmp:
        dts_tmp.write(patched_dts)
        dts_path = Path(dts_tmp.name)

    try:
        patched_dtb = DTC.compile(dts_path)
        validate = validate_compiled_dtb(original_path, patched_dtb, expected_changes if expected_changes else None)
        validate["compile_ok"] = True
    except Exception as e:
        validate = {
            "compile_ok": False,
            "error": str(e),
        }
        patched_dtb = b""
    finally:
        dts_path.unlink(missing_ok=True)

    return {
        "patched_dtb": patched_dtb,
        "validation": validate,
        "diff_text": generate_dts_diff(original_dts, patched_dts),
    }
