"""Hardware feature extraction from parsed device trees."""
from __future__ import annotations

import hashlib
from typing import Any, Optional

from .dtb import FDT, FDTNode


def extract_panel_init(node: FDTNode) -> Optional[str]:
    """Extract panel init sequence as a deterministic hashable string.
    
    Matches OpenDTBVault panel fingerprint format: len{bytes}:{12 hex chars}
    Uses SHA256 truncated to 12 characters for compatibility.
    """
    # Look for init-sequence or panel-init-sequence property
    p = node.properties.get("init-sequence")
    if p is None:
        p = node.properties.get("panel-init-sequence")
    if p is None:
        p = node.properties.get("dsi,initial-command")
    if p is None:
        return None
    val = p.value
    if not val:
        return None
    # Use SHA256 truncated to 12 hex chars to match OpenDTBVault format
    h = hashlib.sha256(val).hexdigest()[:12]
    return f"len{len(val)}:{h}"


def extract_gpio_info(node: FDTNode) -> dict[str, Any]:
    """Extract GPIO property info from a node."""
    info: dict[str, Any] = {}
    for name, prop in node.properties.items():
        if "gpio" in name.lower():
            try:
                u32s = prop.as_u32_list()
                info[name] = u32s
            except Exception:
                info[name] = prop.as_bytestring()
    return info


def extract_features(fdt: FDT) -> dict[str, Any]:
    """Extract hardware features from a parsed DTB."""
    feats: dict[str, Any] = {
        "compatible": " ".join(fdt.compatible_list()),
        "model": fdt.model() or "",
        "soc": "",
        "panel_compatible": "",
        "panel_init": "",
        "resolution": "",
        "pmic": "",
        "joypad_compatible": "",
        "wifi_chip": "",
        "audio_codecs": [],
        "usb_compatibles": [],
        "regulator_count": 0,
        "gpio_count": 0,
        "phandle_count": len(fdt.resolve_phandles()),
        "node_count": 0,
    }

    # Count nodes
    feats["node_count"] = len(fdt.get_all_nodes())

    # SoC from root compatible or chosen cpu
    for c in fdt.compatible_list():
        if c.startswith("rockchip,"):
            parts = c.split(",")
            if len(parts) >= 2 and parts[1].startswith("rk"):
                feats["soc"] = parts[1]
                break

    # Panels
    panels = fdt.get_panels()
    if panels:
        p = panels[0]
        comps = p.get_strings("compatible")
        if comps:
            feats["panel_compatible"] = " ".join(comps)
        pi = extract_panel_init(p)
        if pi:
            feats["panel_init"] = pi
        # Resolution from timing node
        for timing in p.children.values():
            if "timing" in timing.name:
                hres = timing.get_u32("hactive")
                vres = timing.get_u32("vactive")
                if hres and vres:
                    feats["resolution"] = f"{hres}x{vres}"
                break

    # PMIC
    for _path, node in fdt.root.walk():
        comps = node.get_strings("compatible")
        if comps:
            for c in comps:
                if c.startswith("rockchip,rk") and ("817" in c or "809" in c or "805" in c):
                    feats["pmic"] = c.split(",")[-1]
                    break

    # Joypad
    for _path, node in fdt.root.walk():
        comps = node.get_strings("compatible")
        if comps:
            for c in comps:
                if "joypad" in c.lower():
                    feats["joypad_compatible"] = c
                    break

    # WiFi
    for _path, node in fdt.root.walk():
        comps = node.get_strings("compatible")
        if comps:
            for c in comps:
                if "sdio" in c.lower() or "bcmsdh" in c.lower() or "brcmfmac" in c.lower() or "ap6" in c.lower():
                    if "wifi" not in feats or not feats["wifi_chip"]:
                        feats["wifi_chip"] = c
                    break

    # Audio codecs
    audio_nodes = fdt.get_audio_nodes()
    codecs: set[str] = set()
    for node in audio_nodes:
        comps = node.get_strings("compatible")
        if comps:
            for c in comps:
                if any(x in c.lower() for x in ("codec", "es8156", "es7243", "rk817", "rk809")):
                    codecs.add(c)
    feats["audio_codecs"] = sorted(codecs)

    # USB compatibles
    usb_nodes = fdt.get_usb_nodes()
    usb_set: set[str] = set()
    for node in usb_nodes:
        comps = node.get_strings("compatible")
        if comps:
            usb_set.update(comps)
    feats["usb_compatibles"] = sorted(usb_set)

    # Regulators
    feats["regulator_count"] = len(fdt.get_regulator_nodes())

    # GPIO count (approximation by gpio-key nodes)
    gpio_keys = fdt.root.find("gpio-keys")
    if gpio_keys:
        feats["gpio_count"] = len(gpio_keys[0].children)
    else:
        feats["gpio_count"] = 0

    return feats
