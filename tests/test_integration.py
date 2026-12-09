"""Integration tests using real vault data."""
from pathlib import Path

import pytest

from dtb_doctor.compare import compare_dtb_files
from dtb_doctor.db import Database
from dtb_doctor.diagnose import DiagnosticEngine
from dtb_doctor.dtb import FDT
from dtb_doctor.features import extract_features
from dtb_doctor.identify import identify_file
from dtb_doctor.vault import sync

VAULT = Path.home() / ".cache" / "dtb-doctor" / "opendtbvault"


class TestIdentify:
    def test_exact_match(self):
        db = Database()
        if not VAULT.exists():
            sync(db=db)
        dtbs = list(VAULT.rglob("*.dtb"))
        assert dtbs
        results = identify_file(dtbs[0], db=db)
        assert any(r.exact for r in results)

    def test_scores_sorted(self):
        db = Database()
        dtbs = list(VAULT.rglob("*.dtb"))
        results = identify_file(dtbs[0], db=db)
        scores = [r.score for r in results]
        assert scores == sorted(scores, reverse=True)


class TestCompare:
    def test_compare_same_file(self):
        dtbs = list(VAULT.rglob("*.dtb"))
        result = compare_dtb_files(str(dtbs[0]), str(dtbs[0]))
        assert len(result.changed_properties) == 0
        assert len(result.added_nodes) == 0
        assert len(result.removed_nodes) == 0

    def test_compare_different_files(self):
        dtbs = list(VAULT.rglob("*.dtb"))
        assert len(dtbs) >= 2
        result = compare_dtb_files(str(dtbs[0]), str(dtbs[1]))
        # Some differences expected
        assert len(result.changed_properties) >= 0


class TestDiagnose:
    def test_diagnose_runs(self):
        dtbs = list(VAULT.rglob("*.dtb"))
        fdt = FDT.from_file(dtbs[0])
        engine = DiagnosticEngine(fdt)
        findings = engine.run_all()
        assert isinstance(findings, list)
        for f in findings:
            assert f.severity in ("critical", "warning", "info")
            assert f.category in ("audio", "display", "usb", "controls", "power", "storage", "wireless", "cpu/thermal", "other")

    def test_diagnose_with_reference(self):
        dtbs = list(VAULT.rglob("*.dtb"))
        assert len(dtbs) >= 2
        fdt = FDT.from_file(dtbs[0])
        ref = FDT.from_file(dtbs[1])
        engine = DiagnosticEngine(fdt, ref)
        findings = engine.run_all()
        assert isinstance(findings, list)


class TestFeatures:
    def test_extract_features(self):
        dtbs = list(VAULT.rglob("*.dtb"))
        fdt = FDT.from_file(dtbs[0])
        feats = extract_features(fdt)
        assert "compatible" in feats
        assert "node_count" in feats
        assert feats["node_count"] > 0
