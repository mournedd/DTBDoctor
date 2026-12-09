"""Deterministic diagnostic engine for device tree hardware problems."""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

from .compare import compare_fdt
from .db import Database
from .dtb import FDT, FDTNode
from .features import extract_features
from .vault import DEFAULT_VAULT_PATH, find_file_in_vault


@dataclass
class DiagnosticFinding:
    severity: str  # critical, warning, info
    confidence: str  # high, medium, low
    category: str  # audio, display, usb, controls, power, storage
    affected_node: str
    affected_property: str
    current_value: Any
    reference_value: Any
    source: str
    explanation: str
    suggestion: str
    fix_risk: str
    finding_type: str  # structural_error, reference_mismatch, suspected_runtime


def _fmt(val: Any) -> str:
    if val is None:
        return "<missing>"
    if isinstance(val, list):
        return ", ".join(str(v) for v in val)
    return str(val)


class DiagnosticEngine:
    def __init__(self, fdt: FDT, reference_fdt: Optional[FDT] = None):
        self.fdt = fdt
        self.reference = reference_fdt
        self.findings: list[DiagnosticFinding] = []
        self._phandles = fdt.resolve_phandles()

    def _node(self, path: str) -> Optional[FDTNode]:
        nodes = self.fdt.root.find(path)
        return nodes[0] if nodes else None

    def _ref_node(self, path: str) -> Optional[FDTNode]:
        if self.reference is None:
            return None
        nodes = self.reference.root.find(path)
        return nodes[0] if nodes else None

    def _add(self, category: str, node_path: str, prop: str, current: Any, ref: Any, explanation: str, suggestion: str, severity: str = "warning", confidence: str = "medium", risk: str = "low"):
        self.findings.append(DiagnosticFinding(
            severity=severity,
            confidence=confidence,
            category=category,
            affected_node=node_path,
            affected_property=prop,
            current_value=_fmt(current),
            reference_value=_fmt(ref),
            source="reference_comparison" if self.reference else "heuristic",
            explanation=explanation,
            suggestion=suggestion,
            fix_risk=risk,
            finding_type="reference_mismatch" if self.reference else "suspected_runtime",
        ))

    def diagnose_audio(self):
        sound = self._node("sound")
        if sound is None:
            # Search for any node with audio/sound/codec compatible
            for _path, node in self.fdt.root.walk():
                comps = node.get_strings("compatible")
                if comps:
                    for c in comps:
                        if "audio" in c.lower() or "sound" in c.lower() or "simple-audio-card" in c.lower():
                            sound = node
                            break
                if sound:
                    break
        if sound is None:
            # Also check for rk817-sound or rk809-sound style nodes
            for _path, node in self.fdt.root.walk():
                if "sound" in node.name.lower():
                    sound = node
                    break
        if sound is None:
            self._add("audio", "/", "sound node", "missing", "present",
                      "No sound node found. Audio will not work.",
                      "Add a sound node with compatible = 'simple-audio-card' or platform-specific codec binding.",
                      severity="critical", confidence="high", risk="medium")
            return
        compat = sound.get_strings("compatible")
        if compat and "simple-audio-card" in compat:
            links = [n for n in sound.children.values() if "dai-link" in n.name]
            if not links:
                self._add("audio", sound.path(), "dai-link children", "missing", "present",
                          "simple-audio-card requires dai-link subnodes.",
                          "Add dai-link subnodes defining CPU and CODEC DAI endpoints.",
                          severity="warning", confidence="high")
        hp = self._node("headphone")
        if hp is None:
            hp = self._node("rk-headphone")
        if hp:
            hp_invert = hp.get_u32("hp-det-invert")
            if hp_invert == 1:
                self._add("audio", hp.path(), "hp-det-invert", "1", "0",
                          "Headphone detection is inverted. May cause false detection.",
                          "Verify physical jack wiring. If headphones are detected when unplugged, set hp-det-invert = <0>.",
                          severity="warning", confidence="medium")
        for _path, node in self.fdt.root.walk():
            if node.name == "sound" or node.name.startswith("audio"):
                status = node.get_string("status")
                if status == "disabled":
                    self._add("audio", node.path(), "status", "disabled", "okay",
                              "Audio node is disabled.",
                              "Remove status = 'disabled' or set to 'okay'.",
                              severity="critical", confidence="high", risk="low")
        codecs = self.fdt.get_audio_nodes()
        for codec in codecs:
            if codec.get_prop("clocks") is None and codec.get_prop("clock-names") is None and not codec.children:
                self._add("audio", codec.path(), "clocks", "missing", "present",
                          f"Codec {codec.name} may need clocks for operation.",
                          "Review binding documentation and add required clocks.",
                          severity="warning", confidence="low")

    def diagnose_display(self):
        panels = self.fdt.get_panels()
        if not panels:
            self._add("display", "/", "panel nodes", "missing", "present",
                      "No display panel node found. Screen will be black.",
                      "Add a panel node under dsi or display controller with correct compatible and timing properties.",
                      severity="critical", confidence="high")
            return
        for panel in panels:
            # Skip DSI controllers that contain actual panel children
            if "dsi" in panel.name.lower() and any("panel" in c.name.lower() for c in panel.children.values()):
                continue
            status = panel.get_string("status")
            if status == "disabled":
                self._add("display", panel.path(), "status", "disabled", "okay",
                          "Panel node is disabled.",
                          "Enable panel by setting status = 'okay' or removing the property.",
                          severity="critical", confidence="high", risk="low")
            timing_found = False
            for child in panel.children.values():
                if "timing" in child.name:
                    timing_found = True
                    hactive = child.get_u32("hactive")
                    vactive = child.get_u32("vactive")
                    if not hactive or not vactive:
                        self._add("display", child.path(), "hactive/vactive", "missing", "present",
                                  "Display timing missing active resolution.",
                                  "Add hactive and vactive to timing subnode.",
                                  severity="warning", confidence="high")
            if not timing_found:
                self._add("display", panel.path(), "display-timings", "missing", "present",
                          "No display-timings child node found.",
                          "Add display-timings subnode with at least one timing entry.",
                          severity="warning", confidence="high")
            dsi_lanes = panel.get_u32("dsi,lanes")
            if dsi_lanes is None:
                dsi_lanes = panel.get_u32("lanes")
            if dsi_lanes is not None and dsi_lanes not in (1, 2, 3, 4):
                self._add("display", panel.path(), "dsi,lanes", dsi_lanes, "1-4",
                          f"Unusual DSI lane count: {dsi_lanes}.",
                          "Verify panel datasheet for correct lane configuration.",
                          severity="warning", confidence="medium")

    def diagnose_usb(self):
        usb_nodes = self.fdt.get_usb_nodes()
        if not usb_nodes:
            self._add("usb", "/", "usb controllers", "missing", "present",
                      "No USB controller nodes found.",
                      "Add DWC3 or EHCI/OHCI nodes with correct compatible and PHY settings.",
                      severity="warning", confidence="medium")
            return
        for node in usb_nodes:
            status = node.get_string("status")
            if status == "disabled":
                self._add("usb", node.path(), "status", "disabled", "okay",
                          f"USB controller {node.name} is disabled.",
                          "Enable controller if USB is needed.",
                          severity="warning", confidence="high", risk="low")
            dr_mode = node.get_string("dr-mode")
            if dr_mode is not None and dr_mode not in ("host", "peripheral", "otg"):
                self._add("usb", node.path(), "dr-mode", dr_mode, "host/peripheral/otg",
                          f"Invalid dr-mode value: {dr_mode}.",
                          "Set dr-mode to host, peripheral, or otg.",
                          severity="warning", confidence="high")
            phys = node.get_prop("phys")
            if phys is None:
                self._add("usb", node.path(), "phys", "missing", "present",
                          "Missing phys property. USB PHY may not initialise.",
                          "Add phys reference to USB PHY node.",
                          severity="warning", confidence="medium")

    def diagnose_controls(self):
        gpio_keys = self.fdt.root.find("gpio-keys")
        if not gpio_keys:
            self._add("controls", "/", "gpio-keys", "missing", "present",
                      "No gpio-keys node found. Buttons may not work.",
                      "Add gpio-keys node with subnodes for each physical button.",
                      severity="warning", confidence="medium")
        else:
            for key_node in gpio_keys[0].children.values():
                label = key_node.get_string("label")
                gpios = key_node.get_u32_list("gpios")
                if gpios is None:
                    self._add("controls", key_node.path(), "gpios", "missing", "present",
                              f"Button {label or key_node.name} missing gpios property.",
                              "Add gpios property with phandle, pin, and flags.",
                              severity="warning", confidence="high")
        joypad = self.fdt.root.find_by_compatible("odroidgo3-joypad")
        if not joypad:
            joypad = self.fdt.root.find_by_compatible("odroidgo2-joypad")
        if not joypad:
            adc = self.fdt.root.find_by_compatible("adc-joystick")
            if not adc:
                self._add("controls", "/", "joypad", "missing", "present",
                          "No joypad or ADC joystick node found.",
                          "Add joypad compatible node for handheld controls.",
                          severity="warning", confidence="low")

    def diagnose_power(self):
        regulators = self.fdt.get_regulator_nodes()
        if not regulators:
            self._add("power", "/", "regulators", "missing", "present",
                      "No regulator nodes found. Power domains may not be configured.",
                      "Add regulator nodes for CPU, GPU, and peripheral supplies.",
                      severity="warning", confidence="low")
        battery = self.fdt.root.find_by_compatible("rk817-battery")
        if not battery:
            battery = self.fdt.root.find_by_compatible("rk809-battery")
        if not battery:
            battery = self.fdt.root.find("battery")
        if battery:
            status = battery[0].get_string("status") if battery else None
            if status == "disabled":
                self._add("power", battery[0].path(), "status", "disabled", "okay",
                          "Battery monitoring is disabled.",
                          "Enable battery node if fuel gauge is wired.",
                          severity="warning", confidence="medium", risk="low")
        charger = self.fdt.root.find("charger")
        if charger:
            charge_voltage = charger[0].get_u32("charge-voltage")
            if charge_voltage is not None and charge_voltage > 4500000:
                self._add("power", charger[0].path(), "charge-voltage", charge_voltage, "<= 4500000",
                          f"Charge voltage {charge_voltage} uV exceeds typical safe limits.",
                          "Verify against cell specifications. Do not exceed battery rating.",
                          severity="critical", confidence="high", risk="high")

    def diagnose_storage(self):
        for _path, node in self.fdt.root.walk():
            if "mmc" in node.name or "sdhci" in node.name:
                status = node.get_string("status")
                if status == "disabled":
                    self._add("storage", node.path(), "status", "disabled", "okay",
                              f"Storage controller {node.name} is disabled.",
                              "Enable if SD/eMMC is required.",
                              severity="warning", confidence="medium", risk="low")
                bus_width = node.get_u32("bus-width")
                if bus_width is not None and bus_width not in (1, 4, 8):
                    self._add("storage", node.path(), "bus-width", bus_width, "1/4/8",
                              f"Unexpected bus-width {bus_width}.",
                              "Set bus-width to 1, 4, or 8 according to hardware.",
                              severity="warning", confidence="high")

    def compare_with_reference(self):
        if self.reference is None:
            return
        diffs = compare_fdt(self.reference, self.fdt)
        for pdiff in diffs.changed_properties:
            if pdiff.diff_type == "changed":
                sev = "info"
                conf = "medium"
                if pdiff.prop_name in ("status", "gpios", "reg", "phandle", "clocks"):
                    sev = "warning"
                cat = _cat_from_path(pdiff.node_path)
                self._add(cat, pdiff.node_path, pdiff.prop_name, pdiff.old_val, pdiff.new_val,
                          f"Property differs from reference: {pdiff.prop_name}",
                          "Review if this change is intentional for the target hardware variant.",
                          severity=sev, confidence=conf)

    def run_all(self) -> list[DiagnosticFinding]:
        self.diagnose_audio()
        self.diagnose_display()
        self.diagnose_usb()
        self.diagnose_controls()
        self.diagnose_power()
        self.diagnose_storage()
        self.compare_with_reference()
        severity_order = {"critical": 0, "warning": 1, "info": 2}
        self.findings.sort(key=lambda f: severity_order.get(f.severity, 3))
        return self.findings


def _cat_from_path(path: str) -> str:
    low = path.lower()
    if "panel" in low or "display" in low or "dsi" in low or "lcd" in low or "backlight" in low:
        return "display"
    if "sound" in low or "audio" in low or "codec" in low:
        return "audio"
    if "usb" in low or "dwc3" in low or "otg" in low:
        return "usb"
    if "mmc" in low or "sdio" in low or "sdhci" in low:
        return "storage"
    if "regulator" in low or "power" in low or "battery" in low:
        return "power"
    if "gpio" in low or "pinctrl" in low or "button" in low or "joypad" in low or "adc" in low:
        return "controls"
    if "wifi" in low or "bluetooth" in low:
        return "wireless"
    if "cpu" in low or "thermal" in low:
        return "cpu/thermal"
    return "other"
