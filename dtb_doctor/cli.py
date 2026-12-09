"""DTB Doctor CLI."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import __version__
from .compare import compare_dtb_files
from .db import Database
from .diagnose import DiagnosticEngine
from .dtb import DTC, FDT
from .features import extract_features
from .identify import identify_file
from .patch import build_patch, create_hotfix_zip
from .vault import clone_or_update, sync, verify_sha256sums


def _json_default(obj):
    from dataclasses import asdict
    if hasattr(obj, "__dataclass_fields__"):
        return asdict(obj)
    raise TypeError


def _identify(args):
    results = identify_file(args.file)
    total = len(results)
    exact_count = sum(r.exact for r in results)
    if not args.all:
        results = results[:max(args.limit, exact_count)]
    if args.json:
        print(json.dumps({"results": results, "total_candidates": total, "returned": len(results),
                          "score_type": "heuristic_similarity"}, default=_json_default))
    else:
        if not results:
            print("No matches found.")
            return
        print(f"Found {total} candidate(s) for {args.file}; showing {len(results)}:")
        print("Scores are heuristic similarity, not probabilities or flashing recommendations.")
        for r in results:
            mark = "EXACT" if r.exact else f"{r.score:.2f}"
            print(f"  [{mark}] {r.console} ({r.os}) — {r.path}")
            for k, v in r.matching.items():
                print(f"      {k}: {v}")
            for k, v in r.conflicting.items():
                print(f"      CONFLICT {k}: {v['input']} vs {v['candidate']}")
            for note in r.notes:
                print(f"      NOTE: {note}")
        if total > len(results):
            print(f"Use --all for the remaining {total - len(results)} candidates.")


def _inspect(args):
    fdt = FDT.from_file(args.file)
    feats = extract_features(fdt)
    if args.json:
        print(json.dumps(feats, indent=2))
    else:
        print(f"File: {args.file}")
        print(f"Model: {feats.get('model')}")
        print(f"Compatible: {feats.get('compatible')}")
        print(f"SoC: {feats.get('soc')}")
        print(f"Panel: {feats.get('panel_compatible')}")
        print(f"Resolution: {feats.get('resolution')}")
        print(f"PMIC: {feats.get('pmic')}")
        print(f"Joypad: {feats.get('joypad_compatible')}")
        print(f"WiFi: {feats.get('wifi_chip')}")
        print(f"Audio codecs: {', '.join(feats.get('audio_codecs', []))}")
        print(f"USB compatibles: {', '.join(feats.get('usb_compatibles', []))}")
        print(f"Nodes: {feats.get('node_count')}, Phandles: {feats.get('phandle_count')}")


def _compare(args):
    result = compare_dtb_files(args.file_a, args.file_b)
    if args.json:
        data = {
            "added_nodes": [{"path": n.node_path, "type": n.diff_type} for n in result.added_nodes],
            "removed_nodes": [{"path": n.node_path, "type": n.diff_type} for n in result.removed_nodes],
            "changed_properties": [{"path": p.node_path, "prop": p.prop_name, "old": p.old_val, "new": p.new_val} for p in result.changed_properties],
            "subsystem_summary": result.subsystem_summary,
            "memory_reservations": {
                "file_a": [{"address": addr, "size": size} for addr, size in result.memory_reservations_a],
                "file_b": [{"address": addr, "size": size} for addr, size in result.memory_reservations_b],
                "changed": result.memory_reservation_changed,
            },
        }
        print(json.dumps(data, indent=2, default=_json_default))
    else:
        print(f"Comparing {args.file_a} vs {args.file_b}")
        print(f"Added nodes: {len(result.added_nodes)}")
        print(f"Removed nodes: {len(result.removed_nodes)}")
        print(f"Changed properties: {len(result.changed_properties)}")
        if result.memory_reservation_changed:
            print(f"Memory reservations CHANGED:")
            print(f"  File A: {len(result.memory_reservations_a)} regions")
            print(f"  File B: {len(result.memory_reservations_b)} regions")
        for subsys, items in result.subsystem_summary.items():
            print(f"\n  [{subsys}]")
            for item in items[:10]:
                print(f"    {item}")
            if len(items) > 10:
                print(f"    ... and {len(items) - 10} more")


def _diagnose(args):
    fdt = FDT.from_file(args.file)
    ref_fdt = None
    if args.reference:
        ref_fdt = FDT.from_file(args.reference)
    engine = DiagnosticEngine(fdt, ref_fdt)
    findings = engine.run_all()
    if args.symptom:
        findings = [f for f in findings if f.category == args.symptom]
    if args.json:
        print(json.dumps({"findings": findings}, indent=2, default=_json_default))
    else:
        print(f"Diagnostic findings for {args.file}: {len(findings)}")
        for f in findings:
            print(f"\n[{f.severity.upper()}] {f.category} | {f.confidence} confidence")
            print(f"  Node: {f.affected_node} — {f.affected_property}")
            print(f"  Current: {f.current_value}")
            if f.reference_value != "<missing>":
                print(f"  Reference: {f.reference_value}")
            print(f"  Explanation: {f.explanation}")
            print(f"  Suggestion: {f.suggestion}")
            print(f"  Risk: {f.fix_risk} | Type: {f.finding_type}")


def _report(args):
    from .report import analyse_boot_report
    result = analyse_boot_report(Path(args.archive), symptom=args.symptom, all_findings=args.verbose)
    if result.get("status") == "error":
        if args.json:
            print(json.dumps(result, indent=2))
        else:
            print(f"Report analysis failed: {result.get('error')}")
        raise SystemExit(1)
    if args.json:
        print(json.dumps(result, indent=2))
    else:
        print(f"Boot report: {args.archive}")
        print(f"Files found: {result.get('files_found', [])}")
        print(f"Logs analysed: {result.get('files_analysed', [])}")
        for f in result.get("findings", []):
            if not args.verbose and f.get("finding_type") == "policy_audit":
                continue
            context = " (previous log)" if f.get("previous_boot") else ""
            print(f"\n[{f['severity'].upper()}] {f.get('file', f['source'])}:{f.get('line_number', '?')} | {f['category']}{context}")
            if f.get("occurrences", 1) > 1:
                print(f"  Repeated {f['occurrences']} times")
            print(f"  {f['line']}")
            if f.get("explanation"):
                print(f"  {f['explanation']}")
        audit_count = result.get("summary", {}).get("selinux", {}).get("policy_audits", 0)
        if audit_count and not args.verbose:
            print(f"\nSELinux: {audit_count} permissive audit records summarised; these do not prove blocked access. Use --verbose for details.")
        if result.get("omitted_findings"):
            print(f"\nAdditional unique findings omitted by output limit: {result['omitted_findings']} (use --verbose)")
        if args.symptom:
            count = result.get("symptom_faults", 0)
            print(f"\n{args.symptom.upper()}: {count} direct warning/error findings in recognised logs.")
            if not count:
                print("  No direct logged fault identified. Runtime checks are still required.")
        if not result.get("findings"):
            print("\nNo matching log faults found; this does not prove that hardware works.")
        print("\nSuggested diagnostic commands (run on target device):")
        for cmd in result.get("diagnostic_commands", []):
            print(f"  {cmd}")


def _patch(args):
    with open(args.recipe, "r", encoding="utf-8") as f:
        recipe = json.load(f)
    result = build_patch(Path(args.file), recipe)
    
    # Check all validation stages - fail closed
    validation = result.get("validation", {})
    errors = []
    
    if not validation.get("compile_ok"):
        errors.append("Patch compilation failed")
    if not validation.get("decompile_ok"):
        errors.append("Decompile verification failed")
    if not validation.get("semantic_check_ok"):
        errors.append("Semantic validation failed - unexpected property changes detected")
    if validation.get("errors"):
        errors.extend(validation["errors"])
    if validation.get("memory_reservations_changed"):
        errors.append("Memory reservations changed - not allowed")
    if validation.get("nodes_added", 0) > 0:
        errors.append(f"Unexpected nodes added: {validation['nodes_added']}")
    if validation.get("nodes_removed", 0) > 0:
        errors.append(f"Unexpected nodes removed: {validation['nodes_removed']}")
    
    print("Validation report:")
    print(json.dumps(validation, indent=2))
    
    if errors:
        print("\nERROR: Patch validation FAILED:")
        for err in errors:
            print(f"  - {err}")
        print("\nPatch export DISABLED. Fix validation errors before exporting.")
        print("WARNING: Automatic patch exports are disabled by default until safety tests pass.")
        sys.exit(1)
    
    # Export disabled by default - user must explicitly request
    if not getattr(args, 'force_export', False):
        print("\nPatch validation PASSED.")
        print("NOTE: Automatic export is disabled by default. Use --force-export to generate hotfix ZIP.")
        print("WARNING: Patches are experimental. Test on non-critical hardware first.")
        sys.exit(0)
    
    out = Path(args.out) if args.out else Path("hotfix.zip")
    create_hotfix_zip(Path(args.file), result["patched_dtb"], result["validation"], out)
    print(f"\nHotfix written to {out}")
    if result.get("diff_text"):
        print("\nDTS diff:")
        print(result["diff_text"])


def _validate(args):
    if not DTC.available():
        print("dtc not available")
        sys.exit(1)
    ok = DTC.validate(args.file)
    print("Valid" if ok else "Invalid")
    sys.exit(0 if ok else 1)


def _serve(args):
    import uvicorn
    from .api import app
    uvicorn.run(app, host=args.host, port=args.port)


def _sync(args):
    vault_path = sync(force=args.force)
    ok, bad = verify_sha256sums(vault_path)
    print(f"Vault synced at {vault_path}")
    print(f"SHA256 verified: {len(ok)} OK, {len(bad)} BAD/MISSING")
    if bad:
        for b in bad[:10]:
            print(f"  BAD: {b}")


def main(argv: list[str] | None = None):
    parser = argparse.ArgumentParser(prog="dtb-doctor", description="DTB Doctor — Intelligent Device Tree Diagnostics")
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    def add_json(p):
        p.add_argument("--json", action="store_true", help="Output JSON")
        return p

    p_sync = add_json(sub.add_parser("sync", help="Sync reference vault"))
    p_sync.add_argument("--force", action="store_true", help="Force full resync")
    p_sync.set_defaults(func=_sync)

    p_identify = add_json(sub.add_parser("identify", help="Identify hardware from DTB"))
    p_identify.add_argument("file")
    p_identify.add_argument("--limit", type=int, choices=range(1, 1001), metavar="N", default=20, help="Maximum approximate results shown (default: 20; exact matches always included)")
    p_identify.add_argument("--all", action="store_true", help="Show all candidates")
    p_identify.set_defaults(func=_identify)

    p_inspect = add_json(sub.add_parser("inspect", help="Inspect DTB features"))
    p_inspect.add_argument("file")
    p_inspect.set_defaults(func=_inspect)

    p_compare = add_json(sub.add_parser("compare", help="Compare two DTBs"))
    p_compare.add_argument("file_a")
    p_compare.add_argument("file_b")
    p_compare.set_defaults(func=_compare)

    p_diagnose = add_json(sub.add_parser("diagnose", help="Diagnose DTB problems"))
    p_diagnose.add_argument("file")
    p_diagnose.add_argument("--symptom", choices=["audio", "display", "usb", "controls", "power", "storage"])
    p_diagnose.add_argument("--reference", help="Reference DTB for comparison")
    p_diagnose.set_defaults(func=_diagnose)

    p_report = add_json(sub.add_parser("report", help="Analyse boot report archive"))
    p_report.add_argument("archive")
    p_report.add_argument("--verbose", action="store_true", help="Show every unique finding, including permissive policy audits")
    p_report.add_argument("--symptom", choices=["audio", "display", "usb", "controls", "power", "storage", "wireless"], help="Include targeted diagnostic commands even if the logs contain no matching fault")
    p_report.set_defaults(func=_report)

    p_patch = add_json(sub.add_parser("patch", help="Generate patch from recipe"))
    p_patch.add_argument("file")
    p_patch.add_argument("--recipe", required=True)
    p_patch.add_argument("--out", default="hotfix.zip")
    p_patch.add_argument("--force-export", action="store_true", help="Export hotfix ZIP if validation passes (disabled by default)")
    p_patch.set_defaults(func=_patch)

    p_validate = sub.add_parser("validate", help="Validate DTB")
    p_validate.add_argument("file")
    p_validate.set_defaults(func=_validate)

    p_serve = sub.add_parser("serve", help="Start web UI")
    p_serve.add_argument("--host", default="127.0.0.1")
    p_serve.add_argument("--port", type=int, default=8000)
    p_serve.set_defaults(func=_serve)

    args = parser.parse_args(argv)
    args.json = getattr(args, "json", False) or False
    args.func(args)


if __name__ == "__main__":
    main()
