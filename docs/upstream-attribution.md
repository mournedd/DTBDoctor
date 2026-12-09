# Upstream Attribution

DTB Doctor depends on [OpenDTBVault](https://github.com/andr36oid/opendtbvault)
maintained by **andr36oid** and contributors.

## What OpenDTBVault Provides

- Over 1,000 compiled device trees (`.dtb`) and decompiled sources (`.dts`) for
  retro gaming handhelds and Rockchip embedded boards.
- Metadata: `index.tsv`, `consoles.tsv`, `panels.tsv`, `SHA256SUMS`, `SOURCES.md`.
- Provenance tracking for every file, linking back to firmware images, kernel
  trees and community distributions.

## Licensing

OpenDTBVault aggregates device trees from multiple upstream sources. The
predominant licenses are:

- **GPL-2.0** — Linux kernel and U-Boot device trees.
- **MIT** — Some mainline Linux device trees (dual-licensed GPL-2.0 or MIT).
- **CC BY-NC-ND 4.0** — One repository (AeolusUX R36S-DTB) uses this for the
  README, while the device trees themselves derive from GPL-2.0 sources.
- **Vendor / unknown** — A small number of stock firmware files are shared for
  reference only; see OpenDTBVault `SOURCES.md` for per-file attribution.

DTB Doctor **does not modify or relicense** the vault data. During `sync`, the
repository is cloned verbatim into `~/.cache/dtb-doctor/opendtbvault`. All
upstream checksums, attribution and license files are preserved.

## User Responsibility

If you redistribute device trees obtained through DTB Doctor, you are
responsible for complying with the license terms of the original upstream
source. Consult OpenDTBVault `SOURCES.md` for the provenance of any specific
file.
