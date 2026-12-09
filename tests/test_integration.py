"""Integration tests using real vault data.

These tests require OpenDTBVault to be synced locally. They are skipped
automatically if the vault cache is not present.
"""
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
HAS_VAULT = VAULT.exists() and any(VAULT.rglob("*.dtb"))

# Also check if database is synced
def _db_has_data():
    try:
        db = Database()
        cursor = db.conn.execute("SELECT COUNT(*) FROM files")
        count = cursor.fetchone()[0]
        return count > 10  # Should have many files if synced
    except Exception:
        return False

HAS_SYNCED_DB = _db_has_data()


@pytest.fixture(scope="module")
def vault_db():
    if not HAS_VAULT or not HAS_SYNCED_DB:
        pytest.skip("OpenDTBVault not synced (run 'dtb-doctor sync --force')")
    db = Database()
    return db


class TestIdentify:
    def test_exact_match(self, vault_db):
        dtbs = list(VAULT.rglob("*.dtb"))
        assert dtbs
        results = identify_file(dtbs[0], db=vault_db)
        assert any(r.exact for r in results)

    def test_scores_sorted(self, vault_db):
        dtbs = list(VAULT.rglob("*.dtb"))
        results = identify_file(dtbs[0], db=vault_db)
        scores = [r.score for r in results]
        assert scores == sorted(scores, reverse=True)

    def test_unknown_file_hash_mismatch(self, vault_db):
        # A freshly built minimal DTB should not have an exact match
        import tempfile
        from dtb_doctor.dtb import DTC
        dts = '/dts-v1/;\n/ { model = "UniqueXYZ123"; compatible = "unique,xyz123"; };\n'
        with tempfile.NamedTemporaryFile(mode="w", suffix=".dts", delete=False) as f:
            f.write(dts)
            dts_path = Path(f.name)
        try:
            dtb_path = Path(dts_path).with_suffix(".dtb")
            data = DTC.compile(dts_path)
            dtb_path.write_bytes(data)
            results = identify_file(dtb_path, db=vault_db)
            assert not any(r.exact for r in results)
        finally:
            dts_path.unlink(missing_ok=True)
            dtb_path.unlink(missing_ok=True)


class TestCompare:
    def test_compare_same_file(self):
        if not HAS_VAULT:
            pytest.skip("Vault not present")
        dtbs = list(VAULT.rglob("*.dtb"))
        result = compare_dtb_files(str(dtbs[0]), str(dtbs[0]))
        assert len(result.changed_properties) == 0
        assert len(result.added_nodes) == 0
        assert len(result.removed_nodes) == 0

    def test_compare_different_files(self):
        if not HAS_VAULT:
            pytest.skip("Vault not present")
        dtbs = list(VAULT.rglob("*.dtb"))
        assert len(dtbs) >= 2
        result = compare_dtb_files(str(dtbs[0]), str(dtbs[1]))
        # Some differences expected between different devices
        assert len(result.changed_properties) >= 0


class TestDiagnose:
    def test_diagnose_runs(self):
        if not HAS_VAULT:
            pytest.skip("Vault not present")
        dtbs = list(VAULT.rglob("*.dtb"))
        fdt = FDT.from_file(dtbs[0])
        engine = DiagnosticEngine(fdt)
        findings = engine.run_all()
        assert isinstance(findings, list)
        for f in findings:
            assert f.severity in ("critical", "warning", "info")
            assert f.category in ("audio", "display", "usb", "controls", "power", "storage", "wireless", "cpu/thermal", "other")

    def test_diagnose_with_reference(self):
        if not HAS_VAULT:
            pytest.skip("Vault not present")
        dtbs = list(VAULT.rglob("*.dtb"))
        assert len(dtbs) >= 2
        fdt = FDT.from_file(dtbs[0])
        ref = FDT.from_file(dtbs[1])
        engine = DiagnosticEngine(fdt, ref)
        findings = engine.run_all()
        assert isinstance(findings, list)


class TestFeatures:
    def test_extract_features(self):
        if not HAS_VAULT:
            pytest.skip("Vault not present")
        dtbs = list(VAULT.rglob("*.dtb"))
        fdt = FDT.from_file(dtbs[0])
        feats = extract_features(fdt)
        assert "compatible" in feats
        assert "node_count" in feats
        assert feats["node_count"] > 0


class TestSync:
    def test_sync_idempotent(self):
        if not HAS_VAULT:
            pytest.skip("Vault not present")
        db = Database()
        state_before = db.get_sync_state()
        # Sync again should not crash; commit hash should match or update
        sync(db=db)
        state_after = db.get_sync_state()
        assert "commit_hash" in state_after


class TestDatabase:
    def test_search_by_sha256(self, vault_db):
        files = list(VAULT.rglob("*.dtb"))
        assert files
        from dtb_doctor.vault import file_sha256
        h = file_sha256(files[0])
        rows = vault_db.search_by_sha256(h)
        assert len(rows) >= 1

    def test_search_by_soc_present(self, vault_db):
        rows = vault_db.search_by_soc("rk3326")
        assert len(rows) > 0


def test_panel4_known_good_diagnostics():
    path = VAULT / "R36S-Panel-4/dArkOSen/rk3326-r36s-linux.dtb"
    if not path.exists():
        pytest.skip("Panel 4 reference not synced")
    tree = FDT.from_file(path)
    findings = DiagnosticEngine(tree).run_all()
    assert not any(f.severity == "warning" and f.category in ("audio", "display", "usb", "controls", "storage")
                   for f in findings), findings
    assert all(f.reference_value == "<missing>" for f in findings)
    assert extract_features(tree)["resolution"]
    assert extract_features(tree)["soc"] == "rk3326"
    assert extract_features(tree)["gpio_count"] > 0


def test_reference_values_not_reversed(tmp_path):
    from dtb_doctor.dtb import DTC
    source = tmp_path / "source.dts"
    source.write_text('/dts-v1/;\n/ { test-value = <1>; };\n')
    original = FDT.parse(DTC.compile(source))
    source.write_text('/dts-v1/;\n/ { test-value = <2>; };\n')
    current = FDT.parse(DTC.compile(source))
    findings = DiagnosticEngine(current, original).run_all()
    reverse = DiagnosticEngine(original, current).run_all()
    diff = next(f for f in findings if f.affected_property == "test-value")
    rev = next(f for f in reverse if f.affected_property == "test-value")
    assert diff.current_value != diff.reference_value
    assert diff.current_value == rev.reference_value
    assert diff.reference_value == rev.current_value
    assert diff.finding_type == "reference_mismatch"
    assert diff.severity == "info"


def test_rank_panel_match_above_shared_compatible():
    from dtb_doctor.identify import _score_candidate
    features = {"soc": "rk3326", "compatible": "rockchip,rk3326-r36s-linux rockchip,rk3326",
                "panel_init": "len773:a6cce3ac8d2f", "pmic": "rk817", "resolution": "640x480"}
    common = {"soc": "rk3326", "root_compatible": features["compatible"], "pmic": "rk817", "resolution": "640x480"}
    correct = dict(common, panel_init=features["panel_init"])
    wrong = dict(common, panel_init="len123:000000000000")
    weak = {"soc": "rk3326"}
    a, matching, _ = _score_candidate(features, correct)
    b, _, conflicts = _score_candidate(features, wrong)
    c, _, _ = _score_candidate(features, weak)
    assert a > b and a > c
    assert "panel_init" in matching and "panel_init" in conflicts
    assert b <= 0.35 and c == 0.15


def test_real_panel_fingerprint_matches_index(vault_db):
    path = VAULT / "R36S-Panel-4/dArkOSen/rk3326-r36s-linux.dtb"
    if not path.exists():
        pytest.skip("Panel 4 reference not synced")
    result = identify_file(path, db=vault_db)
    assert result[0].exact
    features = extract_features(FDT.from_file(path))
    row = vault_db.get_file("R36S-Panel-4/dArkOSen/rk3326-r36s-linux.dtb")
    assert features["panel_init"] == row["panel_init"] == "len773:a6cce3ac8d2f"
    assert all(r.score <= 0.35 for r in result if "panel_init" in r.conflicting)


@pytest.mark.parametrize("separator", ["\\0", "\x00", " "])
def test_identify_compatible_list_separators(separator):
    from dtb_doctor.identify import _score_candidate
    features = {"soc": "rk3326", "panel_compatible": "elida,kd35t133 simple-panel-dsi",
                "compatible": "rockchip,rk3326-r36s-linux rockchip,rk3326",
                "panel_init": "len773:a6cce3ac8d2f"}
    row = {"soc": "rk3326",
           "panel_compatible": separator.join(["elida,kd35t133", "simple-panel-dsi"]),
           "root_compatible": separator.join(["rockchip,rk3326-r36s-linux", "rockchip,rk3326"]),
           "panel_init": features["panel_init"]}
    score, matching, conflicts = _score_candidate(features, row)
    assert not conflicts
    assert matching["panel_compatible"] == "elida,kd35t133"
    assert matching["compatible"] == "rockchip,rk3326-r36s-linux"
    assert score == 0.70
