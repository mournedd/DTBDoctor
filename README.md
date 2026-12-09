# DTB Doctor

[![CI](https://github.com/mournedd/DTBDoctor/actions/workflows/ci.yml/badge.svg)](https://github.com/mournedd/DTBDoctor/actions/workflows/ci.yml)
[![Python 3.10+](https://img.shields.io/badge/python-3.10+-blue.svg)](https://www.python.org/downloads/)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)

Intelligent Device Tree Diagnostics for retro gaming handhelds and embedded
Linux devices.

DTB Doctor parses, identifies, compares, diagnoses and patches device tree
binaries (`.dtb`, `.dts`, `.dtbo`) against the
[OpenDTBVault](https://github.com/andr36oid/opendtbvault) hardware reference
database — offline and without AI dependencies.

> **Safety notice:** All generated DTB patches are labelled **experimental**
> until hardware-tested. Do not flash them to boot partitions without a recovery
> plan. Device trees from Linux distributions are **not** directly
> interchangeable with Android DTBs.

---

## Features

- **Hardware Identification** — Upload an unknown DTB and receive ranked
candidate devices with explainable similarity scores, distinguishing exact
matches from approximate hardware matches.
- **Semantic Comparison** — Compare two DTBs by resolved nodes and properties,
grouping differences by hardware subsystem rather than relying on plain text
 diffs.
- **Deterministic Diagnostics** — Rule-based checks for audio, display, USB,
controls, power and storage problems. Every finding includes severity,
confidence, affected node/property, explanation, suggested diagnostic
procedure and associated risk.
- **Boot Report Analysis** — Securely process diagnostic archives containing
`dmesg`, `logcat`, kernel dumps and runtime state. Correlates logs with
device tree properties and hardware references.
- **Safe Patch Generation** — Compile, decompile and semantically verify
targeted fixes before export. Produces human-readable diffs, compiled
replacement DTBs, rollback copies and minimal hotfix ZIP archives.
- **Web Interface** — Lightweight HTML/CSS/JS frontend with dark and light
mode. No Electron or heavy JavaScript frameworks.
- **CLI** — Full command-line interface for scripting and CI integration with
JSON and Markdown reports.

---

## Screenshot

The web interface is a single-page application served by the FastAPI backend:

```
┌─────────────────────────────────────────┐
│  DTB Doctor                             │
│  Identify · Compare · Diagnose · Vault  │
├─────────────────────────────────────────┤
│  [Choose File] [Identify]               │
│  {"results": [{"console": "R36S-Panel-4", │
│    "exact": true, "score": 1.0}]}        │
│                                         │
│  [Choose File A] [Choose File B]        │
│  [Compare]                              │
│  {"changed_properties": 22,              │
│   "subsystem_summary": {"display": ...}}│
│                                         │
│  [Choose File] [symptom ▼] [Diagnose]   │
│  {"findings": [{"severity": "warning",   │
│    "category": "display"}]}              │
└─────────────────────────────────────────┘
```

Serve it locally with `dtb-doctor serve` and open
`http://127.0.0.1:8000`.

---

## Requirements

- Python 3.10 or newer
- `dtc` (Device Tree Compiler) 1.6+
- `git`
- Linux ARM64 or x86_64 (tested on Debian Trixie, Ubuntu 24.04)

The application runs entirely offline after the initial vault sync.

---

## Installation

### Debian / Ubuntu

```bash
sudo apt-get update
sudo apt-get install -y python3-pip device-tree-compiler git
```

### Clone and install

```bash
git clone https://github.com/mournedd/DTBDoctor.git
cd DTBDoctor
```

On Debian 12+, Ubuntu 23.04+ and other distributions that enforce PEP 668,
use a virtual environment or pass `--break-system-packages`:

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
```

Or use the provided install script, which handles this automatically:

```bash
./install.sh
```

### Verify installation

```bash
dtb-doctor --version
dtc --version
pytest tests/ -v
```

---

## Quick Start

### 1. Sync the reference vault

```bash
dtb-doctor sync
```

This clones OpenDTBVault into `~/.cache/dtb-doctor/opendtbvault` and imports
metadata into a local SQLite cache. On subsequent runs it performs an
incremental update tracked by upstream git commit hash.

### 2. Identify an unknown DTB

```bash
dtb-doctor identify unknown.dtb
```

```
Found 147 candidate(s) for unknown.dtb:
  [EXACT] R36S-Panel-4 (dArkOSen)
  [0.90]  G80C-MB-V1.1-Panel-8 (dArkOSen)
```

Use `--json` for machine-readable output.

### 3. Inspect hardware features

```bash
dtb-doctor inspect unknown.dtb
```

### 4. Compare two DTBs

```bash
dtb-doctor compare stock.dtb custom.dtb
```

### 5. Diagnose problems

```bash
dtb-doctor diagnose device.dtb --symptom audio
dtb-doctor diagnose device.dtb --symptom display
dtb-doctor diagnose device.dtb --symptom usb
dtb-doctor diagnose device.dtb --symptom controls
dtb-doctor diagnose device.dtb --symptom power
dtb-doctor diagnose device.dtb --symptom storage
```

With a reference DTB for comparison:

```bash
dtb-doctor diagnose custom.dtb --reference stock.dtb --symptom display
```

### 6. Analyse a boot report archive

```bash
dtb-doctor report boot-report.zip
```

Supported contents: `dmesg`, `logcat`, kernel config, `/proc/device-tree` dump,
`uevent` logs. Archives are processed with strict size limits and path-traversal
protection.

### 7. Generate a validated patch

Patches are built from a JSON recipe describing targeted property changes:

```bash
dtb-doctor patch device.dtb --recipe fix.json --out hotfix.zip
```

The tool compiles the patched DTB, decompiles it again, performs a semantic
comparison against the original and packages the result with a rollback copy.

### 8. Start the web UI

```bash
dtb-doctor serve --host 127.0.0.1 --port 8000
```

Open `http://127.0.0.1:8000` in your browser.

---

## CLI Reference

```
dtb-doctor sync [--force]
  Clone or update OpenDTBVault and rebuild the local SQLite cache.

dtb-doctor identify <file.dtb|file.dts|file.dtbo> [--json]
  Rank candidate devices from the reference vault.

dtb-doctor inspect <file.dtb|file.dts|file.dtbo> [--json]
  Extract and print hardware features.

dtb-doctor compare <a.dtb> <b.dtb> [--json]
  Semantic comparison with subsystem grouping.

dtb-doctor diagnose <file.dtb> [--symptom {audio,display,usb,controls,power,storage}] [--reference <ref.dtb>] [--json]
  Run deterministic diagnostic rules.

dtb-doctor report <archive.zip|archive.tar.gz> [--json]
  Securely extract and analyse boot diagnostic archives.

dtb-doctor patch <file.dtb> --recipe <fix.json> [--out <hotfix.zip>]
  Generate a compiled, validated patch package.

dtb-doctor validate <file.dtb>
  Verify a DTB with dtc.

dtb-doctor serve [--host <ip>] [--port <port>]
  Start the FastAPI web server and frontend.
```

All commands support `--json` for scripting.

---

## Architecture

```
┌──────────────┐     ┌──────────────┐     ┌──────────────┐
│   CLI        │     │  FastAPI     │     │  Web UI      │
│  (argparse)  │     │   backend    │     │(HTML/CSS/JS) │
└──────┬───────┘     └──────┬───────┘     └──────────────┘
       │                    │
       └────────┬─────────┘
                │
       ┌────────▼─────────┐
       │  Analysis Engine │
       │  · dtb parser    │
       │  · identify      │
       │  · compare       │
       │  · diagnose      │
       │  · patch         │
       └────────┬─────────┘
                │
       ┌────────▼─────────┐
       │  SQLite Cache      │
       │  · files           │
       │  · consoles        │
       │  · panels          │
       │  · features        │
       └────────┬─────────┘
                │
       ┌────────▼─────────┐
       │  OpenDTBVault     │
       │  (git clone)      │
       └───────────────────┘
```

See [`docs/architecture.md`](docs/architecture.md) for detailed design
 documentation.

See [`docs/diagnostics.md`](docs/diagnostics.md) for the diagnostic rule
reference.

See [`docs/upstream-attribution.md`](docs/upstream-attribution.md) for
licensing and attribution of the reference data.

---

## Supported Platforms

| Platform          | Status |
|-------------------|--------|
| Debian Trixie     | Tested |
| Ubuntu 24.04 LTS  | Tested |
| Debian Chromebook (crostini) | Tested |
| ARM64 (aarch64)   | Supported |
| x86_64            | Supported |

Python 3.10, 3.11, 3.12 and 3.13 are supported.

---

## Troubleshooting

### `dtc: command not found`

Install `device-tree-compiler`:

```bash
sudo apt-get install device-tree-compiler
```

### `sqlite3.ProgrammingError: SQLite objects created in a thread...`

This is resolved in current builds. If you see it on an older checkout,
ensure the database handle is instantiated per-request rather than reused
across threads.

### Sync is slow on first run

The initial clone downloads ~210 MB from GitHub. Subsequent runs fetch only
new commits. The cache is stored in `~/.cache/dtb-doctor/`.

### Identified candidate has matching panel init but wrong wiring

DTB Doctor displays a disclaimer on panel-init matches:

> Panel init sequence match does not guarantee identical motherboard wiring.

Always verify the board marking printed on the mainboard against the
`console_label` field before applying any patch.

---

## Limitations

- The semantic patch builder applies conservative text-level DTS edits. It
  does not yet parse DTS into a full AST, so complex nested restructurings
  may require manual editing.
- Boot report analysis correlates dmesg/logcat keywords with DTB properties
  heuristically. It cannot distinguish a device tree bug from a missing
  kernel driver or Android HAL failure with certainty.
- AI integration is optional and not required for any functionality. There are
  no hardcoded AI credentials.
- The tool is designed for Linux device trees. Android DTBs often require
  additional firmware nodes and reserved memory layouts that differ from Linux
  kernels. Do not transplant Linux DTBs directly onto Android firmware.

---

## Contributing

See [`CONTRIBUTING.md`](CONTRIBUTING.md) for development setup, testing and the
pull request process.

## Security

See [`SECURITY.md`](SECURITY.md) for the vulnerability reporting policy and
defensive measures.

## License

DTB Doctor is released under the **MIT License**. See [`LICENSE`](LICENSE).

The embedded reference data originates from
[OpenDTBVault](https://github.com/andr36oid/opendtbvault) by **andr36oid**
and upstream contributors. Device trees are predominantly licensed under
GPL-2.0 or MIT. DTB Doctor clones the vault verbatim and preserves all
upstream attribution and licensing. See
[`docs/upstream-attribution.md`](docs/upstream-attribution.md) for details.
