# Contributing to DTB Doctor

Thank you for your interest in improving DTB Doctor. This project is built for
retro handheld firmware developers and embedded Linux maintainers.

## Development Setup

### Requirements

- Python 3.10 or newer
- `dtc` (Device Tree Compiler)
- `git`
- Linux (ARM64 or x86_64)

On Debian/Ubuntu:

```bash
sudo apt-get install -y python3-pip device-tree-compiler git
```

### Install in Development Mode

```bash
git clone https://github.com/mournedd/DTBDoctor.git
cd DTBDoctor
pip install -e ".[dev]"
```

### Run Tests

```bash
pytest tests/ -v
```

### Run the Web Interface Locally

```bash
dtb-doctor serve --port 8000
# open http://127.0.0.1:8000
```

### Sync the Reference Vault

```bash
dtb-doctor sync --force
```

## Code Style

- Use type hints where practical.
- Keep the core analysis engine dependency-light.
- Prefer the standard library; external packages only for the web interface.
- Write tests for new analysis features.
- Document diagnostic rules in `docs/diagnostics.md`.

## Adding Diagnostic Rules

Diagnostic rules live in `dtb_doctor/diagnose.py`. Each rule should:

1. Target a specific hardware subsystem (audio, display, USB, controls, power, storage).
2. Include severity (`critical`, `warning`, `info`), confidence (`high`, `medium`, `low`) and risk (`low`, `medium`, `high`).
3. Provide a concrete suggestion, not just a raw property difference.
4. Never present a DTB difference alone as proof of hardware failure.

## Pull Request Process

1. Open an issue first for significant changes.
2. Fork the repository and create a feature branch.
3. Add or update tests for your change.
4. Ensure `pytest tests/` passes.
5. Update documentation if user-facing behaviour changes.
6. Submit a pull request using the provided template.

## Reporting Bugs

Use the bug report issue template. Include:
- The exact command or API call that failed.
- The DTB file or a description of the device tree that triggered it.
- Python version, OS and architecture.
- Full traceback or error message.

## Hardware Compatibility Reports

If DTB Doctor misidentifies a device or produces incorrect diagnostics for a
specific handheld or motherboard, open a hardware compatibility issue. Include:
- Console name and motherboard marking.
- Firmware name and version.
- The DTB file (or SHA-256 from `sha256sum`).
- What DTB Doctor reported versus what you expected.
