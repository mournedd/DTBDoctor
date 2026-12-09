"""Semantic device tree comparison engine."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Optional

from .dtb import FDT, FDTNode, FDTProperty


@dataclass
class PropertyDiff:
    node_path: str
    prop_name: str
    old_val: Any
    new_val: Any
    diff_type: str  # "added", "removed", "changed"


@dataclass
class NodeDiff:
    node_path: str
    diff_type: str  # "added", "removed"
    old_props: dict[str, Any] = field(default_factory=dict)
    new_props: dict[str, Any] = field(default_factory=dict)


@dataclass
class ComparisonResult:
    added_nodes: list[NodeDiff]
    removed_nodes: list[NodeDiff]
    changed_properties: list[PropertyDiff]
    subsystem_summary: dict[str, list[str]] = field(default_factory=dict)
    memory_reservations_a: list[tuple[int, int]] = field(default_factory=list)
    memory_reservations_b: list[tuple[int, int]] = field(default_factory=list)
    memory_reservation_changed: bool = False


def _prop_value_repr(prop: Optional[FDTProperty]) -> Any:
    """Convert property value to comparable representation.
    
    Tries to detect the actual property type rather than defaulting to strings.
    """
    if prop is None:
        return None
    
    val = prop.value
    if not val:
        return []
    
    # Check if it's a string (null-terminated, printable)
    if b'\x00' in val or (len(val) > 0 and all(32 <= b < 127 or b in (9, 10, 13) for b in val)):
        try:
            return prop.as_strings()
        except Exception:
            pass
    
    # Check if it's u32 array (length multiple of 4, big-endian)
    if len(val) % 4 == 0 and len(val) >= 4:
        try:
            return prop.as_u32_list()
        except Exception:
            pass
    
    # Check if it's u64 array
    if len(val) % 8 == 0 and len(val) >= 8:
        try:
            return prop.as_u64_list()
        except Exception:
            pass
    
    # Default to hex representation for binary data
    return val.hex()


def _node_signature(node: FDTNode) -> str:
    # Signature for reorder detection
    comps = node.get_strings("compatible")
    if comps:
        return "|".join(comps)
    ph = node.get_u32("phandle")
    if ph is not None:
        return f"phandle={ph}"
    return node.name


def _normalize_phandle_value(prop: FDTProperty, phandle_map_a: dict[int, FDTNode], phandle_map_b: dict[int, FDTNode]) -> Any:
    """Normalize phandle references to node paths for comparison."""
    val = prop.value
    if len(val) % 4 != 0:
        return _prop_value_repr(prop)
    
    try:
        u32s = prop.as_u32_list()
    except Exception:
        return _prop_value_repr(prop)
    
    # Check if any u32 values are phandle references
    normalized = []
    for u32 in u32s:
        if u32 in phandle_map_a or u32 in phandle_map_b:
            # This is a phandle reference - normalize to node path
            node = phandle_map_a.get(u32) or phandle_map_b.get(u32)
            if node:
                normalized.append(f"<phandle:{node.path()}>")
            else:
                normalized.append(u32)
        else:
            normalized.append(u32)
    
    return normalized


def compare_fdt(a: FDT, b: FDT) -> ComparisonResult:
    result = ComparisonResult(
        added_nodes=[],
        removed_nodes=[],
        changed_properties=[],
    )

    # Resolve phandles for normalization
    phandles_a = a.resolve_phandles()
    phandles_b = b.resolve_phandles()

    # Compare memory reservations
    result.memory_reservations_a = list(a.mem_reserve_map)
    result.memory_reservations_b = list(b.mem_reserve_map)
    if set(a.mem_reserve_map) != set(b.mem_reserve_map):
        result.memory_reservation_changed = True

    nodes_a = {path: node for path, node in a.root.walk()}
    nodes_b = {path: node for path, node in b.root.walk()}

    all_paths = set(nodes_a.keys()) | set(nodes_b.keys())

    for path in all_paths:
        node_a = nodes_a.get(path)
        node_b = nodes_b.get(path)
        if node_a is None and node_b is not None:
            result.added_nodes.append(NodeDiff(
                node_path=path,
                diff_type="added",
                new_props={k: _prop_value_repr(v) for k, v in node_b.properties.items()},
            ))
            continue
        if node_a is not None and node_b is None:
            result.removed_nodes.append(NodeDiff(
                node_path=path,
                diff_type="removed",
                old_props={k: _prop_value_repr(v) for k, v in node_a.properties.items()},
            ))
            continue

        # Both exist: compare properties
        props_a = set(node_a.properties.keys())
        props_b = set(node_b.properties.keys())
        for pname in props_a | props_b:
            prop_a = node_a.properties.get(pname)
            prop_b = node_b.properties.get(pname)
            if prop_a is None and prop_b is not None:
                result.changed_properties.append(PropertyDiff(
                    node_path=path,
                    prop_name=pname,
                    old_val=None,
                    new_val=_prop_value_repr(prop_b),
                    diff_type="added",
                ))
            elif prop_a is not None and prop_b is None:
                result.changed_properties.append(PropertyDiff(
                    node_path=path,
                    prop_name=pname,
                    old_val=_prop_value_repr(prop_a),
                    new_val=None,
                    diff_type="removed",
                ))
            else:
                # Both exist - compare semantically with phandle normalization
                val_a = _normalize_phandle_value(prop_a, phandles_a, phandles_b)
                val_b = _normalize_phandle_value(prop_b, phandles_a, phandles_b)
                if val_a != val_b:
                    result.changed_properties.append(PropertyDiff(
                        node_path=path,
                        prop_name=pname,
                        old_val=val_a,
                        new_val=val_b,
                        diff_type="changed",
                    ))

    result.subsystem_summary = _summarize(result)
    return result


def _summarize(result: ComparisonResult) -> dict[str, list[str]]:
    summary: dict[str, list[str]] = {}
    for diff in result.changed_properties + result.added_nodes + result.removed_nodes:
        path = diff.node_path
        subsystem = _classify_subsystem(path)
        summary.setdefault(subsystem, []).append(f"{path}: {getattr(diff, 'prop_name', diff.diff_type)}")
    return summary


def _classify_subsystem(path: str) -> str:
    low = path.lower()
    if "panel" in low or "display" in low or "dsi" in low or "lcd" in low or "backlight" in low:
        return "display"
    if "sound" in low or "audio" in low or "codec" in low or "i2s" in low or "spdif" in low:
        return "audio"
    if "usb" in low or "dwc3" in low or "ehci" in low or "otg" in low or "udc" in low:
        return "usb"
    if "mmc" in low or "sdio" in low or "sdhci" in low or "emmc" in low:
        return "storage"
    if "regulator" in low or "power" in low or "battery" in low or "charger" in low:
        return "power"
    if "gpio" in low or "pinctrl" in low or "button" in low or "joypad" in low or "adc" in low or "joystick" in low:
        return "controls"
    if "wifi" in low or "bluetooth" in low or "wireless" in low or "sdio" in low:
        return "wireless"
    if "cpu" in low or "thermal" in low or "cooling" in low:
        return "cpu/thermal"
    if "reserved-memory" in low:
        return "memory"
    return "other"


def compare_dtb_files(path_a: str, path_b: str) -> ComparisonResult:
    a = FDT.from_file(path_a)
    b = FDT.from_file(path_b)
    return compare_fdt(a, b)
