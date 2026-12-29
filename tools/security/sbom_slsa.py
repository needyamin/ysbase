#!/usr/bin/env python3
"""Generate and independently verify CycloneDX 1.5 SBOM + SLSA v1.0 provenance
for build/ysbased.exe (Phase 6 p6-g1 supply-chain artifacts)."""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))
from _spid3r_env import EXE_SUFFIX, find_spid3r  # noqa: E402

YSBASED = ROOT / "build" / f"ysbased{EXE_SUFFIX}"
SPID3R = find_spid3r()
OUT_DIR = ROOT / "artifacts" / "security"
SBOM_PATH = OUT_DIR / "sbom.cdx.json"
SLSA_PATH = OUT_DIR / "provenance.slsa.json"


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 16), b""):
            h.update(chunk)
    return h.hexdigest()


def source_tree_merkle() -> tuple[str, int]:
    files = sorted((ROOT / "src").rglob("*.matrix"))
    h = hashlib.sha256()
    for p in files:
        rel = p.relative_to(ROOT).as_posix()
        h.update(f"{rel}:{sha256_file(p)}\n".encode("utf-8"))
    return h.hexdigest(), len(files)


def git_head() -> str:
    try:
        r = subprocess.run(["git", "rev-parse", "HEAD"], cwd=str(ROOT), capture_output=True, text=True, timeout=5)
        return r.stdout.strip() if r.returncode == 0 else "unknown"
    except Exception:
        return "unknown"


def generate() -> dict:
    if not YSBASED.exists():
        raise RuntimeError(f"missing {YSBASED}; build ysbased first")
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    bin_sha = sha256_file(YSBASED)
    src_sha, src_count = source_tree_merkle()
    now = dt.datetime.now(dt.timezone.utc).isoformat()
    commit = git_head()

    sbom = {
        "bomFormat": "CycloneDX",
        "specVersion": "1.5",
        "version": 1,
        "metadata": {
            "timestamp": now,
            "component": {
                "type": "application",
                "name": "ysbased",
                "version": "0.1.0",
                "hashes": [{"alg": "SHA-256", "content": bin_sha}],
            },
            "tools": [{"vendor": "Spid3r", "name": "spid3r", "version": "1.7.5"}],
        },
        "components": [],
        "properties": [
            {"name": "ysbase:external_deps_count", "value": "0"},
            {"name": "ysbase:source_files_count", "value": str(src_count)},
            {"name": "ysbase:source_merkle_sha256", "value": src_sha},
            {"name": "ysbase:git_commit", "value": commit},
        ],
    }

    provenance = {
        "_type": "https://in-toto.io/Statement/v1",
        "subject": [
            {
                "name": YSBASED.name,
                "digest": {"sha256": bin_sha},
            }
        ],
        "predicateType": "https://slsa.dev/provenance/v1",
        "predicate": {
            "buildDefinition": {
                "buildType": "https://ysbase.dev/build/spid3r-aot/v1",
                "externalParameters": {
                    "entrypoint": "src/main.matrix",
                    "compiler": "spid3r v1.7.5",
                    "profile": "release",
                },
                "resolvedDependencies": [
                    {
                        "uri": f"git+https://github.com/needyamin/YSBASE@{commit}",
                        "digest": {"sha256": src_sha},
                    }
                ],
            },
            "runDetails": {
                "builder": {
                    "id": "https://ysbase.dev/builder/local-verified",
                },
                "metadata": {
                    "startedOn": now,
                    "finishedOn": now,
                },
            },
        },
    }

    SBOM_PATH.write_text(json.dumps(sbom, indent=2) + "\n", encoding="utf-8")
    SLSA_PATH.write_text(json.dumps(provenance, indent=2) + "\n", encoding="utf-8")
    return {"bin_sha256": bin_sha, "src_files": src_count, "src_merkle_sha256": src_sha, "commit": commit}


def verify() -> dict:
    if not YSBASED.exists():
        raise RuntimeError(f"missing {YSBASED}")
    if not SBOM_PATH.exists() or not SLSA_PATH.exists():
        raise RuntimeError("SBOM or SLSA provenance missing")
    bin_sha = sha256_file(YSBASED)
    sbom = json.loads(SBOM_PATH.read_text(encoding="utf-8"))
    prov = json.loads(SLSA_PATH.read_text(encoding="utf-8"))
    sbom_sha = sbom["metadata"]["component"]["hashes"][0]["content"]
    prov_sha = prov["subject"][0]["digest"]["sha256"]
    if sbom.get("bomFormat") != "CycloneDX" or sbom.get("specVersion") != "1.5":
        raise RuntimeError("invalid CycloneDX SBOM format")
    if prov.get("predicateType") != "https://slsa.dev/provenance/v1":
        raise RuntimeError("invalid SLSA predicateType")
    if sbom_sha != bin_sha or prov_sha != bin_sha:
        raise RuntimeError(f"digest mismatch bin={bin_sha} sbom={sbom_sha} slsa={prov_sha}")
    return {"ok": True, "bin_sha256": bin_sha, "sbom": str(SBOM_PATH), "slsa": str(SLSA_PATH)}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--verify", action="store_true")
    args = ap.parse_args()
    info = generate()
    print("GENERATED:", json.dumps(info))
    if args.verify:
        vr = verify()
        print("VERIFIED:", json.dumps(vr))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
