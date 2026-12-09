"""Deterministic diagnostic engine for device tree hardware problems."""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

from .compare import compare_fdt
from .db import Database
from .dtb import FDT, FDTNode
from .features import panel_nodes, panel_timings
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

    def _add(self, category: str, node_path: str, prop: str, current: Any, ref: Any, explanation: str, suggestion: str, severity: str = "warning", confidence: str = "medium", risk: str = "medium", *, reference_mismatch: bool = False, finding_type: str = "suspected_runtime"):
        self.findings.append(DiagnosticFinding(
            severity=severity,
            confidence=confidence,
            category=category,
            affected_node=node_path,
            affected_property=prop,
            current_value=_fmt(current),
            reference_value=_fmt(ref) if reference_mismatch else "<missing>",
            source="reference_comparison" if reference_mismatch else "heuristic",
            explanation=explanation,
            suggestion=suggestion,
            fix_risk=risk,
            finding_type="reference_mismatch" if reference_mismatch else finding_type,
        ))

    def _disabled(self, category: str, node: FDTNode):
        self._add(category, node.path(), "status", "disabled", None,
                  "Node is disabled in this DTB. This may be intentional for this board.",
                  "Check board wiring and the relevant runtime symptom before changing status.",
                  severity="info", confidence="high", risk="medium",
                  finding_type="configuration_observation")

    def diagnose_audio(self):
        cards = [node for _, node in self.fdt.root.walk()
                 if "simple-audio-card" in (node.get_strings("compatible") or [])]
        for card in cards:
            if card.get_string("status") == "disabled":
                self._disabled("audio", card)
                continue
            links = [n for n in card.children.values()
                     if n.name.split("@")[0] == "simple-audio-card,dai-link"]
            if not links:
                links = [card]
            for link in links:
                names = {n.name.split("@")[0] for n in link.children.values()}
                if not (names & {"cpu", "simple-audio-card,cpu"}) or not (names & {"codec", "simple-audio-card,codec"}):
                    self._add("audio", link.path(), "DAI endpoints", "incomplete", None,
                              "Simple audio card has no complete CPU/codec endpoint pair.",
                              "Check the audio card binding and sound-dai references; do not invent endpoints.",
                              confidence="medium", risk="high")
        for _, node in self.fdt.root.walk():
            if node.get_u32("hp-det-invert") == 1:
                self._add("audio", node.path(), "hp-det-invert", 1, None,
                          "Headphone detection inversion is configured; this may match the wiring.",
                          "Check jack state with headphones plugged and unplugged.",
                          severity="info", confidence="high", finding_type="configuration_observation")

    def diagnose_display(self):
        for panel in panel_nodes(self.fdt):
            if panel.get_string("status") == "disabled":
                self._disabled("display", panel)
                continue
            for timing in panel_timings(panel):
                if not all(timing.get_u32_list(p) and all(timing.get_u32_list(p))
                           and len(timing.get_u32_list(p)) in (1, 3)
                           for p in ("hactive", "vactive")):
                    self._add("display", timing.path(), "hactive/vactive", "missing or malformed", None,
                              "Explicit panel timing has missing or invalid active dimensions.",
                              "Check the panel binding and known-good timings.",
                              confidence="high", risk="high")
            lanes = panel.get_u32("dsi,lanes")
            if lanes is None:
                lanes = panel.get_u32("lanes")
            if lanes is not None and lanes not in (1, 2, 3, 4):
                self._add("display", panel.path(), "dsi,lanes", lanes, None,
                          "DSI lane count is outside the usual 1–4 range.",
                          "Verify panel datasheet and controller binding.",
                          confidence="medium", risk="high")

    def diagnose_usb(self):
        # Restrict checks to known USB controller bindings, not PHYs/syscons.
        for _, node in self.fdt.root.walk():
            comps = node.get_strings("compatible") or []
            controller = any(c in ("snps,dwc2", "snps,dwc3", "generic-ehci", "generic-ohci",
                                   "usb-ehci", "usb-ohci", "rockchip,rk3326-usb",
                                   "rockchip,rk3399-dwc3")
                             or c.endswith(("-ehci", "-ohci", "-dwc2", "-dwc3")) for c in comps)
            if not controller:
                continue
            if node.get_string("status") == "disabled":
                self._disabled("usb", node)
                continue
            mode = node.get_string("dr-mode")
            if mode is not None and mode not in ("host", "peripheral", "otg"):
                self._add("usb", node.path(), "dr-mode", mode, None,
                          "USB controller has an invalid dr-mode value.",
                          "Verify the controller binding and intended USB role.",
                          confidence="high", risk="medium", finding_type="structural_error")
            if mode == "host" and any(c in ("snps,dwc2", "snps,dwc3") for c in comps):
                self._add("usb", node.path(), "dr-mode", mode, None,
                          "Dual-role controller is configured for host mode; gadget/RNDIS cannot use it in this role.",
                          "Identify the physical gadget-capable port and check UDC enumeration before changing the DTB.",
                          severity="info", confidence="high", risk="medium",
                          finding_type="configuration_observation")
            # phys is binding-dependent. Only check explicit references, not absence.
            # Unknown argument layouts must not be guessed.
            cells = node.get_u32_list("phys")
            if cells:
                i = 0
                while i < len(cells):
                    provider = self._phandles.get(cells[i])
                    if provider is None:
                        self._add("usb", node.path(), "phys", cells, None,
                                  "Explicit PHY reference does not resolve to a node.",
                                  "Check the PHY provider and binding against the original DTB.",
                                  confidence="high", risk="high", finding_type="structural_error")
                        break
                    count = provider.get_u32("#phy-cells")
                    if count is None or count > len(cells) - i - 1:
                        self._add("usb", node.path(), "phys", cells, None,
                                  "PHY reference has a missing or inconsistent provider argument count.",
                                  "Verify the provider #phy-cells and consumer specifier.",
                                  confidence="high", risk="high", finding_type="structural_error")
                        break
                    i += 1 + count

    def diagnose_controls(self):
        for _, keys in self.fdt.root.walk():
            if "gpio-keys" not in (keys.get_strings("compatible") or []):
                continue
            if keys.get_string("status") == "disabled":
                self._disabled("controls", keys)
                continue
            for key in keys.children.values():
                if key.get_prop("gpios") is None and key.get_prop("interrupts") is None and key.get_prop("interrupts-extended") is None:
                    self._add("controls", key.path(), "gpios/interrupts", "missing", None,
                              "Explicit GPIO key has neither GPIO nor interrupt configuration.",
                              "Check the key binding and physical wiring.",
                              confidence="medium", risk="medium")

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
                    self._disabled("storage", node)
                    continue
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
            cat = _cat_from_path(pdiff.node_path)
            self._add(cat, pdiff.node_path, pdiff.prop_name, pdiff.new_val, pdiff.old_val,
                      f"Property {pdiff.diff_type} relative to supplied reference: {pdiff.prop_name}",
                      "Check whether this is intentional for the board and OS. A difference alone is not a fault.",
                      severity="info", confidence="high", risk="medium", reference_mismatch=True)

    def run_all(self) -> list[DiagnosticFinding]:
        self.findings.clear()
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
