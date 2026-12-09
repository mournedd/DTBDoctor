# DTB Doctor Architecture

## Overview

DTB Doctor is a Python application with three layers:

1. **Analysis Engine** — Pure-Python DTB parser, feature extractor, scorer and diagnostic rules.
2. **Storage Layer** — SQLite cache for OpenDTBVault metadata and extracted features.
3. **Interfaces** — FastAPI web service and a CLI.

## Analysis Engine

### DTB Parser (`dtb.py`)

Implements the Device Tree Blob format directly in Python (no libfdt dependency required). Supports:
- Header parsing and version handling
- Structure block token decoding
- Property type helpers (strings, u32, u64, phandles)
- Node traversal, phandle resolution and alias lookup
- `dtc` wrapper for compile/decompile roundtrips

### Feature Extraction (`features.py`)

Walks the parsed tree to extract hardware fingerprints:
- SoC from compatible strings
- Panel compatible, init sequence hash, resolution
- PMIC, joypad, WiFi chip
- Audio codec list
- USB controller compatibles
- Regulator and GPIO counts

### Identification (`identify.py`)

Multi-stage matching pipeline:
1. Exact SHA-256 match → score 1.0
2. Compatible string prefix match → score 0.9
3. SoC match (+ panel-init bonus) → score 0.7–0.85
4. Panel-init match → score 0.5
5. PMIC match → score 0.35

Results are deduplicated, sorted by score and annotated with warnings (e.g. panel-init match does not guarantee identical wiring).

### Semantic Comparison (`compare.py`)

Compares two parsed trees node-by-node:
- Maps nodes by full path
- Detects added, removed and changed properties
- Resolves phandles before comparison via `resolve_phandles()`
- Groups differences by hardware subsystem

### Diagnostics (`diagnose.py`)

Rule-based engine with categories:
- **Audio** — sound node presence, dai-links, headphone polarity, codec clocks
- **Display** — panel status, timings, DSI lanes, reset/power GPIOs
- **USB** — controller status, dr-mode, phys, VBUS
- **Controls** — gpio-keys, joypad, ADC joystick, rumble
- **Power** — regulators, battery, charger voltage safety
- **Storage** — MMC status, bus-width, card-detect

Each finding includes severity, confidence, affected node/property, current/reference values, explanation, suggested procedure and risk assessment.

### Patch Builder (`patch.py`)

Conservative workflow:
1. Decompile original DTB via `dtc`
2. Apply requested property changes to DTS text
3. Recompile via `dtc`
4. Decompile again and semantically verify against original
5. Package into ZIP with rollback DTB and validation report

## Storage Layer (`db.py`, `vault.py`)

SQLite schema:
- `files` — every indexed DTB/DTS from `index.tsv`
- `consoles` — console metadata from `consoles.tsv`
- `panels` — panel init sequences from `panels.tsv`
- `sha256sums` — integrity verification
- `features` — cached extracted features per SHA-256
- `sync_state` — last upstream commit and timestamp

Synchronisation:
- `git clone --depth 1` or `git fetch` + `git reset --hard origin/main`
- Full TSV reload on commit change (incremental by commit hash)
- SHA-256 verification of actual file contents against `SHA256SUMS`

## Web API (`api.py`)

FastAPI endpoints:
- `POST /api/identify` — upload DTB, return ranked matches
- `POST /api/compare` — upload two DTBs, return semantic diff
- `POST /api/diagnose` — upload DTB, return findings
- `POST /api/sync` — trigger vault synchronisation
- `GET /api/vault/consoles` — list consoles
- `GET /api/vault/panels` — list panels

Root `/` serves the embedded HTML frontend.
