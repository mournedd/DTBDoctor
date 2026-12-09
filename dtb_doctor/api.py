"""FastAPI backend for DTB Doctor."""
from __future__ import annotations

import hashlib
import json
import tempfile
from pathlib import Path
from typing import Any

from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from .compare import compare_dtb_files
from .db import Database
from .diagnose import DiagnosticEngine
from .dtb import DTC, FDT
from .features import extract_features
from .identify import identify_file
from .patch import build_patch, create_hotfix_zip
from .vault import sync as vault_sync

# Security limits
MAX_FILE_SIZE = 10 * 1024 * 1024  # 10 MB
# DTS compilation disabled on public API for security (requires filesystem isolation)
ALLOWED_EXTENSIONS = {".dtb", ".dtbo"}
ALLOWED_EXTENSIONS_WITH_DTS = {".dtb", ".dts", ".dtbo"}  # For CLI with proper isolation

app = FastAPI(title="DTB Doctor", version="0.1.0")

try:
    app.mount("/static", StaticFiles(directory=str(Path(__file__).parent / "static")), name="static")
except RuntimeError:
    pass  # Directory may not exist yet


def _db():
    return Database()


@app.get("/", response_class=HTMLResponse)
def index():
    return """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>DTB Doctor</title>
<style>
:root{--bg:#f5f5f5;--fg:#111;--card:#fff;--accent:#1a73e8;}
@media (prefers-color-scheme: dark){:root{--bg:#0b0c10;--fg:#c5c6c7;--card:#1f2833;--accent:#45a29e;}}
body{font-family:system-ui,sans-serif;background:var(--bg);color:var(--fg);margin:0;padding:2rem;}
header{max-width:900px;margin:0 auto 2rem;}
nav{display:flex;gap:1rem;flex-wrap:wrap;margin-top:1rem;}
nav a{color:var(--accent);text-decoration:none;font-weight:600;}
main{max-width:900px;margin:0 auto;}
.card{background:var(--card);padding:1.5rem;border-radius:8px;margin-bottom:1rem;box-shadow:0 2px 6px rgba(0,0,0,.1);}
h1,h2{margin-top:0;}
input[type=file],input[type=text],select,button{width:100%;padding:.6rem;margin:.3rem 0;border:1px solid #ccc;border-radius:4px;background:var(--card);color:var(--fg);}
button{background:var(--accent);color:#fff;border:none;cursor:pointer;}
pre{white-space:pre-wrap;word-break:break-all;background:rgba(0,0,0,.05);padding:1rem;border-radius:4px;}
table{width:100%;border-collapse:collapse;margin-top:1rem;}
th,td{border:1px solid #ccc;padding:.4rem;text-align:left;}
th{background:rgba(0,0,0,.05);}
</style>
</head>
<body>
<header>
<h1>DTB Doctor</h1>
<p>Intelligent Device Tree Diagnostics for retro handhelds and embedded Linux.</p>
<nav>
<a href="#upload">Identify</a>
<a href="#compare">Compare</a>
<a href="#diagnose">Diagnose</a>
<a href="#vault">Vault</a>
</nav>
</header>
<main>
<div class="card" id="upload">
<h2>Device Identification</h2>
<form id="upform" enctype="multipart/form-data">
<input type="file" name="file" accept=".dtb,.dts,.dtbo">
<button type="submit">Identify</button>
</form>
<pre id="upres"></pre>
</div>
<div class="card" id="compare">
<h2>DTB Comparison</h2>
<form id="cform" enctype="multipart/form-data">
<input type="file" name="file_a" accept=".dtb,.dts,.dtbo">
<input type="file" name="file_b" accept=".dtb,.dts,.dtbo">
<button type="submit">Compare</button>
</form>
<pre id="cres"></pre>
</div>
<div class="card" id="diagnose">
<h2>Diagnostics</h2>
<form id="dform" enctype="multipart/form-data">
<input type="file" name="file" accept=".dtb,.dts,.dtbo">
<select name="symptom"><option value="">All</option><option>audio</option><option>display</option><option>usb</option><option>controls</option><option>power</option><option>storage</option></select>
<button type="submit">Diagnose</button>
</form>
<pre id="dres"></pre>
</div>
<div class="card" id="vault">
<h2>Reference Vault</h2>
<button id="syncBtn">Sync Vault</button>
<pre id="vres"></pre>
</div>
</main>
<script>
async function postForm(url,form){const f=new FormData(form);const r=await fetch(url,{method:'POST',body:f});return r.json();}
document.getElementById('upform').onsubmit=async(e)=>{e.preventDefault();document.getElementById('upres').textContent='Working...';const j=await postForm('/api/identify',e.target);document.getElementById('upres').textContent=JSON.stringify(j,null,2);};
document.getElementById('cform').onsubmit=async(e)=>{e.preventDefault();document.getElementById('cres').textContent='Working...';const j=await postForm('/api/compare',e.target);document.getElementById('cres').textContent=JSON.stringify(j,null,2);};
document.getElementById('dform').onsubmit=async(e)=>{e.preventDefault();document.getElementById('dres').textContent='Working...';const j=await postForm('/api/diagnose',e.target);document.getElementById('dres').textContent=JSON.stringify(j,null,2);};
document.getElementById('syncBtn').onclick=async()=>{document.getElementById('vres').textContent='Syncing...';const r=await fetch('/api/sync',{method:'POST'});const j=await r.json();document.getElementById('vres').textContent=JSON.stringify(j,null,2);};
</script>
</body>
</html>"""


@app.post("/api/identify")
async def api_identify(file: UploadFile = File(...)):
    # Validate file extension (DTS disabled on public API)
    suffix = Path(file.filename or "").suffix.lower()
    if suffix not in ALLOWED_EXTENSIONS:
        if suffix == ".dts":
            raise HTTPException(status_code=400, detail="DTS compilation disabled on public API. Use CLI for DTS files.")
        raise HTTPException(status_code=400, detail=f"Invalid file type. Allowed: {', '.join(ALLOWED_EXTENSIONS)}")
    
    # Stream read with size limit - don't buffer entire file
    content = b""
    chunk_size = 1024 * 1024  # 1MB chunks
    while True:
        chunk = await file.read(chunk_size)
        if not chunk:
            break
        content += chunk
        if len(content) > MAX_FILE_SIZE:
            raise HTTPException(status_code=413, detail=f"File too large. Maximum size: {MAX_FILE_SIZE // (1024*1024)} MB")
    
    if not content:
        raise HTTPException(status_code=400, detail="Empty file")
    
    db = _db()
    with tempfile.NamedTemporaryFile(suffix=suffix, delete=False) as tmp:
        tmp.write(content)
        tmp_path = Path(tmp.name)
    try:
        results = identify_file(tmp_path, db=db)
        return {"results": [{"path": r.path, "console": r.console, "os": r.os, "score": r.score,
                             "exact": r.exact, "matching": r.matching, "notes": r.notes} for r in results]}
    finally:
        tmp_path.unlink(missing_ok=True)


@app.post("/api/compare")
async def api_compare(file_a: UploadFile = File(...), file_b: UploadFile = File(...)):
    # Validate and stream read files with size limits
    async def read_file_with_limit(file: UploadFile, file_num: int) -> tuple[bytes, str]:
        suffix = Path(file.filename or "").suffix.lower()
        if suffix not in ALLOWED_EXTENSIONS:
            if suffix == ".dts":
                raise HTTPException(status_code=400, detail=f"File {file_num}: DTS compilation disabled on public API")
            raise HTTPException(status_code=400, detail=f"File {file_num}: Invalid file type. Allowed: {', '.join(ALLOWED_EXTENSIONS)}")
        
        content = b""
        chunk_size = 1024 * 1024
        while True:
            chunk = await file.read(chunk_size)
            if not chunk:
                break
            content += chunk
            if len(content) > MAX_FILE_SIZE:
                raise HTTPException(status_code=413, detail=f"File {file_num} too large. Maximum: {MAX_FILE_SIZE // (1024*1024)} MB")
        
        if not content:
            raise HTTPException(status_code=400, detail=f"File {file_num}: Empty file")
        
        return content, suffix
    
    try:
        content_a, suffix_a = await read_file_with_limit(file_a, 1)
        content_b, suffix_b = await read_file_with_limit(file_b, 2)
    except HTTPException:
        raise
    
    with tempfile.NamedTemporaryFile(suffix=suffix_a, delete=False) as tmp_a:
        tmp_a.write(content_a)
        path_a = Path(tmp_a.name)
    with tempfile.NamedTemporaryFile(suffix=suffix_b, delete=False) as tmp_b:
        tmp_b.write(content_b)
        path_b = Path(tmp_b.name)
    try:
        result = compare_dtb_files(str(path_a), str(path_b))
        return {
            "added_nodes": [{"path": n.node_path} for n in result.added_nodes],
            "removed_nodes": [{"path": n.node_path} for n in result.removed_nodes],
            "changed_properties": [{"path": p.node_path, "prop": p.prop_name, "old": p.old_val, "new": p.new_val} for p in result.changed_properties],
            "subsystem_summary": result.subsystem_summary,
            "memory_reservations": {
                "file_a": [{"address": addr, "size": size} for addr, size in result.memory_reservations_a],
                "file_b": [{"address": addr, "size": size} for addr, size in result.memory_reservations_b],
                "changed": result.memory_reservation_changed,
            },
        }
    finally:
        path_a.unlink(missing_ok=True)
        path_b.unlink(missing_ok=True)


@app.post("/api/diagnose")
async def api_diagnose(file: UploadFile = File(...), symptom: str = Form("")):
    # Validate file extension
    suffix = Path(file.filename or "").suffix.lower()
    if suffix not in ALLOWED_EXTENSIONS:
        raise HTTPException(status_code=400, detail=f"Invalid file type. Allowed: {', '.join(ALLOWED_EXTENSIONS)}")
    
    # Read with size limit
    content = await file.read()
    if len(content) > MAX_FILE_SIZE:
        raise HTTPException(status_code=413, detail=f"File too large. Maximum size: {MAX_FILE_SIZE // (1024*1024)} MB")
    
    with tempfile.NamedTemporaryFile(suffix=suffix, delete=False) as tmp:
        tmp.write(content)
        path = Path(tmp.name)
    try:
        fdt = FDT.from_file(path)
        engine = DiagnosticEngine(fdt)
        findings = engine.run_all()
        if symptom:
            findings = [f for f in findings if f.category == symptom]
        return {"findings": [{
            "severity": f.severity,
            "confidence": f.confidence,
            "category": f.category,
            "node": f.affected_node,
            "property": f.affected_property,
            "current": f.current_value,
            "reference": f.reference_value,
            "explanation": f.explanation,
            "suggestion": f.suggestion,
            "risk": f.fix_risk,
            "type": f.finding_type,
        } for f in findings]}
    finally:
        path.unlink(missing_ok=True)


@app.post("/api/sync")
async def api_sync(admin_key: str = Form(default="")):
    """Synchronize the reference vault.
    
    SECURITY: This endpoint is disabled by default. Set DTB_DOCTOR_ADMIN_KEY
    environment variable to enable with authentication.
    """
    import os
    
    admin_key_env = os.environ.get("DTB_DOCTOR_ADMIN_KEY", "")
    if not admin_key_env:
        raise HTTPException(
            status_code=503,
            detail="Vault sync is disabled. Set DTB_DOCTOR_ADMIN_KEY to enable."
        )
    
    if admin_key != admin_key_env:
        raise HTTPException(status_code=403, detail="Invalid admin key")
    
    try:
        vault_path = vault_sync(db=_db())
        return {"status": "ok", "vault_path": str(vault_path)}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.get("/api/vault/consoles")
async def api_consoles():
    rows = _db().list_consoles()
    return {"consoles": [dict(r) for r in rows]}


@app.get("/api/vault/panels")
async def api_panels():
    rows = _db().list_panels()
    return {"panels": [dict(r) for r in rows]}
