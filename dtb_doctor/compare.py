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


def _prop_value_repr(prop: Optional[FDTProperty], compare_raw: bool = False) -> Any:
    """Convert property value to comparable representation.
    
    By default, compares raw bytes to avoid misinterpretation.
    For display purposes, can decode to strings/numbers.
    
    Args:
        prop: The property to convert
        compare_raw: If True, always use raw hex for comparison (default: True)
    """
    if prop is None:
        return None
    
    val = prop.value
    if not val:
        return ""
    
    # For comparison, always use raw bytes as hex
    # This prevents misinterpreting binary data as strings or numbers
    if compare_raw:
        return val.hex()
    
    # For display, try to decode meaningfully
    # Check if it's a null-terminated string
    if b'\x00' in val:
        try:
            return prop.as_strings()
        except Exception:
            pass
    
    # Check if all printable (for short values)
    if len(val) > 0 and all(32 <= b < 127 or b in (9, 10, 13) for b in val):
        try:
            return prop.as_string()
        except Exception:
            pass
    
    # Default to hex for binary data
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


def _is_phandle_property(prop_name: str) -> bool:
    """Check if a property name is known to contain phandle references.
    
    Based on device tree binding conventions.
    Only properties explicitly known to contain phandles are normalized.
    """
    # Explicit phandle properties
    if prop_name in ("phandle", "linux,phandle"):
        return True
    # Properties ending in -phandle (e.g., "sound-dai-phandle")
    if prop_name.endswith("-phandle"):
        return True
    # Properties ending in -supply (regulator phandles)
    if prop_name.endswith("-supply"):
        return True
    # Specific known phandle properties
    if prop_name in ("interrupt-parent", "sound-dai"):
        return True
    # GPIO properties have specific cell counts - handle separately
    if prop_name in ("gpios", "gpio") or prop_name.endswith(("-gpios", "-gpio")):
        return True
    return False


def _get_gpio_cells(fdt: FDT, phandle_val: int) -> int:
    """Get #gpio-cells value for a GPIO controller.
    
    Returns the number of argument cells following the phandle.
    Default is 2 if not specified.
    """
    node = fdt.resolve_phandles().get(phandle_val)
    if node:
        cells = node.get_u32("#gpio-cells")
        if cells is not None:
            return cells
    return 2  # Default


def _normalize_phandle_value(prop: FDTProperty, phandle_map: dict[int, FDTNode], fdt: Optional[FDT] = None) -> Any:
    """Normalize phandle references to node paths for comparison.
    
    Uses binding-defined argument counts to identify phandle cells.
    Only normalizes properties known to contain phandle references.
    Preserves ordinary numeric values and raw binary data.
    
    Args:
        prop: The property to normalize
        phandle_map: Phandle lookup for the DTB this property came from
        fdt: The FDT for reading #gpio-cells (optional)
    """
    # Only normalize known phandle-containing properties
    if not _is_phandle_property(prop.name):
        return _prop_value_repr(prop, compare_raw=True)
    
    val = prop.value
    if len(val) % 4 != 0:
        return _prop_value_repr(prop, compare_raw=True)
    
    try:
        u32s = prop.as_u32_list()
    except Exception:
        return _prop_value_repr(prop, compare_raw=True)
    
    # Normalize phandle references based on property type
    normalized = []
    
    if prop.name in ("gpios", "gpio") or prop.name.endswith(("-gpios", "-gpio")):
        # GPIO properties: <&phandle pin [flags]> - preserve all cells
        # Get cell count from referenced controller
        i = 0
        while i < len(u32s):
            phandle_val = u32s[i]
            # Look up in the provided phandle map
            node = phandle_map.get(phandle_val)
            
            if node:
                # This is a phandle reference
                # Get cell count from the controller
                gpio_cells = node.get_u32("#gpio-cells")
                if gpio_cells is None or gpio_cells > len(u32s) - i - 1:
                    return _prop_value_repr(prop, compare_raw=True)
                # Preserve phandle as normalized path + all argument cells
                normalized.append(f"<phandle:{node.path()}>")
                # Add the argument cells (pin number, flags, etc.)
                for j in range(1, gpio_cells + 1):
                    if i + j < len(u32s):
                        normalized.append(u32s[i + j])
                i += 1 + gpio_cells
            else:
                # Not a phandle reference - keep as numeric value
                normalized.append(phandle_val)
                i += 1
        return normalized
    
    # A single reference has no argument cells. Sound DAI specifiers
    # have a provider-defined argument count; preserve those arguments.
    if prop.name == "sound-dai":
        i = 0
        while i < len(u32s):
            node = phandle_map.get(u32s[i])
            if node is None:
                return _prop_value_repr(prop, compare_raw=True)
            cells = node.get_u32("#sound-dai-cells")
            if cells is None or cells > len(u32s) - i - 1:
                return _prop_value_repr(prop, compare_raw=True)
            normalized.append(f"<phandle:{node.path()}>")
            normalized.extend(u32s[i + 1:i + 1 + cells])
            i += 1 + cells
        return normalized
    if len(u32s) == 1 and u32s[0] in phandle_map:
        return [f"<phandle:{phandle_map[u32s[0]].path()}>"]
    return _prop_value_repr(prop, compare_raw=True)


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
                    new_val=_prop_value_repr(prop_b, compare_raw=True),
                    diff_type="added",
                ))
            elif prop_a is not None and prop_b is None:
                result.changed_properties.append(PropertyDiff(
                    node_path=path,
                    prop_name=pname,
                    old_val=_prop_value_repr(prop_a, compare_raw=True),
                    new_val=None,
                    diff_type="removed",
                ))
            else:
                # Both exist - compare raw bytes first, then normalize phandles for display
                # Skip the 'phandle' property itself - it's just a node identifier, not content
                if pname == "phandle":
                    continue
                
                raw_a = _prop_value_repr(prop_a, compare_raw=True)
                raw_b = _prop_value_repr(prop_b, compare_raw=True)
                
                # For phandle-containing properties, always compare normalized values
                # This detects when the same phandle number points to different nodes
                if _is_phandle_property(pname):
                    norm_a = _normalize_phandle_value(prop_a, phandles_a, fdt=a)
                    norm_b = _normalize_phandle_value(prop_b, phandles_b, fdt=b)
                    
                    if norm_a != norm_b:
                        result.changed_properties.append(PropertyDiff(
                            node_path=path,
                            prop_name=pname,
                            old_val=raw_a,  # Store raw for verification
                            new_val=raw_b,
                            diff_type="changed",
                        ))
                elif raw_a != raw_b:
                    # For non-phandle properties, just compare raw bytes
                    result.changed_properties.append(PropertyDiff(
                        node_path=path,
                        prop_name=pname,
                        old_val=raw_a,
                        new_val=raw_b,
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
