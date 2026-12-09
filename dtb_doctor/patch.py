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


def _recipe_value(value: str) -> bytes:
    """Encode supported literal DTS values without evaluating directives."""
    import re
    import struct

    if not isinstance(value, str):
        raise ValueError("Recipe value must be a DTS literal string")
    value = value.strip()
    if re.fullmatch(r'"[^"\\\x00-\x1f]*"(?:\s*,\s*"[^"\\\x00-\x1f]*")*', value):
        return b"".join(s.encode("utf-8") + b"\0" for s in re.findall(r'"([^"]*)"', value))
    if re.fullmatch(r"<\s*(?:(?:0[xX][0-9a-fA-F]+|[0-9]+)\s+)*(?:0[xX][0-9a-fA-F]+|[0-9]+)\s*>", value):
        cells = [int(s, 16 if s.lower().startswith("0x") else 10) for s in value[1:-1].split()]
        if any(n > 0xffffffff for n in cells):
            raise ValueError("Cell out of range")
        return struct.pack(">" + "I" * len(cells), *cells)
    if re.fullmatch(r"\[\s*(?:[0-9a-fA-F]{2}\s*)+\]", value):
        return bytes.fromhex(value[1:-1])
    raise ValueError("Unsupported recipe value; use literal strings, u32 cells or byte arrays")


def _raw_snapshot(fdt: FDT) -> dict[str, dict[str, bytes]]:
    return {path: {name: prop.value for name, prop in node.properties.items()}
            for path, node in fdt.root.walk()}


def validate_compiled_dtb(original_path: Path, patched_dtb_bytes: bytes, expected_changes: Optional[list[dict]] = None) -> dict[str, Any]:
    """Validate actual binary properties independently of semantic comparison."""
    result = {
        "compile_ok": False, "decompile_ok": False, "semantic_check_ok": False,
        "sha256_original": "", "sha256_patched": hashlib.sha256(patched_dtb_bytes).hexdigest(),
        "differences_summary": {}, "changed_properties": [], "memory_reservations_changed": False,
        "nodes_added": 0, "nodes_removed": 0, "warnings": [], "errors": [],
        "expected_changes": expected_changes or [],
    }
    try:
        original_bytes = original_path.read_bytes()
        result["sha256_original"] = hashlib.sha256(original_bytes).hexdigest()
        original = FDT.parse(original_bytes)
        patched = FDT.parse(patched_dtb_bytes)
        old, new = _raw_snapshot(original), _raw_snapshot(patched)
        with tempfile.TemporaryDirectory() as directory:
            dtb_path = Path(directory) / "patched.dtb"
            dts_path = Path(directory) / "patched.dts"
            dtb_path.write_bytes(patched_dtb_bytes)
            dts_path.write_text(DTC.decompile(dtb_path), encoding="utf-8")
            result["decompile_ok"] = True
            roundtrip = FDT.parse(DTC.compile(dts_path))
            result["compile_ok"] = True
        if (_raw_snapshot(roundtrip) != new or roundtrip.mem_reserve_map != patched.mem_reserve_map
                or roundtrip.boot_cpuid_phys != patched.boot_cpuid_phys):
            result["errors"].append("DTB roundtrip changed binary content")
        result["nodes_added"] = len(new.keys() - old.keys())
        result["nodes_removed"] = len(old.keys() - new.keys())
        if result["nodes_added"] or result["nodes_removed"]:
            result["errors"].append("Unexpected node additions or removals")
        if original.mem_reserve_map != patched.mem_reserve_map:
            result["memory_reservations_changed"] = True
            result["errors"].append("Memory reservations changed")
        if original.boot_cpuid_phys != patched.boot_cpuid_phys:
            result["errors"].append("Boot CPU ID changed")
        expected = {}
        for change in expected_changes or []:
            key = (change["node"], change["property"])
            if key in expected:
                raise ValueError(f"Duplicate recipe target: {key}")
            if key[0] not in old or key[1] not in old[key[0]]:
                raise ValueError(f"Missing original recipe target: {key}")
            expected[key] = _recipe_value(change["value"])
        actual = set()
        for path in sorted(old.keys() & new.keys()):
            for name in sorted(old[path].keys() | new[path].keys()):
                before, after = old[path].get(name), new[path].get(name)
                if before != after:
                    actual.add((path, name))
                    result["changed_properties"].append({
                        "path": path, "prop": name,
                        "diff_type": "added" if before is None else "removed" if after is None else "changed",
                        "old_raw": None if before is None else before.hex(),
                        "new_raw": None if after is None else after.hex(),
                    })
        if actual - expected.keys():
            result["errors"].append(f"Unexpected property changes: {sorted(actual - expected.keys())}")
        for (path, name), value in expected.items():
            if new.get(path, {}).get(name) != value:
                result["errors"].append(f"Incorrect requested value: {path}:{name}")
        if not expected:
            result["errors"].append("No expected changes provided")
        result["semantic_check_ok"] = not result["errors"]
    except Exception as exc:
        result["errors"].append(f"Validation error: {exc}")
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
    
    if report.get("errors"):
        raise ValueError("Cannot export: validation report contains errors")
    if report.get("sha256_original") != hashlib.sha256(original_path.read_bytes()).hexdigest() or report.get("sha256_patched") != hashlib.sha256(patched_dtb_bytes).hexdigest():
        raise ValueError("Cannot export: validation hashes do not match files")
    checked = validate_compiled_dtb(original_path, patched_dtb_bytes, report.get("expected_changes"))
    if not all(checked.get(k) for k in ("compile_ok", "decompile_ok", "semantic_check_ok")):
        raise ValueError("Cannot export: independent revalidation failed")
    report = checked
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
            raise ValueError("Recipe requires a node and property")
        _recipe_value(new_value)
        patched_dts = apply_property_change(patched_dts, node_path, prop_name, new_value)
        expected_changes.append({"node": node_path, "property": prop_name, "value": new_value})

    with tempfile.NamedTemporaryFile(mode="w", suffix=".dts", delete=False) as dts_tmp:
        dts_tmp.write(patched_dts)
        dts_path = Path(dts_tmp.name)

    try:
        patched_dtb = DTC.compile(dts_path)
        validate = validate_compiled_dtb(original_path, patched_dtb, expected_changes if expected_changes else None)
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
