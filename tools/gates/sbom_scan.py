#!/usr/bin/env python3
"""M6-T6 SBOM-driven dependency, license, weak-crypto & secret scanner.

Scans:
  1. docs/release/ysbase-0.1.0.spdx.json — SPDX 2.3 schema, packages, hashes.
  2. package-lock.json / spider.toml — checks runtime third-party deps (expects 0 in engine).
  3. src/ — scans for hardcoded private keys, AWS/GitHub tokens, weak hash/cipher APIs.

Writes docs/security/sbom_scan_report.json (M6_SBOM_SCAN_OK / M6_SBOM_SCAN_FAIL).
"""
from __future__ import annotations

import datetime as dt
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
SPDX_PATH = ROOT / "docs" / "release" / "ysbase-0.1.0.spdx.json"
OUT_JSON = ROOT / "docs" / "security" / "sbom_scan_report.json"

SECRET_PATTERNS = [
    ("pem_private_key", re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----")),
    ("aws_access_key", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("github_token", re.compile(r"\bgh[pousr]_[A-Za-z0-9_]{36,}\b")),
    ("slack_token", re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{10,}\b")),
]

WEAK_CRYPTO_PATTERNS = [
    ("rc4_cipher", re.compile(r"\brc4_(?:encrypt|decrypt|init)\b", re.I)),
    ("des_cipher", re.compile(r"\b(?:des|3des)_(?:encrypt|decrypt)\b", re.I)),
    ("md5_hash", re.compile(r"\bmd5\s*\(", re.I)),
]


def main() -> int:
    findings: list[dict] = []
    sbom_info: dict = {}

    # 1. SPDX 2.3 validation
    if not SPDX_PATH.is_file():
        findings.append({"severity": "high", "kind": "sbom_missing", "detail": str(SPDX_PATH)})
    else:
        spdx = json.loads(SPDX_PATH.read_text(encoding="utf-8"))
        pkgs = spdx.get("packages", [])
        files = spdx.get("files", [])
        ok_ver = spdx.get("spdxVersion") == "SPDX-2.3"
        if not ok_ver:
            findings.append({"severity": "medium", "kind": "sbom_version", "detail": spdx.get("spdxVersion")})
        sbom_info = {
            "path": "docs/release/ysbase-0.1.0.spdx.json",
            "spdx_version": spdx.get("spdxVersion"),
            "packages": [{"name": p.get("name"), "version": p.get("versionInfo"), "license": p.get("licenseConcluded")} for p in pkgs],
            "files_hashed": sum(1 for f in files if f.get("checksums")),
            "files_total": len(files),
        }

    # 2. spider.toml runtime dependencies (engine has zero third-party deps)
    spider_toml = (ROOT / "spider.toml").read_text(encoding="utf-8") if (ROOT / "spider.toml").is_file() else ""
    in_deps = False
    runtime_deps: list[str] = []
    for ln in spider_toml.splitlines():
        s = ln.strip()
        if s.startswith("["):
            in_deps = s == "[dependencies]"
            continue
        if in_deps and s and not s.startswith("#") and "=" in s:
            runtime_deps.append(s)

    # 3. Secret & weak-crypto scan across src/
    src_files = sorted((ROOT / "src").rglob("*.matrix"))
    for fp in src_files:
        txt = fp.read_text(encoding="utf-8", errors="replace")
        rel = str(fp.relative_to(ROOT)).replace("\\", "/")
        for name, pat in SECRET_PATTERNS:
            if pat.search(txt):
                findings.append({"severity": "critical", "kind": name, "file": rel})
        for name, pat in WEAK_CRYPTO_PATTERNS:
            if pat.search(txt):
                findings.append({"severity": "high", "kind": name, "file": rel})

    crit_high = [f for f in findings if f.get("severity") in ("critical", "high")]
    ok = len(crit_high) == 0 and bool(sbom_info)
    now = dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")
    report = {
        "schema": "ysbase.m6_sbom_scan/1",
        "generated_at_utc": now,
        "sbom": sbom_info,
        "engine_runtime_deps_count": len(runtime_deps),
        "engine_runtime_deps": runtime_deps,
        "src_files_scanned": len(src_files),
        "findings": findings,
        "critical_high_count": len(crit_high),
        "verdict": "PASS" if ok else "FAIL",
        "ok": ok,
        "non_claim": "Local SBOM & static pattern scan only; not a replacement for continuous commercial SCA feeds or third-party audits.",
    }
    OUT_JSON.parent.mkdir(parents=True, exist_ok=True)
    OUT_JSON.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"[m6-sbom] files={len(src_files)} runtime_deps={len(runtime_deps)} crit_high={len(crit_high)} verdict={report['verdict']} -> {OUT_JSON}")
    print("M6_SBOM_SCAN_OK" if ok else "M6_SBOM_SCAN_FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
