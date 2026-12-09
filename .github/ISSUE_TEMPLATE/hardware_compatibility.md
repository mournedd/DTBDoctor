---
name: Hardware compatibility report
about: Report incorrect identification or diagnostics for a specific handheld or motherboard
title: "[HW] "
labels: hardware
assignees: ""
---

**Console and motherboard**
- Console name: (e.g. R36S)
- Motherboard marking: (e.g. G80CA-MB-V1.2)
- Panel number or variant: (if known)

**Firmware**
- Firmware name and version: (e.g. ArkOS v2.0, dArkOSen 2024-10-15)
- Kernel version: (if known)

**DTB details**
- File name: (e.g. rk3326-r36s-linux.dtb)
- SHA-256: (run `sha256sum file.dtb`)
- Source: (stock card, custom firmware release, GitHub repo link)

**What DTB Doctor reported**
Paste the output of `dtb-doctor identify`, `inspect` or `diagnose` here.

**What you expected**
Describe the correct behaviour or matching device.

**Additional context**
Attach the DTB file or link to where it was obtained, if publicly available.
