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


_PROVIDER_CELLS = {
    "clocks": "#clock-cells", "assigned-clocks": "#clock-cells",
    "assigned-clock-parents": "#clock-cells", "resets": "#reset-cells",
    "phys": "#phy-cells", "power-domains": "#power-domain-cells",
    "dmas": "#dma-cells", "iommus": "#iommu-cells",
    "pwms": "#pwm-cells", "sound-dai": "#sound-dai-cells",
    "interrupts-extended": "#interrupt-cells", "io-channels": "#io-channel-cells",
    "mboxes": "#mbox-cells", "interconnects": "#interconnect-cells",
    "cooling-device": "#cooling-cells", "thermal-sensors": "#thermal-sensor-cells",
    "nvmem-cells": None, "memory-region": None, "cpu-idle-states": None,
    "operating-points-v2": None,
}
_SINGLE_REFERENCE = {"interrupt-parent", "remote-endpoint", "backlight", "rockchip,grf",
                     "rockchip,pmugrf", "rockchip,pmu", "rockchip,boost", "native-mode",
                     "extcon", "next-level-cache"}


def _gpio_property(name):
    return name in ("gpios", "gpio") or name.endswith(("-gpios", "-gpio"))


def _is_phandle_property(name: str) -> bool:
    return (name in _PROVIDER_CELLS or name in _SINGLE_REFERENCE or _gpio_property(name)
            or name.endswith(("-phandle", "-supply"))
            or (name.startswith("pinctrl-") and name[8:].isdigit())
            or name == "rockchip,pins")


def _normalize_phandle_value(prop: FDTProperty, phandle_map: dict[int, FDTNode], fdt: Optional[FDT] = None) -> Any:
    """Resolve only known binding positions, preserving all numeric arguments."""
    raw = _prop_value_repr(prop, compare_raw=True)
    if not _is_phandle_property(prop.name) or not prop.value or len(prop.value) % 4:
        return raw
    cells = prop.as_u32_list()
    name = prop.name
    if name == "rockchip,pins":
        if len(cells) % 4:
            return raw
        result = []
        for i in range(0, len(cells), 4):
            provider = phandle_map.get(cells[i + 3])
            if provider is None:
                return raw
            result.extend(cells[i:i+3] + [f"<phandle:{provider.path()}>"])
        return result
    if name in _SINGLE_REFERENCE or name.endswith(("-phandle", "-supply")):
        if len(cells) == 1 and cells[0] in phandle_map:
            return [f"<phandle:{phandle_map[cells[0]].path()}>"]
        return raw
    arg_name = "#gpio-cells" if _gpio_property(name) else _PROVIDER_CELLS.get(name)
    result = []
    i = 0
    while i < len(cells):
        value = cells[i]
        # A zero entry represents an empty slot in some specifier lists.
        if value == 0 and (name == "assigned-clock-parents" or _gpio_property(name)):
            result.append(0)
            i += 1
            continue
        provider = phandle_map.get(value)
        if provider is None:
            return raw
        count = provider.get_u32(arg_name) if arg_name else 0
        if count is None or count > len(cells) - i - 1:
            return raw
        result.append(f"<phandle:{provider.path()}>")
        result.extend(cells[i+1:i+1+count])
        i += count + 1
    return result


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

    for path in sorted(all_paths):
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
        for pname in sorted(props_a | props_b):
            if pname in ("phandle", "linux,phandle"):
                continue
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
                            old_val=norm_a,
                            new_val=norm_b,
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
