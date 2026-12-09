# DTB Doctor Security & Correctness Audit

**Audit Date:** 2025-01-09  
**Commit Reviewed:** 0f238dd  
**Auditor:** Independent Review

## Executive Summary

The DTB Doctor project has **14 CRITICAL/HIGH severity issues** that must be addressed before production deployment. While the core functionality works and tests pass, several issues affect correctness, security, and reliability.

---

## CRITICAL Issues

### 1. Patch Generation Ignores Node Path (CRITICAL - Correctness)

**Location:** `dtb_doctor/patch.py:94-106`

**Issue:** The `apply_property_change()` function accepts a `node_path` parameter but completely ignores it, replacing the **first matching property globally**:

```python
# Code admits the bug in comments:
# "We need to limit to the correct node scope, which is hard with regex"
# "For now, replace first occurrence with a warning"
node_re = re.compile(r"(\s*" + re.escape(prop_name) + r"\s*=\s*)([^;]+)(;)")
match = node_re.search(dts_text)  # Finds FIRST occurrence anywhere
```

**Impact:** If a property name exists in multiple nodes (e.g., `status` appears in dozens of nodes), the patch will modify the wrong node, potentially bricking devices.

**Fix Required:** Implement proper DTS parsing with node scope tracking, or use dtc overlay mechanism.

---

### 2. Patch Validation Does Not Verify Unchanged Properties (CRITICAL - Correctness)

**Location:** `dtb_doctor/patch.py:22-53`

**Issue:** The `validate_compiled_dtb()` function compares the patched DTB against the original but only checks if **any** differences exist. It does not verify that **only** the intended properties changed:

```python
if not diff.changed_properties and not diff.added_nodes and not diff.removed_nodes:
    result["warnings"].append("No differences detected after patch application")
```

**Impact:** A buggy patch that modifies unintended properties could pass validation if it also modifies the intended property.

**Fix Required:** Compare the list of changed properties against the recipe's intended changes; fail if extra properties are modified.

---

### 3. Panel Fingerprinting Uses Python's Randomized hash() (CRITICAL - Correctness)

**Location:** `dtb_doctor/features.py:18-19`

**Issue:** Panel init sequences are fingerprinted using Python's built-in `hash()`:

```python
h = hash(val)  # RANDOMIZED per Python process!
return f"len{len(val)}:{abs(h):x}"
```

Python's `hash()` is randomized per-process (PYTHONHASHSEED) for security. The same panel init sequence produces **different fingerprints** across different Python invocations.

**Impact:** Hardware identification fails to match panels across different runs. The database stores one hash value, but lookups compute a different hash.

**Fix Required:** Use `hashlib.sha256(val).hexdigest()` for deterministic hashing.

---

### 4. Vault Checksum Verification Never Enforced (CRITICAL - Security)

**Location:** `dtb_doctor/vault.py:63-73`

**Issue:** The `verify_sha256sums()` function exists but is **never called** during sync:

```python
def sync(...):
    vault_path = clone_or_update(local=vault_path)
    # verify_sha256sums(vault_path)  # <-- NEVER CALLED
    db.clear_all()
    db.import_index_tsv(...)
```

**Impact:** Corrupted or tampered vault files are imported without detection. Supply chain attacks on the vault would go unnoticed.

**Fix Required:** Call `verify_sha256sums()` after clone/update and abort if verification fails.

---

### 5. Missing python-multipart Dependency (CRITICAL - Reliability)

**Location:** `pyproject.toml`

**Issue:** FastAPI file upload endpoints require `python-multipart` but it's not listed in dependencies.

**Impact:** The web API `/api/identify`, `/api/compare`, `/api/diagnose` will fail at runtime with `ImportError`.

**Fix Required:** Add `python-multipart>=0.0.6` to `[project.optional-dependencies]` or main dependencies.

---

## HIGH Issues

### 6. Semantic Comparison Decodes Binary as Strings (HIGH - Correctness)

**Location:** `dtb_doctor/compare.py:22-28`

**Issue:** Property values are decoded with string-first logic:

```python
def _prop_value_repr(prop):
    try:
        return prop.as_strings()  # Tries strings first!
    except Exception:
        try:
            return prop.as_u32_list()
        except Exception:
            return prop.value.hex()
```

Binary properties (GPIO configurations, regulator settings) containing printable bytes will be incorrectly decoded as strings.

**Impact:** Comparison reports false differences or misses real differences in binary properties.

**Fix Required:** Use property type metadata from the DTB or check for null-terminated strings before decoding.

---

### 7. Phandle References Not Normalized in Comparison (HIGH - Correctness)

**Location:** `dtb_doctor/compare.py`

**Issue:** The comparison does not resolve phandle references before comparing. Two semantically identical DTBs with different phandle assignments will be reported as different.

**Impact:** False positives in comparison; patches may be generated for non-existent differences.

**Fix Required:** Resolve phandle references to node paths before comparison using `fdt.resolve_phandles()`.

---

### 8. Memory Reservations Not Compared (HIGH - Correctness)

**Location:** `dtb_doctor/compare.py:56-100`

**Issue:** The `compare_fdt()` function compares nodes and properties but **never compares** `a.mem_reserve_map` vs `b.mem_reserve_map`.

**Impact:** Critical memory layout differences (reserved memory for firmware, carveouts) are silently ignored.

**Fix Required:** Add memory reservation comparison to `compare_fdt()`.

---

### 9. No Subprocess Timeouts (HIGH - Reliability/DoS)

**Location:** `dtb_doctor/dtb.py:407,423,436`, `dtb_doctor/vault.py:16,26`

**Issue:** All `subprocess.run()` calls lack timeouts:

```python
result = subprocess.run(args, capture_output=True, text=True)  # No timeout!
```

**Impact:** Malformed DTB files or network issues could cause dtc/git to hang indefinitely, blocking the application.

**Fix Required:** Add `timeout=30` (or appropriate value) to all subprocess calls with proper exception handling.

---

### 10. API Upload Endpoints Lack Resource Limits (HIGH - Security/DoS)

**Location:** `dtb_doctor/api.py:95-140`

**Issue:** File upload endpoints accept arbitrary file sizes with no validation:

```python
@app.post("/api/identify")
async def api_identify(file: UploadFile = File(...)):
    content = await file.read()  # No size limit!
    tmp.write(content)
```

**Impact:** Denial of Service via large file uploads; disk exhaustion.

**Fix Required:** Add file size limits (e.g., 10MB), content-type validation, and rate limiting.

---

### 11. Unauthenticated Vault Sync Endpoint (HIGH - Security)

**Location:** `dtb_doctor/api.py:153-158`

**Issue:** The `/api/sync` endpoint is publicly accessible without authentication:

```python
@app.post("/api/sync")
async def api_sync():
    vault_path = vault_sync(db=_db())  # Anyone can trigger this
```

**Impact:** Attackers can trigger repeated vault syncs, consuming bandwidth and CPU.

**Fix Required:** Add authentication or rate limiting; consider removing from public API.

---

### 12. Archive Security Incomplete (HIGH - Security)

**Location:** `dtb_doctor/report.py:23-66`

**Issues:**
- Path traversal check is weak (`".." not in member_name.split("/")` doesn't catch all cases)
- No zip bomb protection (only checks uncompressed size, not compression ratio)
- No symlink protection in tar archives
- No device node protection in tar archives

**Impact:** Malicious archives could escape the extraction directory or consume excessive resources.

**Fix Required:** Use `tarfile` with `filter='data'`, check compression ratios, validate all paths with `os.path.commonpath()`.

---

### 13. DTS Support Advertised But Not Implemented (HIGH - Correctness)

**Location:** `dtb_doctor/api.py:66`, CLI help

**Issue:** The HTML form and documentation claim support for `.dts` files, but `FDT.from_file()` only parses binary DTB format:

```html
<input type="file" name="file" accept=".dtb,.dts,.dtbo">
```

**Impact:** Users uploading DTS files will get cryptic parse errors.

**Fix Required:** Either detect DTS format and compile to DTB first, or remove `.dts` from accepted formats.

---

### 14. Hardware Identification Ignores Conflicting Properties (HIGH - Correctness)

**Location:** `dtb_doctor/identify.py`

**Issue:** The `MatchResult.conflicting` field is **never populated**. The scoring algorithm doesn't penalize matches with conflicting hardware (different PMICs, incompatible panels, etc.).

**Impact:** Incorrect hardware matches may score highly despite incompatible hardware configurations.

**Fix Required:** Implement conflict detection comparing PMIC, panel type, GPIO configurations, etc.

---

## MEDIUM Issues

### 15. Insufficient Malformed DTB Validation

**Location:** `dtb_doctor/dtb.py`

**Issue:** The DTB parser validates magic number and basic structure but doesn't validate:
- Property length bounds
- String table offsets
- Phandle reference validity
- Node name format compliance

**Fix Required:** Add comprehensive validation with clear error messages.

---

### 16. Boot Report Analysis False Positives

**Location:** `dtb_doctor/report.py:69-95`

**Issue:** Regex patterns are overly broad, matching normal log lines as errors:

```python
"panel": re.compile(r"panel|dsi|lcd.*fail|failed to get.*panel", re.I)
# Matches any line containing "panel" even if it's informational
```

**Fix Required:** Tighten patterns; require actual error keywords.

---

### 17. Missing Web API Tests

**Location:** `tests/`

**Issue:** No tests for FastAPI endpoints using httpx. All current tests are unit/integration tests for the backend logic.

**Fix Required:** Add API endpoint tests covering success and error cases.

---

### 18. No Boot Report-to-DTB Correlation

**Location:** `dtb_doctor/report.py`

**Issue:** Boot report analysis doesn't correlate findings with actual DTB properties. It only does keyword matching on logs.

**Fix Required:** Accept optional DTB file and correlate log findings with device tree configuration.

---

## Recommendations

### Immediate (Before Next Release)
1. Fix panel fingerprinting to use SHA256
2. Fix patch generation to respect node paths
3. Add checksum enforcement to vault sync
4. Add python-multipart dependency
5. Add subprocess timeouts
6. Add file size limits to API endpoints

### Short-Term (Next Sprint)
7. Fix semantic comparison (binary properties, phandles, memory reservations)
8. Implement conflict detection in hardware identification
9. Fix archive security (path traversal, zip bombs, symlinks)
10. Add DTS format detection and conversion

### Medium-Term
11. Add comprehensive malformed input validation
12. Add web API test suite
13. Improve boot report analysis with DTB correlation
14. Add authentication/rate limiting to sensitive endpoints

---

## Testing Gaps

The current test suite (26 tests) does not cover:
- Malformed DTB inputs beyond basic header checks
- Web API endpoints
- Patch validation edge cases
- Archive security edge cases
- Memory reservation comparison
- Phandle normalization
- Binary property handling

**Recommendation:** Add 30+ additional tests covering the above scenarios.

---

## Conclusion

The DTB Doctor project demonstrates solid architecture and core functionality. However, the issues identified above—particularly the **patch generation bug**, **panel fingerprinting bug**, and **missing checksum enforcement**—must be addressed before the project can be considered production-ready.

**Overall Risk Assessment:** HIGH - Not suitable for production use without fixes.
