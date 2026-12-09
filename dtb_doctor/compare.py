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


def _prop_value_repr(prop: Optional[FDTProperty]) -> Any:
    if prop is None:
        return None
    try:
        return prop.as_strings()
    except Exception:
        try:
            return prop.as_u32_list()
        except Exception:
            return prop.value.hex()


def _node_signature(node: FDTNode) -> str:
    # Signature for reorder detection
    comps = node.get_strings("compatible")
    if comps:
        return "|".join(comps)
    ph = node.get_u32("phandle")
    if ph is not None:
        return f"phandle={ph}"
    return node.name


def compare_fdt(a: FDT, b: FDT) -> ComparisonResult:
    result = ComparisonResult(
        added_nodes=[],
        removed_nodes=[],
        changed_properties=[],
    )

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
                # Both exist - compare semantically
                val_a = _prop_value_repr(prop_a)
                val_b = _prop_value_repr(prop_b)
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
