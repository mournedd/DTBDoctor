"""FastAPI backend for DTB Doctor."""
from __future__ import annotations

import asyncio
import hmac
import os
import tempfile
from pathlib import Path
from dataclasses import asdict

from fastapi import FastAPI, File, Form, HTTPException, UploadFile, Request
from starlette.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from .compare import compare_fdt
from .db import Database
from .diagnose import DiagnosticEngine
from .dtb import DTBError, FDT
from .features import extract_features
from .identify import identify_file
from .patch import build_patch, create_hotfix_zip
from .vault import sync as vault_sync

# Security limits
MAX_FILE_SIZE = 10 * 1024 * 1024  # 10 MB
# DTS compilation disabled on public API for security (requires filesystem isolation)
ALLOWED_EXTENSIONS = {".dtb", ".dtbo"}
ALLOWED_EXTENSIONS_WITH_DTS = {".dtb", ".dts", ".dtbo"}  # For CLI with proper isolation

MAX_REQUEST_SIZE = 2 * MAX_FILE_SIZE + 65536
MAX_ACTIVE_UPLOADS = 2


class UploadLimits:
    """Limit request bodies before multipart parsing and bound concurrent work."""

    def __init__(self, app):
        self.app = app
        self.active = 0

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope["method"] != "POST":
            return await self.app(scope, receive, send)
        headers = dict(scope.get("headers", []))
        length = headers.get(b"content-length")
        limit = MAX_REQUEST_SIZE if scope["path"] == "/api/compare" else MAX_FILE_SIZE + 65536
        if scope["path"] == "/api/sync":
            limit = 65536
        if length is not None:
            try:
                declared = int(length)
                if declared < 0:
                    raise ValueError
            except ValueError:
                return await JSONResponse({"detail": "Invalid Content-Length"}, status_code=400)(scope, receive, send)
            if declared > limit:
                return await JSONResponse({"detail": "Request body too large"}, status_code=413)(scope, receive, send)
        if self.active >= MAX_ACTIVE_UPLOADS:
            return await JSONResponse({"detail": "Too many concurrent requests"}, status_code=429)(scope, receive, send)
        self.active += 1
        size = 0
        exceeded = False

        async def limited_receive():
            nonlocal size, exceeded
            message = await receive()
            if message["type"] == "http.request":
                size += len(message.get("body", b""))
                if size > limit:
                    exceeded = True
                    # Raise an HTTPException before multipart parsing consumes more.
                    raise HTTPException(status_code=413, detail="Request body too large")
            return message

        async def limited_send(message):
            # Some multipart parsers translate receive exceptions into 400.
            # Preserve the correct 413 response at the ASGI boundary.
            if exceeded and message["type"] == "http.response.start":
                message = {**message, "status": 413}
            await send(message)

        try:
            await self.app(scope, limited_receive, limited_send)
        finally:
            self.active -= 1


app = FastAPI(title="DTB Doctor", version="0.1.0")
app.add_middleware(UploadLimits)


@app.exception_handler(DTBError)
async def invalid_dtb(request: Request, exc: DTBError):
    return JSONResponse({"detail": str(exc)}, status_code=400)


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
button{background:var(--accent);color:#fff;border:none;cursor:pointer;box-sizing:border-box;}button:disabled{opacity:.6;cursor:wait;}input,select{box-sizing:border-box;} .result{margin-top:1rem;overflow-wrap:anywhere;} .result:empty{display:none;} .result details{border:1px solid #8886;border-radius:6px;margin:.5rem 0;padding:.6rem;} summary{cursor:pointer;font-weight:600;} .result ul{padding-left:1.3rem;} .muted{opacity:.8;font-size:.9rem;} .result pre{max-height:32rem;overflow:auto;} .result button{width:auto;padding:.5rem 1rem;} .result h3{margin-bottom:.4rem;} .error{color:#c24141;} @media(prefers-color-scheme:dark){.error{color:#ff9999;}}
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
<input type="file" name="file" accept=".dtb,.dtbo" required>
<button type="submit">Identify</button>
</form>
<div class="result" id="upres" aria-live="polite"></div>
</div>
<div class="card" id="compare">
<h2>DTB Comparison</h2>
<form id="cform" enctype="multipart/form-data">
<label>Original DTB (A)</label><input type="file" name="file_a" accept=".dtb,.dtbo" required>
<label>Comparison DTB (B)</label><input type="file" name="file_b" accept=".dtb,.dtbo" required>
<button type="submit">Compare</button>
</form>
<div class="result" id="cres" aria-live="polite"></div>
</div>
<div class="card" id="diagnose">
<h2>Diagnostics</h2>
<form id="dform" enctype="multipart/form-data">
<input type="file" name="file" accept=".dtb,.dtbo" required>
<select name="symptom"><option value="">All</option><option>audio</option><option>display</option><option>usb</option><option>controls</option><option>power</option><option>storage</option></select>
<button type="submit">Diagnose</button>
</form>
<div class="result" id="dres" aria-live="polite"></div>
</div>
<div class="card" id="vault">
<h2>Reference Vault</h2>
<p>Synchronise the reference vault locally with <code>dtb-doctor sync</code>.</p>
<pre id="vres"></pre>
</div>
</main>
<script>
'use strict';
function add(parent,tag,text,cls){
  const el=document.createElement(tag);
  if(text!==undefined)el.textContent=String(text);
  if(cls)el.className=cls;
  parent.append(el);
  return el;
}
function detail(parent,label){
  const el=add(parent,'details');add(el,'summary',label);return el;
}
function value(v){
  if(v===null||v===undefined)return '(absent)';
  if(v==='')return '(present, empty)';
  return typeof v==='string'?v:JSON.stringify(v);
}
function fields(parent,items){
  if(!items||!Object.keys(items).length)return;
  const ul=add(parent,'ul');
  for(const [k,v] of Object.entries(items))add(ul,'li',k+': '+value(v));
}
function raw(parent,j){
  const d=detail(parent,'Raw JSON');
  add(d,'pre',JSON.stringify(j,null,2));
  const b=add(d,'button','Download JSON');b.type='button';
  b.onclick=()=>{
    const url=URL.createObjectURL(new Blob([JSON.stringify(j,null,2)],{type:'application/json'}));
    const a=document.createElement('a');a.href=url;a.download='dtb-doctor-results.json';a.click();
    setTimeout(()=>URL.revokeObjectURL(url),1000);
  };
}
function identifyView(parent,j){
  add(parent,'h3',j.returned+' of '+j.total_candidates+' candidates');
  add(parent,'p','Scores describe similarity, not probability or flashing compatibility.','muted');
  if(!j.results.length)add(parent,'p','No matching reference found. Check whether the vault is synced.');
  for(const r of j.results){
    const d=detail(parent,(r.exact?'EXACT':r.score.toFixed(2))+' — '+r.console+' ('+r.os+')');
    d.open=r.exact;
    add(d,'p',r.path,'muted');
    fields(d,r.matching);
    for(const [k,v] of Object.entries(r.conflicting||{}))add(d,'p','Conflict: '+k+' — '+value(v.input)+' vs '+value(v.candidate),'error');
    for(const note of r.notes||[])add(d,'p',note,'muted');
  }
}
function comparisonView(parent,j){
  const metadata=p=>p==='/__symbols__'||p.startsWith('/__symbols__/')||p==='/__fixups__'||p.startsWith('/__fixups__/')||p==='/__local_fixups__'||p.startsWith('/__local_fixups__/');
  const properties=j.changed_properties.filter(p=>!metadata(p.path));
  const symbols=j.changed_properties.filter(p=>metadata(p.path));
  add(parent,'h3',j.added_nodes.length+' added nodes · '+j.removed_nodes.length+' removed nodes · '+j.changed_properties.length+' property changes');
  add(parent,'p',properties.length+' non-symbol property changes; '+symbols.length+' overlay/symbol metadata changes. Metadata may matter to overlays; do not assume it is safe to discard.','muted');
  add(parent,'p','Values are raw hex or resolved reference paths. Node renames may appear as additions and removals. Differences alone are not faults.','muted');
  for(const [label,nodes] of [['Added nodes',j.added_nodes],['Removed nodes',j.removed_nodes]]){
    if(nodes.length){const d=detail(parent,label+' ('+nodes.length+')');const ul=add(d,'ul');for(const n of nodes)add(ul,'li',n.path);}
  }
  if(j.memory_reservations.changed)add(parent,'p','Memory reservation map differs. Review raw JSON.','error');
  const summary=detail(parent,'Subsystem summary');
  for(const [name,changes] of Object.entries(j.subsystem_summary||{}))add(summary,'p',name+': '+changes.length);
  for(const [label,rows] of [['Property differences',properties],['Overlay/symbol metadata',symbols]]){
    if(!rows.length)continue;
    const d=detail(parent,label+' ('+rows.length+')');
    for(const p of rows){
      const item=detail(d,p.path+' — '+p.prop);
      add(item,'p','A: '+value(p.old));add(item,'p','B: '+value(p.new));
    }
  }
}
function diagnoseView(parent,j){
  add(parent,'h3',j.findings.length+' findings');
  add(parent,'p','Configuration observations are not confirmed hardware faults.','muted');
  if(!j.findings.length)add(parent,'p','No matching findings. This does not establish that the hardware works.');
  for(const f of j.findings){
    const d=detail(parent,f.severity.toUpperCase()+' — '+f.category+' — '+f.node);
    d.open=f.severity!=='info';
    add(d,'p',f.explanation);
    add(d,'p','Property: '+f.property+' · Current: '+value(f.current));
    if(f.reference!=='<missing>')add(d,'p','Reference: '+value(f.reference));
    add(d,'p',f.suggestion);
    add(d,'p','Confidence: '+f.confidence+' · Risk: '+f.risk+' · '+f.type,'muted');
  }
}
function bind(formId,resultId,url,render){
  const form=document.getElementById(formId),out=document.getElementById(resultId),button=form.querySelector('button');
  form.onsubmit=async e=>{
    e.preventDefault();if(button.disabled)return;
    button.disabled=true;out.replaceChildren();add(out,'p','Working...');
    try{
      const response=await fetch(url,{method:'POST',body:new FormData(form)});
      const j=await response.json();
      if(!response.ok)throw new Error(typeof j.detail==='string'?j.detail:JSON.stringify(j.detail||j));
      out.replaceChildren();render(out,j);raw(out,j);
    }catch(err){
      out.replaceChildren();add(out,'p','Request failed: '+err.message,'error');
    }finally{button.disabled=false;}
  };
}
bind('upform','upres','/api/identify',identifyView);
bind('cform','cres','/api/compare',comparisonView);
bind('dform','dres','/api/diagnose',diagnoseView);
</script>
</body>
</html>"""


def _read_upload(file: UploadFile) -> tuple[bytes, str]:
    suffix = Path(file.filename or "").suffix.lower()
    if suffix not in ALLOWED_EXTENSIONS:
        raise HTTPException(status_code=400, detail="Invalid file type. Allowed: .dtb, .dtbo. DTS compilation is disabled.")
    # Sync endpoint functions run in Starlette's worker pool. One bounded read
    # avoids repeated byte copies and event-loop blocking.
    content = file.file.read(MAX_FILE_SIZE + 1)
    if len(content) > MAX_FILE_SIZE:
        raise HTTPException(status_code=413, detail="File too large")
    if not content:
        raise HTTPException(status_code=400, detail="Empty file")
    return content, suffix


@app.post("/api/identify")
def api_identify(file: UploadFile = File(...)):
    content, suffix = _read_upload(file)
    FDT.parse(content)
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / ("input" + suffix)
        path.write_bytes(content)
        db = _db()
        try:
            results = identify_file(path, db=db)
            shown = results[:max(20, sum(r.exact for r in results))]
            return {"results": [asdict(r) for r in shown], "total_candidates": len(results),
                    "returned": len(shown), "score_type": "heuristic_similarity"}
        finally:
            db.close()


@app.post("/api/compare")
def api_compare(file_a: UploadFile = File(...), file_b: UploadFile = File(...)):
    a, _ = _read_upload(file_a)
    b, _ = _read_upload(file_b)
    result = compare_fdt(FDT.parse(a), FDT.parse(b))
    return {
        "added_nodes": [{"path": n.node_path} for n in result.added_nodes],
        "removed_nodes": [{"path": n.node_path} for n in result.removed_nodes],
        "changed_properties": [{"path": p.node_path, "prop": p.prop_name,
                                "old": p.old_val, "new": p.new_val} for p in result.changed_properties],
        "subsystem_summary": result.subsystem_summary,
        "memory_reservations": {
            "file_a": [{"address": a, "size": s} for a, s in result.memory_reservations_a],
            "file_b": [{"address": a, "size": s} for a, s in result.memory_reservations_b],
            "changed": result.memory_reservation_changed,
        },
    }


@app.post("/api/diagnose")
def api_diagnose(file: UploadFile = File(...), symptom: str = Form("")):
    if symptom not in ("", "audio", "display", "usb", "controls", "power", "storage"):
        raise HTTPException(status_code=400, detail="Invalid symptom")
    content, _ = _read_upload(file)
    findings = DiagnosticEngine(FDT.parse(content)).run_all()
    if symptom:
        findings = [f for f in findings if f.category == symptom]
    return {"findings": [{
        "severity": f.severity, "confidence": f.confidence, "category": f.category,
        "node": f.affected_node, "property": f.affected_property,
        "current": f.current_value, "reference": f.reference_value,
        "explanation": f.explanation, "suggestion": f.suggestion,
        "risk": f.fix_risk, "type": f.finding_type,
    } for f in findings]}


_sync_lock = asyncio.Lock()


def _sync_vault():
    db = _db()
    try:
        vault_sync(db=db)
        return {"status": "ok"}
    finally:
        db.close()


@app.post("/api/sync")
async def api_sync(admin_key: str = Form(default="")):
    key = os.environ.get("DTB_DOCTOR_ADMIN_KEY", "")
    if not key:
        raise HTTPException(status_code=503, detail="Vault sync is disabled. Use the CLI.")
    if not hmac.compare_digest(admin_key.encode("utf-8"), key.encode("utf-8")):
        raise HTTPException(status_code=403, detail="Invalid admin key")
    if _sync_lock.locked():
        raise HTTPException(status_code=409, detail="Vault sync already in progress")
    async with _sync_lock:
        try:
            return await run_in_threadpool(_sync_vault)
        except Exception:
            raise HTTPException(status_code=500, detail="Vault sync failed. Check server logs.")


@app.get("/api/vault/consoles")
def api_consoles():
    db = _db()
    try:
        return {"consoles": [dict(r) for r in db.list_consoles()]}
    finally:
        db.close()


@app.get("/api/vault/panels")
def api_panels():
    db = _db()
    try:
        return {"panels": [dict(r) for r in db.list_panels()]}
    finally:
        db.close()
