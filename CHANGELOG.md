# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [0.1.0] — 2025-01-09

### Added
- Pure-Python DTB/DTBO parser with phandle and alias resolution.
- DTC wrapper for compile, decompile and validation.
- Incremental OpenDTBVault synchronisation with commit tracking and SHA-256 verification.
- SQLite cache for vault metadata (index.tsv, consoles.tsv, panels.tsv, SHA256SUMS).
- Hardware identification engine with ranked candidate scoring based on SHA-256, compatible strings, SoC, panel init sequences and PMIC.
- Semantic DTB comparison engine grouping differences by hardware subsystem.
- Deterministic diagnostic rules for audio, display, USB, controls, power and storage.
- Boot report analysis with secure archive extraction and dmesg/logcat correlation.
- Conservative patch generation with compile-decompile validation and hotfix ZIP export.
- Full CLI (`sync`, `identify`, `inspect`, `compare`, `diagnose`, `report`, `patch`, `validate`, `serve`).
- FastAPI backend with lightweight HTML/CSS/JS frontend supporting dark/light mode.
- Comprehensive test suite (pytest) with integration tests against real vault data.
