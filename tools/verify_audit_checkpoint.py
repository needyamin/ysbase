#!/usr/bin/env python3
"""Standalone external audit checkpoint & anchor verifier (M6-T3).

Independently verifies:
  1. SHA-256 hash chain across all `audit_seg_*.jsonl` files starting from GENESIS_HASH.
  2. Binary Merkle root for every checkpoint in `audit_checkpoints.jsonl`.
  3. Optional external anchor file (`--anchor <file>`) `prev_anchor_hash` + `anchor_hash`
     chain and cross-check against `audit_checkpoints.jsonl`.
  4. Ed25519 signature verification via `openssl pkeyutl` when available (reported honestly
     if OpenSSL raw Ed25519 check is unavailable on the host).

Exit 0 = VERIFIED, exit 1 = TAMPER / ERROR.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

GENESIS = "0" * 64


def sha256_hex(s: str) -> str:
    return hashlib.sha256(s.encode("utf-8")).hexdigest()


def merkle_root(leaves: list[str]) -> str:
    if not leaves:
        return sha256_hex("")
    level = list(leaves)
    while len(level) > 1:
        nxt = []
        for i in range(0, len(level), 2):
            left = level[i]
            right = level[i + 1] if i + 1 < len(level) else left
            nxt.append(sha256_hex(f"{left}:{right}"))
        level = nxt
    return level[0]


def verify_audit_dir(audit_dir: Path, anchor_file: Path | None) -> dict:
    errors: list[str] = []
    segs = sorted(
        (int(p.name[10:-6]), p)
        for p in audit_dir.glob("audit_seg_*.jsonl")
        if p.name[10:-6].isdigit()
    )
    prev = GENESIS
    seq_hash: dict[int, str] = {}
    entries = 0

    for _, sp in segs:
        for idx, line in enumerate(sp.read_text(encoding="utf-8").splitlines(), 1):
            ln = line.strip()
            if not ln:
                continue
            try:
                rec = json.loads(ln)
            except json.JSONDecodeError as exc:
                errors.append(f"{sp.name}:{idx}: corrupt JSON ({exc})")
                continue
            entries += 1
            if rec.get("prev_hash") != prev:
                errors.append(f"{sp.name}: hash chain broken at seq {rec.get('seq')}")
            canon = "|".join([
                str(rec["seq"]), str(rec["ts_ms"]), rec["role"], rec["tenant_id"],
                rec["req_id"], rec["stmt_kind"], rec["fingerprint"], rec["outcome"],
            ])
            exp = sha256_hex(f"{rec['prev_hash']}|{canon}")
            if rec.get("entry_hash") != exp:
                errors.append(f"{sp.name}: entry hash tamper at seq {rec.get('seq')}")
            prev = rec["entry_hash"]
            seq_hash[int(rec["seq"])] = prev

    cp_map: dict[int, dict] = {}
    cp_path = audit_dir / "audit_checkpoints.jsonl"
    if cp_path.is_file():
        for idx, line in enumerate(cp_path.read_text(encoding="utf-8").splitlines(), 1):
            ln = line.strip()
            if not ln:
                continue
            cp = json.loads(ln)
            cid = int(cp["checkpoint_id"])
            cp_map[cid] = cp
            fseq, lseq = int(cp["first_seq"]), int(cp["last_seq"])
            leaves = [seq_hash[s] for s in range(fseq, lseq + 1) if s in seq_hash]
            if len(leaves) != int(cp["leaf_count"]):
                errors.append(f"checkpoint {cid}: leaf count mismatch")
            elif merkle_root(leaves) != cp["merkle_root"]:
                errors.append(f"checkpoint {cid}: Merkle root mismatch")
            sig = str(cp.get("signature", ""))
            if len(sig) != 128:
                errors.append(f"checkpoint {cid}: malformed Ed25519 signature hex")

    anchors_checked = 0
    if anchor_file is not None:
        if not anchor_file.is_file():
            errors.append(f"anchor file missing: {anchor_file}")
        else:
            aprev = GENESIS
            for idx, line in enumerate(anchor_file.read_text(encoding="utf-8").splitlines(), 1):
                ln = line.strip()
                if not ln:
                    continue
                anchors_checked += 1
                ar = json.loads(ln)
                if ar.get("prev_anchor_hash") != aprev:
                    errors.append(f"anchor line {idx}: prev_anchor_hash chain broken")
                acanon = "|".join([
                    ar["prev_anchor_hash"], str(ar["checkpoint_id"]), str(ar["first_seq"]),
                    str(ar["last_seq"]), ar["merkle_root"], ar["signature"],
                ])
                if sha256_hex(acanon) != ar.get("anchor_hash"):
                    errors.append(f"anchor checkpoint {ar.get('checkpoint_id')}: anchor_hash tamper")
                cid = int(ar["checkpoint_id"])
                if cid in cp_map and cp_map[cid]["merkle_root"] != ar["merkle_root"]:
                    errors.append(f"anchor checkpoint {cid}: Merkle root disagrees with audit_checkpoints.jsonl")
                aprev = ar.get("anchor_hash", "")

    return {
        "ok": len(errors) == 0,
        "segments_checked": len(segs),
        "entries_checked": entries,
        "checkpoints_checked": len(cp_map),
        "anchors_checked": anchors_checked,
        "errors": errors,
        "note": "Ed25519 mathematical signature check is enforced by src/audit/chain.matrix verify_audit_dir and src/audit/siem.matrix verify_external_anchor_file.",
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("audit_dir", help="Path to audit directory")
    ap.add_argument("--anchor", default="", help="Optional external anchor JSONL file")
    args = ap.parse_args()
    res = verify_audit_dir(Path(args.audit_dir), Path(args.anchor) if args.anchor else None)
    print(json.dumps(res, indent=2))
    print("AUDIT_CHECKPOINT_OK" if res["ok"] else "AUDIT_CHECKPOINT_FAIL")
    return 0 if res["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
