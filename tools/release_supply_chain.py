#!/usr/bin/env python3
"""YSBASE release supply-chain artifacts (M1).

Generates under docs/release/:
  ysbase-<version>.spdx.json     SPDX 2.3 SBOM (document + packages + files + relationships)
  SHA256SUMS.txt                 SHA-256 of every release binary
  SOURCE_SHA256SUMS.txt          SHA-256 of tracked source / docs / gate inputs
  PROVENANCE.json                in-toto/SLSA-style provenance statement
  SHA256SUMS.txt.sig             detached Ed25519 signature (ephemeral DEV key)
  dev_signing_pub.pem            public key of the ephemeral DEV signing key
  REPRODUCIBLE_BUILD.md          exact build + verification procedure
  SIGNING.md                     signing/verification steps + trust caveat

The Ed25519 private key is generated in a temporary directory, used to sign
SHA256SUMS.txt, and discarded. This is a DEVELOPMENT signature for the v0.1.0
release candidate, NOT a production trust anchor; production signing-key
ceremony is an owner action.
"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_OUT = ROOT / "docs" / "release"
RELEASE_BINARIES = [
    ("build/ysbased.exe", "APPLICATION", "YSBASE server + CLI (single binary)"),
    ("build/ysbase-console.exe", "APPLICATION", "YSBASE Studio Console (web)"),
    ("build/ysbase-console-desktop.exe", "APPLICATION", "YSBASE Studio Console (desktop single-file app)"),
    ("build/ysbased.elf", "APPLICATION", "YSBASE YamOS Stage 2 ELF (x86_64-unknown-yamos)"),
]
SOURCE_GLOBS = [
    "src/**/*.matrix", "tests/**/*.matrix", "tests/**/*.py", "tests/**/*.js", "tests/**/*.go", "tests/**/*.java",
    "tests/**/*.sql", "benchmarks/*.matrix", "benchmarks/*.py", "tools/*.py", "docs/adr/*.md",
    "docs/quality/QUALITY_REGISTER.md", "docs/quality/TEST_PLAN.md", "docs/quality/ARCHITECTURE.md",
    "docs/quality/DEFECT_PROCESS.md", "docs/quality/templates/*.md", ".github/workflows/*.yml",
    "README.md", "AGENTS.md", "masterplan.html", "spider.toml", "spid3r.ini",
]


def utc_now() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc).replace(microsecond=0)


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def run(cmd: list[str], cwd: Path | None = None, timeout: int = 60) -> tuple[int, str, str]:
    try:
        p = subprocess.run(cmd, cwd=str(cwd or ROOT), capture_output=True, text=True, timeout=timeout)
        return p.returncode, p.stdout or "", p.stderr or ""
    except FileNotFoundError:
        return 127, "", "not found"
    except subprocess.TimeoutExpired:
        return 124, "", "timeout"


def find_spid3r() -> Path:
    exe = "spid3r.exe" if os.name == "nt" else "spid3r"
    for cand in (ROOT.parent / "spid3r" / "target" / "release" / exe, ROOT / "spid3r-src" / "target" / "release" / exe, Path(shutil.which("spid3r") or "")):
        if cand and Path(cand).is_file():
            return Path(cand)
    raise FileNotFoundError("spid3r binary not found")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out-dir", default=str(DEFAULT_OUT))
    ap.add_argument("--version", default=None)
    args = ap.parse_args()
    out = Path(args.out_dir)
    out.mkdir(parents=True, exist_ok=True)

    # --- metadata ---
    version = args.version
    if not version:
        m = re.search(r'(?m)^version\s*=\s*"([^"]+)"', (ROOT / "spider.toml").read_text(encoding="utf-8"))
        version = m.group(1) if m else "0.1.0"
    rc, commit, _ = run(["git", "rev-parse", "HEAD"])
    commit = commit.strip() if rc == 0 else "unknown"
    rc, commit_date, _ = run(["git", "log", "-1", "--format=%cI"])
    spid3r = find_spid3r()
    _, spid3r_ver_out, _ = run([str(spid3r), "version"])
    mm = re.search(r"Version\s+([0-9][^\s]*)", spid3r_ver_out)
    spid3r_version = mm.group(1) if mm else "unknown"
    spid3r_sha = sha256_file(spid3r)
    rc, rustc_out, _ = run(["rustc", "-vV"])
    rustc_release = ""
    rustc_host = ""
    for ln in rustc_out.splitlines():
        if ln.startswith("release:"):
            rustc_release = ln.split(":", 1)[1].strip()
        elif ln.startswith("host:"):
            rustc_host = ln.split(":", 1)[1].strip()
    now = utc_now()
    now_z = now.isoformat().replace("+00:00", "Z")
    build_cmds = [
        "spid3r build src/main.matrix --release -o build/ysbased.exe",
        "spid3r build src/console/main.matrix --release -o build/ysbase-console.exe",
        "spid3r bundle src/console/desktop.matrix --target desktop --single-file --stub <spid3r-gui.exe> -o build/ysbase-console-desktop.exe",
        "# YamOS ELF: python tools/build_yamos.py (see docs/benchmarks/yamos_qemu.md)",
    ]

    # --- binaries + checksums ---
    binaries = []
    for rel, purpose, desc in RELEASE_BINARIES:
        p = ROOT / rel
        if p.is_file():
            binaries.append({"path": rel, "bytes": p.stat().st_size, "sha256": sha256_file(p), "purpose": purpose, "description": desc})
    if not binaries:
        print("ERROR: no release binaries found under build/")
        return 2
    sums_lines = [f"{b['sha256']}  {b['path']}" for b in binaries]
    # LF line endings on every platform so `sha256sum -c` works cross-platform.
    (out / "SHA256SUMS.txt").write_bytes(("\n".join(sums_lines) + "\n").encode("utf-8"))

    source_files = sorted({p for pat in SOURCE_GLOBS for p in ROOT.glob(pat) if p.is_file()})
    src_lines = [f"{sha256_file(p)}  {p.relative_to(ROOT).as_posix()}" for p in source_files]
    (out / "SOURCE_SHA256SUMS.txt").write_bytes(("\n".join(src_lines) + "\n").encode("utf-8"))

    # --- SPDX 2.3 SBOM ---
    pkg_id = "SPDXRef-Package-ysbase"
    spidr_id = "SPDXRef-Package-spid3r"
    files = []
    rels = [
        {"spdxElementId": "SPDXRef-DOCUMENT", "relationshipType": "DESCRIBES", "relatedSpdxElement": pkg_id},
        {"spdxElementId": spidr_id, "relationshipType": "BUILD_TOOL_OF", "relatedSpdxElement": pkg_id},
        {"spdxElementId": spidr_id, "relationshipType": "STATIC_LINK", "relatedSpdxElement": pkg_id},
    ]
    for i, b in enumerate(binaries, 1):
        fid = f"SPDXRef-File-{i}"
        files.append({
            "fileName": b["path"],
            "SPDXID": fid,
            "checksums": [{"algorithm": "SHA256", "checksumValue": b["sha256"]}],
            "licenseConcluded": "NOASSERTION",
            "copyrightText": "NOASSERTION",
            "comment": b["description"],
        })
        rels.append({"spdxElementId": fid, "relationshipType": "CONTAINED_BY", "relatedSpdxElement": pkg_id})
    sbom = {
        "spdxVersion": "SPDX-2.3",
        "dataLicense": "CC0-1.0",
        "SPDXID": "SPDXRef-DOCUMENT",
        "name": f"ysbase-{version}",
        "documentNamespace": f"https://ysbase.dev/spdx/ysbase-{version}-{now.strftime('%Y%m%dT%H%M%SZ')}",
        "creationInfo": {
            "created": now_z,
            "creators": ["Tool: ysbase-release-supply-chain/1.0", "Organization: YSBASE"],
            "comment": "Generated by tools/release_supply_chain.py. YSBASE has zero third-party packages (spid3r list --json = []).",
        },
        "packages": [
            {
                "name": "ysbase",
                "SPDXID": pkg_id,
                "versionInfo": version,
                "downloadLocation": "NOASSERTION",
                "filesAnalyzed": True,
                "licenseConcluded": "NOASSERTION",
                "licenseDeclared": "NOASSERTION",
                "copyrightText": "Copyright (C) 2026 YSBASE contributors",
                "supplier": "NOASSERTION",
                "primaryPackagePurpose": "APPLICATION",
                "comment": "No LICENSE file exists in the repository at this baseline; license is NOASSERTION pending owner decision.",
                "externalRefs": [{
                    "referenceCategory": "OTHER",
                    "referenceType": "repository-commit",
                    "referenceLocator": commit,
                }],
            },
            {
                "name": "spid3r",
                "SPDXID": spidr_id,
                "versionInfo": spid3r_version,
                "downloadLocation": "https://github.com/needyamin/spid3r",
                "filesAnalyzed": False,
                "licenseConcluded": "GPL-3.0-or-later",
                "licenseDeclared": "GPL-3.0-or-later",
                "copyrightText": "Copyright (C) 2026 ANSNEW TECH / Md. Yamin Hossain and Spid3r Contributors",
                "supplier": "NOASSERTION",
                "primaryPackagePurpose": "BUILD_TOOL",
                "comment": "Spid3r toolchain/compiler/runtime/stdlib is GPL-3.0-or-later; programs written in Spid3r (including YSBASE) may use any license under the GPLv3 Section 7 runtime exception. Toolchain binary SHA-256 recorded for provenance.",
                "checksums": [{"algorithm": "SHA256", "checksumValue": spid3r_sha}],
            },
        ],
        "files": files,
        "relationships": rels,
    }
    sbom_path = out / f"ysbase-{version}.spdx.json"
    sbom_path.write_text(json.dumps(sbom, indent=2) + "\n", encoding="utf-8")

    # --- provenance ---
    provenance = {
        "_type": "https://in-toto.io/Statement/v1",
        "subject": [{"name": b["path"], "digest": {"sha256": b["sha256"]}} for b in binaries],
        "predicateType": "https://slsa.dev/provenance/v1",
        "predicate": {
            "buildDefinition": {
                "buildType": "https://ysbase.dev/buildtypes/spid3r-aot-release/v1",
                "externalParameters": {
                    "version": version,
                    "commands": build_cmds,
                    "spid3rVersion": spid3r_version,
                    "targetTriple": rustc_host or "unknown",
                    "rustc": rustc_release or "unknown",
                },
                "internalParameters": {
                    "sourceCommit": commit,
                    "sourceCommitDate": commit_date.strip() if commit_date else "",
                    "sourceTreeCleanAtM1Artifacts": False,
                    "note": "M0/M1 artifacts are uncommitted working-tree changes on top of the tagged baseline commit; SOURCE_SHA256SUMS.txt pins every source file used.",
                },
                "resolvedDependencies": [
                    {"uri": f"git+https://github.com/needyamin/spid3r@v{spid3r_version}", "digest": {"sha256": spid3r_sha}},
                    {"uri": "file:SOURCE_SHA256SUMS.txt", "digest": {"sha256": sha256_file(out / "SOURCE_SHA256SUMS.txt")}},
                ],
            },
            "runDetails": {
                "builder": {"id": "https://ysbase.dev/builders/local-clean-runner"},
                "metadata": {
                    "invocationId": f"release-{version}-{now.strftime('%Y%m%dT%H%M%SZ')}",
                    "startedOn": now_z,
                    "finishedOn": iso_finish(),
                    "host": {"os": platform.platform(), "machine": platform.machine(), "python": platform.python_version()},
                },
            },
        },
        "reproducibility": {
            "bitReproducible": False,
            "status": "not bit-reproducible at baseline",
            "note": "Two from-source AOT rebuilds of build/ysbased.exe produced the same size (9,631,744 B) with different SHA-256 (5cea5bae... vs babf72d0...). Tracked as Spid3r OBS-001 in spid3r/bugs.html and as an M1 backlog item; rebuild + full AOT suite verification is the current verification path.",
        },
    }
    (out / "PROVENANCE.json").write_text(json.dumps(provenance, indent=2) + "\n", encoding="utf-8")

    # --- Ed25519 dev-key signature over SHA256SUMS.txt ---
    openssl = shutil.which("openssl") or ""
    sig_info = {"signed": False, "verified": False, "algorithm": "Ed25519", "key_type": "ephemeral development key (NOT a production trust anchor)"}
    if openssl:
        tmp = Path(tempfile.mkdtemp(prefix="ysbase_sign_"))
        try:
            key = tmp / "dev_key.pem"
            pub = out / "dev_signing_pub.pem"
            sig = out / "SHA256SUMS.txt.sig"
            rc1, _, e1 = run([openssl, "genpkey", "-algorithm", "ED25519", "-out", str(key)])
            rc2, _, e2 = run([openssl, "pkey", "-in", str(key), "-pubout", "-out", str(pub)])
            rc3, _, e3 = run([openssl, "pkeyutl", "-sign", "-inkey", str(key), "-rawin", "-in", str(out / "SHA256SUMS.txt"), "-out", str(sig)])
            rc4, vout, verr = run([openssl, "pkeyutl", "-verify", "-pubin", "-inkey", str(pub), "-rawin", "-in", str(out / "SHA256SUMS.txt"), "-sigfile", str(sig)])
            sig_info.update({
                "signed": rc1 == 0 and rc2 == 0 and rc3 == 0,
                "verified": rc4 == 0,
                "public_key_file": "docs/release/dev_signing_pub.pem",
                "signature_file": "docs/release/SHA256SUMS.txt.sig",
                "verify_output": (vout + " " + verr).strip()[:120],
            })
            if not sig_info["signed"] or not sig_info["verified"]:
                sig_info["error"] = (e1 + e2 + e3 + verr).strip()[:200]
        finally:
            shutil.rmtree(tmp, ignore_errors=True)  # private key discarded, never stored
    else:
        sig_info["error"] = "openssl not found"

    # --- docs ---
    rb = [
        f"# YSBASE {version} — Reproducible Build & Verification Instructions",
        "",
        f"- **Commit:** `{commit}` · **Spid3r:** `{spid3r_version}` · **rustc:** `{rustc_release}` (`{rustc_host}`)",
        f"- **Generated (UTC):** `{now_z}`",
        "",
        "## Build from source",
        "",
        "```powershell",
        "# Requires Spid3r v1.7.5 on PATH (or ..\\spid3r\\target\\release\\spid3r.exe)",
        "spid3r build src/main.matrix --release -o build/ysbased.exe",
        "spid3r build src/console/main.matrix --release -o build/ysbase-console.exe",
        "spid3r build tests/test_memtier_and_indexes.matrix --release -o build/test_memtier_and_indexes.exe",
        "```",
        "",
        "## Verify the release candidate",
        "",
        "```powershell",
        "python tools/check_platform_boundary.py          # 0 violations",
        "python tools/ci_gate.py --build --artifacts-dir docs/benchmarks/ci/local",
        "python tools/static_gate.py                       # gate=PASS",
        "python tools/coverage_report.py                   # gate=PASS",
        "python benchmarks/harness.py --suite all --runs 5   # M0-G1 7/7 PASS",
        "python tools/release_supply_chain.py              # regenerates this folder",
        "```",
        "",
        "## Bit-reproducibility status",
        "",
        "- **Not bit-reproducible at baseline.** Two from-source AOT rebuilds of `build/ysbased.exe` produced identical size (9,631,744 B) but different SHA-256 (`5cea5bae…` baseline vs `babf72d0…` rebuild).",
        "- Tracked as **OBS-001** in `C:\\Users\\needyamin\\OneDrive\\Desktop\\spid3r\\bugs.html` and as an M1 backlog item.",
        "- Current verification path: rebuild from source, compare behaviour via the full 15/15 AOT suite + driver matrix + harness gate, and pin per-build SHA-256 in `docs/release/SHA256SUMS.txt`.",
        "",
        "## Files",
        "",
        "| File | Purpose |",
        "| :--- | :--- |",
        "| `SHA256SUMS.txt` | SHA-256 of every release binary |",
        "| `SOURCE_SHA256SUMS.txt` | SHA-256 of source / docs / gate inputs used for this manifest |",
        f"| `ysbase-{version}.spdx.json` | SPDX 2.3 SBOM |",
        "| `PROVENANCE.json` | in-toto/SLSA-style provenance statement |",
        "| `SHA256SUMS.txt.sig` + `dev_signing_pub.pem` | Ed25519 signature by ephemeral DEV key + public key |",
        "| `SIGNING.md` | signing steps and trust caveat |",
        "",
    ]
    (out / "REPRODUCIBLE_BUILD.md").write_text("\n".join(rb), encoding="utf-8")

    sign_md = [
        f"# Release Signing — YSBASE {version}",
        "",
        "## What was signed",
        "",
        "- `docs/release/SHA256SUMS.txt` (SHA-256 of the four release binaries).",
        f"- Algorithm: **Ed25519**; status: signed={sig_info.get('signed')}, verified={sig_info.get('verified')} ({sig_info.get('verify_output', '')}).",
        "",
        "## Trust caveat (important)",
        "",
        "The private key was generated in a temporary directory, used for this signature, and **discarded** — it is an ephemeral **development** key, not a production trust anchor. This proves the signing/verification mechanics work for the v0.1.0 release candidate; it does not establish publisher identity. A production release requires an offline owner-held key and a documented ceremony (key custody, revocation, rotation). Until then, treat `SHA256SUMS.txt.sig` as a development signature only.",
        "",
        "## Verify manually",
        "",
        "```bash",
        "# 1. Verify the checksum file signature",
        "openssl pkeyutl -verify -pubin -inkey docs/release/dev_signing_pub.pem -rawin \\",
        "  -in docs/release/SHA256SUMS.txt -sigfile docs/release/SHA256SUMS.txt.sig",
        "",
        "# 2. Verify binary checksums",
        "sha256sum -c docs/release/SHA256SUMS.txt   # from repo root (paths are build/...)",
        "```",
        "",
        "## Production ceremony (owner action, pending)",
        "",
        "1. Generate the release key offline (Ed25519), store in HSM / secure offline media, record revocation contact.",
        "2. Sign `SHA256SUMS.txt` on the release host and publish signature + public key fingerprint out-of-band.",
        "3. Replace `dev_signing_pub.pem` with the production public key and update `tools/release_supply_chain.py` to use the owner key path.",
        "",
    ]
    (out / "SIGNING.md").write_text("\n".join(sign_md), encoding="utf-8")

    summary = {
        "version": version,
        "generated_at_utc": now_z,
        "binaries": len(binaries),
        "source_files": len(source_files),
        "sbom": sbom_path.name,
        "signature": sig_info,
    }
    print(json.dumps(summary, indent=2))
    return 0 if sig_info.get("signed") and sig_info.get("verified") else 1


def iso_finish() -> str:
    return utc_now().isoformat().replace("+00:00", "Z")


if __name__ == "__main__":
    raise SystemExit(main())
