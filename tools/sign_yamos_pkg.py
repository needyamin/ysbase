#!/usr/bin/env python3
"""Generate a signed YAMOSYPKG3 manifest for build/ysbased.elf inside yamos-ci:local."""
from __future__ import annotations

import hashlib
import subprocess
import sys
from pathlib import Path

YAMOS_ROOT = Path("/yamos")
YSBASE_ROOT = Path("/ysbase")

sys.path.insert(0, str(YAMOS_ROOT / "scripts"))
from ensure_signing_keys import ensure_ecdsa, ensure_ed25519  # noqa: E402
from sign_runtime_manifest import ed25519_sign  # noqa: E402


def main() -> int:
    ensure_ed25519(verbose=False)
    ensure_ecdsa(verbose=False)

    key = YAMOS_ROOT / "build" / "keys" / "dev-signing-key.pem"
    seed_hex = (YAMOS_ROOT / "build" / "keys" / "spid3r-runtime-ed25519.seed").read_text(encoding="utf-8").strip()
    seed = bytes.fromhex(seed_hex)
    payload = YSBASE_ROOT / "build" / "ysbased.elf"
    sha = hashlib.sha256(payload.read_bytes()).hexdigest()

    outdir = YSBASE_ROOT / "build" / "yamos_pkg"
    outdir.mkdir(parents=True, exist_ok=True)
    sig_f = outdir / ".ysbased.sig"
    subprocess.run(
        ["openssl", "dgst", "-sha256", "-sign", str(key), "-out", str(sig_f), str(payload)],
        check=True,
    )
    sig_hex = sig_f.read_bytes().hex()
    sig_f.unlink()

    ed_hex = ed25519_sign(seed, bytes.fromhex(sha)).hex()
    manifest = outdir / "ysbased.ypkg"
    manifest.write_text(
        "\n".join([
            "YAMOSYPKG3",
            "name=ysbased",
            "version=0.1.0-phase8",
            "payload_url=https://packages.yamos.local/ysbased-0.1.0-phase8.elf",
            f"payload_sha256={sha}",
            f"payload_sig={sig_hex}",
            f"payload_ed25519={ed_hex}",
            "signer=yamos-dev",
            "",
        ]),
        encoding="utf-8",
    )
    print(f"[YPKG3] Signed {manifest} (payload={payload.stat().st_size:,} bytes, sha256={sha[:16]}..., ecdsa={len(sig_hex)//2}B, ed25519={len(ed_hex)//2}B)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
