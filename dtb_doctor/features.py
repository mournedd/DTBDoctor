"""Hardware feature extraction from parsed device trees."""
from __future__ import annotations

import hashlib
import re
from typing import Any, Optional

from .dtb import FDT, FDTNode


def extract_panel_init(node: FDTNode) -> Optional[str]:
    """Extract panel init sequence as a deterministic hashable string.
    
    Matches OpenDTBVault panel fingerprint format: len{bytes}:{12 hex chars}
    Uses MD5 truncated to 12 characters to match upstream vault.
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
    # Use MD5 truncated to 12 hex chars to match OpenDTBVault format
    h = hashlib.md5(val).hexdigest()[:12]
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


def panel_nodes(fdt: FDT) -> list[FDTNode]:
    """Select actual panel endpoints instead of DSI host controllers."""
    return [node for _, node in fdt.root.walk()
            if node.name.split("@")[0] in ("panel", "lcd-panel")
            or any("panel" in c.lower() for c in (node.get_strings("compatible") or []))
            or any(p in node.properties for p in ("panel-init-sequence", "init-sequence", "dsi,initial-command"))]


def panel_timings(panel: FDTNode) -> list[FDTNode]:
    """Support panel-timing and nested display-timings modes."""
    result = []
    for child in panel.children.values():
        name = child.name.split("@")[0]
        if name == "display-timings":
            modes = list(child.children.values())
            native = child.get_u32("native-mode")
            if native is not None:
                modes.sort(key=lambda m: m.get_u32("phandle") != native and m.get_u32("linux,phandle") != native)
            result.extend(modes)
        elif name == "panel-timing":
            result.append(child)
    return result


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
    for c in reversed(fdt.compatible_list()):
        match = re.fullmatch(r"rockchip,(rk\d+[a-z]*|px\d+)", c)
        if match:
            feats["soc"] = match.group(1)
            break

    # Panels
    panels = panel_nodes(fdt)
    if panels:
        p = next((n for n in panels if n.get_string("status") != "disabled" and extract_panel_init(n)), next((n for n in panels if n.get_string("status") != "disabled"), panels[0]))
        comps = p.get_strings("compatible")
        if comps:
            feats["panel_compatible"] = " ".join(comps)
        pi = extract_panel_init(p)
        if pi:
            feats["panel_init"] = pi
        # Resolution from timing node
        for timing in panel_timings(p):
            hres = timing.get_u32_list("hactive")
            vres = timing.get_u32_list("vactive")
            if hres and vres and len(hres) in (1, 3) and len(vres) in (1, 3):
                h, v = hres[len(hres)//2], vres[len(vres)//2]
                if h and v:
                    feats["resolution"] = f"{h}x{v}"
                    break

    # PMIC
    for _path, node in fdt.root.walk():
        comps = node.get_strings("compatible")
        if comps:
            for c in comps:
                if re.fullmatch(r"rockchip,rk(?:805|806|808|809|816|817|818)", c):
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
            usb_set.update(c for c in comps if any(token in c.lower()
                           for token in ("usb", "dwc2", "dwc3", "ehci", "ohci", "xhci")))
    feats["usb_compatibles"] = sorted(usb_set)

    # Regulators
    feats["regulator_count"] = len(fdt.get_regulator_nodes())

    # Count declared GPIO controllers, not keys (which are GPIO consumers).
    feats["gpio_count"] = len(fdt.get_gpio_nodes())
    feats["gpio_key_count"] = sum(len(node.children) for _, node in fdt.root.walk()
                                  if "gpio-keys" in (node.get_strings("compatible") or []))

    return feats
