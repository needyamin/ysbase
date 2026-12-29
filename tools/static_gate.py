#!/usr/bin/env python3
"""YSBASE static-analysis gate (M1, ISO/IEC 5055-aligned categories).

Runs locally or in CI:
  1. spid3r check --json --strict-types --deny-warnings on every .matrix file
     (regular diagnostics are blocking; strict-types findings are advisory)
  2. token-based cyclomatic-complexity hotspot scan of src/**/*.matrix
     (heuristic; blocks only if any function exceeds --max-complexity)
  3. secret scan over repo text files (private keys, cloud tokens, generic
     secret assignments; test sentinels are allowlisted explicitly)
  4. dependency audit: zero third-party packages (spid3r list/audit) and all
     module imports resolve inside this repository or the Spid3r stdlib
  5. formatting advisory: spid3r fmt --check over src/**/*.matrix

Outputs:
  docs/quality/static_report.json
  docs/quality/STATIC_ANALYSIS.md

Exit code 0 only if every blocking check passes.
"""

from __future__ import annotations

import argparse
import collections
import datetime as dt
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_JSON = ROOT / "docs" / "quality" / "static_report.json"
DEFAULT_MD = ROOT / "docs" / "quality" / "STATIC_ANALYSIS.md"

# Files that cannot be checked on the desktop target because they import a
# target-specific stdlib module. They are checked on that target instead.
PLATFORM_EXCLUDED = {
    "src/platform/yamos_adapter.matrix": "requires YamOS stdlib module `yamos`; verified on x86_64-unknown-yamos (yamos_qemu.md: 15/15 suites)",
}

# Deliberate canary string used by tools/e2e/overload_e2e.py to prove query
# text is never leaked into overload/error logs.
SECRET_ALLOWLIST = {
    ("tools/e2e/overload_e2e.py", "SUPER_SECRET_TOKEN_XYZ_98765"): "test canary asserting zero secret leak in error paths",
    ("tools/run_resp_client_matrix.py", "s3cret"): "ephemeral localhost RESP ACL test-server fixture password (--resp-requirepass)",
    ("tools/run_resp_client_matrix.py", "ropass"): "ephemeral localhost RESP ACL read-only test user fixture password (--resp-ro-user)",
}

SECRET_PATTERNS = {
    "private_key": re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
    "aws_access_key": re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    "github_token": re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{36}\b"),
    "openai_key": re.compile(r"\bsk-[A-Za-z0-9]{20,}\b"),
    "slack_token": re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{10,}\b"),
    "generic_secret": re.compile(r"(?i)\b(?:password|passwd|secret|api[_-]?key|auth[_-]?token)\b\s*[:=]\s*[\"']([^\"']{6,})[\"']"),
}

SCAN_DIRS = ("src", "tests", "tools", "benchmarks", "docs", "deploy", ".github")
SCAN_ROOT_FILES = ("README.md", "AGENTS.md", "masterplan.html", "spider.toml", "spid3r.ini")
SCAN_EXTS = {".matrix", ".py", ".md", ".html", ".yml", ".yaml", ".toml", ".ini", ".json", ".txt", ".sql", ".go", ".js", ".java", ".service", ".sh"}

FN_RE = re.compile(r"^\s*(?:(?:public|private|static|export|pub)\s+)*fn\s+([A-Za-z_][A-Za-z0-9_]*)\s*\(")
DEC_RE = re.compile(r"\b(if|while|for|and|or|match|case)\b")

ISO5055_MAP = {
    "spid3r check (errors)": ("Reliability / Maintainability", "syntax, name resolution, type and semantic errors block execution"),
    "spid3r lints (--deny-warnings)": ("Maintainability / Security", "unused imports/variables, unreachable code, unsanitized log output, shared mutable capture, unhoisted loop work, result-in-string, builtin shadow"),
    "strict-types (advisory)": ("Reliability / Maintainability", "missing explicit type annotations on public API surface (E1300 strict-types)"),
    "complexity hotspots (heuristic)": ("Maintainability", "functions with high decision-point counts are harder to test and modify"),
    "secret scan": ("Security", "hard-coded credentials / private keys in repository files"),
    "dependency audit": ("Security / Supply chain", "third-party package inventory and module-origin verification"),
    "formatting (advisory)": ("Maintainability", "canonical formatter conformance"),
}


def utc_now() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc).replace(microsecond=0)


def find_spid3r(explicit: str | None) -> Path:
    exe = "spid3r.exe" if os.name == "nt" else "spid3r"
    cands: list[Path] = []
    if explicit:
        cands.append(Path(explicit))
    env = os.environ.get("SPID3R_BIN", "").strip()
    if env:
        cands.append(Path(env))
    cands.extend([
        ROOT.parent / "spid3r" / "target" / "release" / exe,
        ROOT / "spid3r-src" / "target" / "release" / exe,
        ROOT / "spid3r" / "target" / "release" / exe,
    ])
    which = shutil.which("spid3r")
    if which:
        cands.append(Path(which))
    for c in cands:
        if c.is_file():
            return c
    raise FileNotFoundError("spid3r binary not found; pass --spid3r or set SPID3R_BIN")


def run(cmd: list[str], timeout: int = 120) -> tuple[int, str, str]:
    try:
        p = subprocess.run(cmd, cwd=str(ROOT), capture_output=True, text=True, timeout=timeout)
        return p.returncode, p.stdout or "", p.stderr or ""
    except subprocess.TimeoutExpired:
        return 124, "", "timeout"


def collect_matrix_files() -> list[str]:
    files = []
    for pat in ("src/**/*.matrix", "tests/**/*.matrix", "benchmarks/*.matrix"):
        files.extend(str(p.relative_to(ROOT)).replace("\\", "/") for p in ROOT.glob(pat))
    return sorted(set(files))


def check_files(spid3r: Path, files: list[str]) -> dict:
    checked, excluded, findings, strict = [], [], [], []
    for rel in files:
        if rel in PLATFORM_EXCLUDED:
            excluded.append({"file": rel, "reason": PLATFORM_EXCLUDED[rel]})
            continue
        rc, out, err = run([str(spid3r), "check", rel, "--json", "--strict-types"], timeout=60)
        try:
            data = json.loads(out.strip() or "{}")
        except json.JSONDecodeError:
            data = {}
        diags = data.get("diagnostics", [])
        if not diags and rc != 0:
            findings.append({"file": rel, "severity": "error", "code": "CHECK_FAILED", "message": (err or out).strip()[:300]})
            checked.append(rel)
            continue
        file_regular = []
        file_strict = []
        for d in diags:
            msg = str(d.get("message", ""))
            entry = {
                "file": d.get("file", rel),
                "line": d.get("line"),
                "severity": d.get("severity"),
                "code": d.get("code"),
                "lint": d.get("lint"),
                "message": msg[:240],
            }
            if msg.startswith("strict-types:"):
                file_strict.append(entry)
            else:
                file_regular.append(entry)
        if (
            rel == "src/console/desktop.matrix"
            and file_regular
            and all(e.get("code") == "E1301" and "gui_" in e.get("message", "") for e in file_regular)
        ):
            excluded.append({"file": rel, "reason": "requires Spid3r --features gui (desktop target; verified on Windows CI)"})
            continue
        checked.append(rel)
        strict.extend(file_strict)
        findings.extend(file_regular)
    return {"checked": checked, "excluded": excluded, "findings": findings, "strict_types": strict}


def complexity_scan() -> dict:
    funcs = []
    for f in sorted(ROOT.glob("src/**/*.matrix")):
        cur = None
        score = 1
        start = 0
        for i, ln in enumerate(f.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
            m = FN_RE.match(ln)
            if m:
                if cur:
                    funcs.append((score, cur, str(f.relative_to(ROOT)).replace("\\", "/"), start))
                cur, score, start = m.group(1), 1, i
            elif cur is not None:
                s = re.sub(r"//.*", "", ln)
                s = re.sub(r'"[^"]*"', "", s)
                score += len(DEC_RE.findall(s))
        if cur:
            funcs.append((score, cur, str(f.relative_to(ROOT)).replace("\\", "/"), start))
    funcs.sort(key=lambda x: (-x[0], x[2], x[3]))
    scores = [x[0] for x in funcs]
    return {
        "functions": len(funcs),
        "max": scores[0] if scores else 0,
        "median": scores[len(scores) // 2] if scores else 0,
        "over_60": sum(1 for s in scores if s > 60),
        "over_100": sum(1 for s in scores if s > 100),
        "top": [{"complexity": s, "function": n, "file": f, "line": l} for s, n, f, l in funcs[:15]],
        "method": "token-based decision-point count (if/while/for/and/or/match/case) + 1 per function; comments and string literals stripped",
    }


def secret_scan() -> dict:
    hits, allowlisted, scanned = [], [], 0
    files: list[Path] = []
    for d in SCAN_DIRS:
        base = ROOT / d
        if base.is_dir():
            files.extend(p for p in base.rglob("*") if p.is_file())
    for name in SCAN_ROOT_FILES:
        p = ROOT / name
        if p.is_file():
            files.append(p)
    for p in files:
        if p.suffix.lower() not in SCAN_EXTS:
            continue
        if any(part in ("__pycache__", "vendor") for part in p.parts):
            continue
        rel = str(p.relative_to(ROOT)).replace("\\", "/")
        try:
            txt = p.read_text(encoding="utf-8", errors="replace")
        except Exception:
            continue
        scanned += 1
        for name, rx in SECRET_PATTERNS.items():
            for m in rx.finditer(txt):
                val = m.group(1) if m.groups() else m.group(0)
                key = (rel, val)
                rec = {"pattern": name, "file": rel, "line": txt.count("\n", 0, m.start()) + 1, "match": val[:60]}
                if key in SECRET_ALLOWLIST:
                    rec["reason"] = SECRET_ALLOWLIST[key]
                    allowlisted.append(rec)
                else:
                    hits.append(rec)
    return {"files_scanned": scanned, "findings": hits, "allowlisted": allowlisted}


def _stdlib_roots(spid3r: Path) -> list[Path]:
    roots = []
    resolved = spid3r.resolve()
    cands = [
        resolved.parent / "stdlib",
        resolved.parents[1] / "stdlib" if len(resolved.parents) >= 2 else None,
        resolved.parents[2] / "stdlib" if len(resolved.parents) >= 3 else None,
        ROOT.parent / "spid3r" / "stdlib",
        ROOT / "spid3r-src" / "stdlib",
    ]
    for cand in cands:
        if cand is not None and cand.is_dir():
            r = cand.resolve()
            if r not in roots:
                roots.append(r)
    return roots


def dependency_audit(spid3r: Path) -> dict:
    rc_list, out_list, _ = run([str(spid3r), "list", "--json"])
    try:
        packages = json.loads(out_list or "[]")
    except json.JSONDecodeError:
        packages = None
    rc_audit, out_audit, _ = run([str(spid3r), "audit", "--json"])
    try:
        audit = json.loads(out_audit or "{}")
    except json.JSONDecodeError:
        audit = {"ok": False, "raw": out_audit[:200]}
    rc_mod, out_mod, _ = run([str(spid3r), "modules", "src/main.matrix"])
    stdlib_roots = _stdlib_roots(spid3r)
    origins = collections.Counter()
    classifications = collections.Counter()
    external = []
    stdlib_files = []
    for ln in out_mod.splitlines():
        parts = ln.split("\t")
        if len(parts) >= 2:
            origin, path = parts[0].strip(), parts[1].strip()
            origins[origin] += 1
            if origin == "embedded" or path.startswith("<stdlib>/") or path.startswith("<stdlib>\\"):
                classifications["spid3r_stdlib"] += 1
                stdlib_files.append(path)
                continue
            try:
                resolved = Path(path).resolve()
            except Exception:
                resolved = None
            if resolved is not None and resolved.is_relative_to(ROOT.resolve()):
                classifications["repo"] += 1
            elif resolved is not None and any(resolved.is_relative_to(r) for r in stdlib_roots):
                classifications["spid3r_stdlib"] += 1
                stdlib_files.append(str(resolved))
            else:
                classifications["external"] += 1
                external.append(path)
    return {
        "third_party_packages": packages,
        "zero_third_party": packages == [],
        "audit": audit,
        "audit_ok": bool(audit.get("ok")) and rc_audit == 0,
        "entry_modules": sum(origins.values()),
        "module_origins": dict(origins),
        "module_classes": dict(classifications),
        "spid3r_stdlib_files": stdlib_files,
        "stdlib_roots": [str(r) for r in stdlib_roots],
        "modules_outside_repo": external,
        "modules_rc": rc_mod,
    }


def fmt_advisory(spid3r: Path) -> dict:
    files = sorted(ROOT.glob("src/**/*.matrix"))
    formatted, unformatted = 0, []
    for f in files:
        rc, out, _ = run([str(spid3r), "fmt", "--check", str(f.relative_to(ROOT))], timeout=30)
        if rc == 0:
            formatted += 1
        else:
            unformatted.append(str(f.relative_to(ROOT)).replace("\\", "/"))
    return {"files": len(files), "formatted": formatted, "unformatted_count": len(unformatted), "unformatted_sample": unformatted[:12]}


def write_markdown(path: Path, report: dict) -> None:
    s = report
    lines = [
        "# YSBASE Static Analysis Report (M1)",
        "",
        f"- **Generated (UTC):** `{s['generated_at_utc']}`",
        f"- **Spid3r:** `{s['spid3r_version']}`",
        f"- **Gate:** **{s['gate']['verdict']}** — blocking findings: {s['gate']['blocking_findings']}",
        "- **ISO/IEC 5055 mapping:** reliability, security, performance efficiency and maintainability weakness categories (see §4).",
        "",
        "## 1. Spid3r check + lints",
        "",
        f"- Files checked: **{len(s['check']['checked'])}** · platform-excluded: **{len(s['check']['excluded'])}**",
        f"- Regular diagnostics (blocking, `--deny-warnings` semantics): **{len(s['check']['findings'])}**",
        f"- Strict-types diagnostics (advisory, E1300): **{len(s['check']['strict_types'])}** across "
        f"**{len({d['file'] for d in s['check']['strict_types']})}** files",
        "",
    ]
    if s["check"]["excluded"]:
        lines.append("| Platform-excluded file | Reason |")
        lines.append("| :--- | :--- |")
        for e in s["check"]["excluded"]:
            lines.append(f"| `{e['file']}` | {e['reason']} |")
        lines.append("")
    if s["check"]["findings"]:
        lines.append("| File | Line | Severity | Code | Lint | Message |")
        lines.append("| :--- | ---: | :--- | :--- | :--- | :--- |")
        for d in s["check"]["findings"][:50]:
            lines.append(f"| `{d['file']}` | {d.get('line') or ''} | {d['severity']} | {d['code']} | {d.get('lint') or ''} | {str(d['message']).replace('|', '/')[:140]} |")
        lines.append("")

    c = s["complexity"]
    lines.extend([
        "## 2. Complexity hotspots (heuristic, advisory except hard ceiling)",
        "",
        f"- Method: {c['method']}",
        f"- Functions analysed: **{c['functions']}** · median: {c['median']} · max: **{c['max']}** (ceiling {s['thresholds']['max_complexity']})",
        f"- Functions > 60: **{c['over_60']}** · > 100: **{c['over_100']}** (tracked for M4/M5 refactoring; not blocking)",
        "",
        "| Complexity | Function | File | Line |",
        "| ---: | :--- | :--- | ---: |",
    ])
    for t in c["top"]:
        lines.append(f"| {t['complexity']} | `{t['function']}` | `{t['file']}` | {t['line']} |")

    sec = s["secrets"]
    lines.extend([
        "",
        "## 3. Secret scan",
        "",
        f"- Files scanned: **{sec['files_scanned']}** · findings: **{len(sec['findings'])}** · allowlisted test sentinels: **{len(sec['allowlisted'])}**",
    ])
    for a in sec["allowlisted"]:
        lines.append(f"- Allowlisted: `{a['file']}:{a['line']}` ({a['pattern']}) — {a.get('reason', '')}")
    for h in sec["findings"]:
        lines.append(f"- **FINDING:** `{h['file']}:{h['line']}` ({h['pattern']}) `{h['match']}`")

    dep = s["dependencies"]
    lines.extend([
        "",
        "## 4. Dependency & supply-chain audit",
        "",
        f"- Third-party packages (`spid3r list --json`): **{dep['third_party_packages']}** (zero third-party = {dep['zero_third_party']})",
        f"- `spid3r audit --json`: ok = **{dep['audit_ok']}** · checked = {dep['audit'].get('checked')} · findings = {dep['audit'].get('findings')}",
        f"- `src/main.matrix` module graph: {dep['entry_modules']} modules, origins {dep['module_origins']}, classes {dep.get('module_classes', {})}, external modules: {len(dep['modules_outside_repo'])}",
        f"- Spid3r stdlib modules linked into the graph: {', '.join('`' + Path(p).name + '`' for p in dep.get('spid3r_stdlib_files', [])) or 'none'}",
        "",
        "## 5. Formatting advisory",
        "",
        f"- `spid3r fmt --check` on `src/**/*.matrix`: **{s['formatting']['formatted']} / {s['formatting']['files']}** files canonically formatted; {s['formatting']['unformatted_count']} differ (advisory, not blocking — baseline predates canonical formatting).",
        "",
        "## 6. ISO/IEC 5055 category mapping",
        "",
        "| Check | ISO/IEC 5055 weakness category | Rationale |",
        "| :--- | :--- | :--- |",
    ])
    for k, (cat, why) in ISO5055_MAP.items():
        lines.append(f"| {k} | {cat} | {why} |")
    lines.extend([
        "",
        "## 7. Reproduce",
        "",
        "```bash",
        "python tools/static_gate.py",
        "```",
        "",
        "> Blocking: regular `spid3r check` diagnostics (errors and warnings), secret-scan findings after explicit allowlist, dependency audit failure, any function above the complexity ceiling. Advisory: strict-types readiness, complexity hotspots > 60, formatting.",
        "",
    ])
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines), encoding="utf-8")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--spid3r", default=None)
    ap.add_argument("--out-json", default=str(DEFAULT_JSON))
    ap.add_argument("--out-md", default=str(DEFAULT_MD))
    ap.add_argument("--max-complexity", type=int, default=200)
    args = ap.parse_args()

    spid3r = find_spid3r(args.spid3r)
    _, ver_out, _ = run([str(spid3r), "version"], timeout=30)
    m = re.search(r"Version\s+([0-9][^\s]*)", ver_out)
    spid3r_ver = m.group(1) if m else "unknown"

    files = collect_matrix_files()
    check = check_files(spid3r, files)
    complexity = complexity_scan()
    secrets = secret_scan()
    deps = dependency_audit(spid3r)
    formatting = fmt_advisory(spid3r)

    blocking = []
    blocking.extend(f"check:{d['file']}:{d.get('line')}:{d['code']}" for d in check["findings"])
    blocking.extend(f"secret:{h['file']}:{h['line']}:{h['pattern']}" for h in secrets["findings"])
    if not deps["zero_third_party"]:
        blocking.append("deps:third_party_packages_present")
    if not deps["audit_ok"]:
        blocking.append("deps:audit_failed")
    if deps["modules_outside_repo"]:
        blocking.append("deps:modules_outside_repo")
    if complexity["max"] > args.max_complexity:
        blocking.append(f"complexity:max_{complexity['max']}_over_{args.max_complexity}")

    report = {
        "schema": "ysbase.static_gate/1",
        "generated_at_utc": utc_now().isoformat().replace("+00:00", "Z"),
        "spid3r_version": spid3r_ver,
        "thresholds": {"max_complexity": args.max_complexity},
        "check": check,
        "complexity": complexity,
        "secrets": secrets,
        "dependencies": deps,
        "formatting": formatting,
        "iso5055_mapping": {k: {"category": v[0], "rationale": v[1]} for k, v in ISO5055_MAP.items()},
        "gate": {"verdict": "PASS" if not blocking else "FAIL", "blocking_findings": len(blocking), "blocking": blocking[:50]},
    }
    out_json = Path(args.out_json)
    out_json.parent.mkdir(parents=True, exist_ok=True)
    out_json.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    write_markdown(Path(args.out_md), report)

    print(f"[static] files={len(files)} checked={len(check['checked'])} excluded={len(check['excluded'])}")
    print(f"[static] regular_diagnostics={len(check['findings'])} strict_types_advisory={len(check['strict_types'])}")
    print(f"[static] complexity functions={complexity['functions']} max={complexity['max']} over60={complexity['over_60']}")
    print(f"[static] secrets findings={len(secrets['findings'])} allowlisted={len(secrets['allowlisted'])} deps_zero={deps['zero_third_party']} audit_ok={deps['audit_ok']}")
    print(f"[static] formatting {formatting['formatted']}/{formatting['files']} canonical")
    print(f"[static] gate={report['gate']['verdict']} blocking={report['gate']['blocking_findings']}")
    if report["gate"]["verdict"] != "PASS" and os.environ.get("GITHUB_ACTIONS") == "true":
        print(f"::error title=static_gate::blocking={', '.join(blocking[:10])}")
    return 0 if report["gate"]["verdict"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
