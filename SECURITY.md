# Security Policy

DTB Doctor processes untrusted device tree files and diagnostic archives. We
take defensive design seriously, but issues can still arise.

## Supported Versions

| Version | Supported |
|---------|-----------|
| 0.1.x   | Yes       |

## Reporting a Vulnerability

If you discover a security issue in DTB Doctor, please email the maintainer
directly rather than opening a public issue. This allows us to investigate and
release a fix before disclosing details.

**Contact:** Open a private security advisory through GitHub, or email the
maintainer address associated with the repository profile.

Please include:
- A description of the vulnerability.
- Steps to reproduce it.
- The version or commit hash of DTB Doctor you tested.
- Any proof-of-concept files or commands.

We aim to respond within 7 days and release a fix within 30 days of confirmation.

## Known Defensive Measures

- Boot report archives are extracted with size limits (max 50 MB total, 5 MB per
  file, 200 files max) and path-traversal rejection.
- Generated patches undergo a compile-decompile-compare roundtrip before export.
- The application never flashes storage devices automatically.
- All patch output is labelled as experimental until hardware-tested.
