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


def _detect_conflicts(feats: dict, row: dict) -> dict[str, Any]:
    """Detect conflicting hardware properties between input and candidate."""
    conflicts = {}
    
    # Convert sqlite3.Row to dict if needed
    if hasattr(row, "keys"):
        row_dict = {k: row[k] for k in row.keys()}
    else:
        row_dict = dict(row)
    
    # PMIC conflict
    if feats.get("pmic") and row_dict.get("pmic"):
        if feats["pmic"] != row_dict["pmic"]:
            conflicts["pmic"] = {"input": feats["pmic"], "candidate": row_dict["pmic"]}
    
    # Panel conflict (different panel families)
    if feats.get("panel_compatible") and row_dict.get("panel_compatible"):
        input_panel = feats["panel_compatible"].split()[0] if feats["panel_compatible"] else ""
        cand_panel = row_dict["panel_compatible"].split()[0] if row_dict["panel_compatible"] else ""
        if input_panel and cand_panel and input_panel != cand_panel:
            # Check if they're from different manufacturers
            input_mfg = input_panel.split(",")[0] if "," in input_panel else ""
            cand_mfg = cand_panel.split(",")[0] if "," in cand_panel else ""
            if input_mfg and cand_mfg and input_mfg != cand_mfg:
                conflicts["panel"] = {"input": input_panel, "candidate": cand_panel}
    
    # SoC conflict (different families)
    if feats.get("soc") and row_dict.get("soc"):
        if feats["soc"] != row_dict["soc"]:
            conflicts["soc"] = {"input": feats["soc"], "candidate": row_dict["soc"]}
    
    return conflicts


def identify_file(dtb_path: str | Path, db: Optional[Database] = None, vault_path: Optional[Path] = None) -> list[MatchResult]:
    dtb_path = Path(dtb_path)
    db = db or Database()

    # Parse DTB
    fdt = FDT.from_file(dtb_path)
    feats = extract_features(fdt)
    file_hash = _sha256_file(dtb_path)

    results: list[MatchResult] = []
    seen_paths: set[str] = set()

    # 1. Exact SHA-256 match
    exact_rows = db.search_by_sha256(file_hash)
    for row in exact_rows:
        r = MatchResult(
            path=row["path"],
            console=row["console"],
            os=row["os"],
            file_type=row["file_type"],
            sha256=row["sha256"],
            score=1.0,
            exact=True,
            matching={"sha256": file_hash},
            conflicting={},  # No conflicts on exact match
        )
        results.append(r)
        seen_paths.add(row["path"])

    # 2. Compatible string matches
    compat_str = feats.get("compatible", "")
    if compat_str:
        for row in db.search_by_compatible(compat_str.split()[0]):
            if row["path"] in seen_paths:
                continue
            score = 0.9
            matching = {"compatible": compat_str}
            conflicts = _detect_conflicts(feats, row)
            # Penalize score for conflicts
            if conflicts:
                score -= 0.2 * len(conflicts)
            results.append(MatchResult(
                path=row["path"],
                console=row["console"],
                os=row["os"],
                file_type=row["file_type"],
                sha256=row["sha256"],
                score=max(score, 0.1),
                exact=False,
                matching=matching,
                conflicting=conflicts,
            ))
            seen_paths.add(row["path"])

    # 3. SoC match
    soc = feats.get("soc", "")
    if soc:
        for row in db.search_by_soc(soc):
            if row["path"] in seen_paths:
                continue
            score = 0.7
            matching = {"soc": soc}
            conflicts = _detect_conflicts(feats, row)
            # Boost if panel init also matches
            pi = feats.get("panel_init", "")
            if pi and row["panel_init"] == pi:
                score += 0.15
                matching["panel_init"] = pi
            # Penalize for conflicts
            if conflicts:
                score -= 0.2 * len(conflicts)
            results.append(MatchResult(
                path=row["path"],
                console=row["console"],
                os=row["os"],
                file_type=row["file_type"],
                sha256=row["sha256"],
                score=max(min(score, 0.95), 0.1),
                exact=False,
                matching=matching,
                conflicting=conflicts,
                notes=["SoC match; panel init also matches" if pi and row["panel_init"] == pi else "SoC match only"] +
                      ([f"CONFLICT: {k}" for k in conflicts] if conflicts else []),
            ))
            seen_paths.add(row["path"])

    # 4. Panel init match (weaker signal)
    pi = feats.get("panel_init", "")
    if pi:
        for row in db.search_by_panel_init(pi):
            if row["path"] in seen_paths:
                continue
            score = 0.5
            matching = {"panel_init": pi}
            conflicts = _detect_conflicts(feats, row)
            if conflicts:
                score -= 0.2 * len(conflicts)
            results.append(MatchResult(
                path=row["path"],
                console=row["console"],
                os=row["os"],
                file_type=row["file_type"],
                sha256=row["sha256"],
                score=max(score, 0.1),
                exact=False,
                matching=matching,
                conflicting=conflicts,
                notes=["Panel init sequence match does not guarantee identical wiring"] +
                      ([f"CONFLICT: {k}" for k in conflicts] if conflicts else []),
            ))
            seen_paths.add(row["path"])

    # 5. PMIC match
    pmic = feats.get("pmic", "")
    if pmic:
        for row in db.search_by_pmic(pmic):
            if row["path"] in seen_paths:
                continue
            conflicts = _detect_conflicts(feats, row)
            results.append(MatchResult(
                path=row["path"],
                console=row["console"],
                os=row["os"],
                file_type=row["file_type"],
                sha256=row["sha256"],
                score=0.35,
                exact=False,
                matching={"pmic": pmic},
                conflicting=conflicts,
                notes=["PMIC match"] + ([f"CONFLICT: {k}" for k in conflicts] if conflicts else []),
            ))
            seen_paths.add(row["path"])

    # Sort by score descending
    results.sort(key=lambda x: x.score, reverse=True)
    return results
