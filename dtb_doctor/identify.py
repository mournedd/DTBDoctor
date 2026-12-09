"""Hardware identification engine."""
from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

from .db import Database
from .dtb import FDT
from .features import extract_features
from .vault import DEFAULT_VAULT_PATH, find_file_in_vault


@dataclass
class MatchResult:
    path: str
    console: str
    os: str
    file_type: str
    sha256: str
    score: float
    exact: bool
    matching: dict[str, Any] = field(default_factory=dict)
    conflicting: dict[str, Any] = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _tokens(value):
    # Vault TSVs can encode DT string lists with literal backslash-zero,
    # whereas parsed DTBs use NUL-separated strings.
    return set(str(value or "").replace("\\0", " ").replace("\x00", " ").split())


def _score_candidate(feats: dict, row: dict) -> tuple[float, dict, dict]:
    """Aggregate independent evidence; scores are heuristic, not probabilities."""
    matching, conflicts = {}, {}
    score = 0.0
    weights = {
        "soc": (0.15, "soc"),
        "panel_init": (0.35, "panel_init"),
        "pmic": (0.10, "pmic"),
        "model": (0.12, "root_model"),
        "resolution": (0.05, "resolution"),
        "joypad_compatible": (0.03, "joypad_compatible"),
    }
    for field, (weight, column) in weights.items():
        a, b = feats.get(field), row.get(column)
        if not a or not b:
            continue
        if str(a).strip().casefold() == str(b).strip().casefold():
            matching[field] = a
            score += weight
        elif field in ("soc", "panel_init", "pmic", "resolution"):
            conflicts[field] = {"input": a, "candidate": b}
    shared = _tokens(feats.get("compatible")) & _tokens(row.get("root_compatible"))
    # A generic SoC compatible is already counted by the SoC field.
    board = shared - {"rockchip," + str(feats.get("soc", ""))}
    if board:
        matching["compatible"] = " ".join(sorted(board))
        score += 0.15
    panel_a = _tokens(feats.get("panel_compatible"))
    panel_b = _tokens(row.get("panel_compatible"))
    generic = {"simple-panel", "panel-simple", "simple-panel-dsi", "panel-dsi"}
    panel_a -= generic
    panel_b -= generic
    if panel_a & panel_b:
        matching["panel_compatible"] = " ".join(sorted(panel_a & panel_b))
        score += 0.05
    elif panel_a and panel_b:
        conflicts["panel_compatible"] = {"input": " ".join(sorted(panel_a)), "candidate": " ".join(sorted(panel_b))}
    if "soc" in conflicts:
        score = min(score, 0.20)
    if "pmic" in conflicts:
        score = min(score, 0.40)
    if "panel_init" in conflicts:
        score = min(score, 0.35)
    if "resolution" in conflicts:
        score = min(score, 0.45)
    if "panel_compatible" in conflicts:
        score = min(score, 0.45)
    return round(min(score, 0.95), 3), matching, conflicts


def identify_file(dtb_path: str | Path, db: Optional[Database] = None, vault_path: Optional[Path] = None) -> list[MatchResult]:
    path = Path(dtb_path)
    feats = extract_features(FDT.from_file(path))
    digest = _sha256_file(path)
    owned_db = db is None
    db = db or Database()
    try:
        rows = {}
        for row in db.search_by_sha256(digest):
            rows[row["path"]] = dict(row)
        for token in _tokens(feats.get("compatible")):
            for row in db.search_by_compatible(token):
                rows[row["path"]] = dict(row)
        for field, search in (("soc", db.search_by_soc), ("panel_init", db.search_by_panel_init),
                              ("pmic", db.search_by_pmic)):
            value = feats.get(field)
            if value:
                for row in search(value):
                    rows[row["path"]] = dict(row)
        results = []
        for row in rows.values():
            exact = row["sha256"] == digest
            if exact:
                score, matching, conflicts = 1.0, {"sha256": digest}, {}
                notes = ["Exact file bytes; not proof of physical hardware identity."]
            else:
                score, matching, conflicts = _score_candidate(feats, row)
                if not matching or score <= 0:
                    continue
                notes = ["Heuristic similarity; not a probability or a safe-to-flash recommendation."]
                if "panel_init" in matching:
                    notes.append("Matching panel sequence does not establish matching board wiring.")
                if conflicts:
                    notes.append("Conflicting fields: " + ", ".join(sorted(conflicts)))
                if "uboot" in row["path"].lower() or "u-boot" in row["path"].lower():
                    notes.append("Bootloader reference, not a kernel DTB replacement.")
            results.append(MatchResult(
                path=row["path"], console=row["console"], os=row["os"], file_type=row["file_type"],
                sha256=row["sha256"], score=score, exact=exact, matching=matching,
                conflicting=conflicts, notes=notes,
            ))
        return sorted(results, key=lambda r: (-r.score, not r.exact, len(r.conflicting), -len(r.matching), r.path))
    finally:
        if owned_db:
            db.close()
