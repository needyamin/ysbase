# Release Signing — YSBASE 0.1.0

## What was signed

- `docs/release/SHA256SUMS.txt` (SHA-256 of the four release binaries).
- Algorithm: **Ed25519**; status: signed=True, verified=True (Signature Verified Successfully).

## Trust caveat (important)

The private key was generated in a temporary directory, used for this signature, and **discarded** — it is an ephemeral **development** key, not a production trust anchor. This proves the signing/verification mechanics work for the v0.1.0 release candidate; it does not establish publisher identity. A production release requires an offline owner-held key and a documented ceremony (key custody, revocation, rotation). Until then, treat `SHA256SUMS.txt.sig` as a development signature only.

## Verify manually

```bash
# 1. Verify the checksum file signature
openssl pkeyutl -verify -pubin -inkey docs/release/dev_signing_pub.pem -rawin \
  -in docs/release/SHA256SUMS.txt -sigfile docs/release/SHA256SUMS.txt.sig

# 2. Verify binary checksums
sha256sum -c docs/release/SHA256SUMS.txt   # from repo root (paths are build/...)
```

## Production ceremony (owner action, pending)

1. Generate the release key offline (Ed25519), store in HSM / secure offline media, record revocation contact.
2. Sign `SHA256SUMS.txt` on the release host and publish signature + public key fingerprint out-of-band.
3. Replace `dev_signing_pub.pem` with the production public key and update `tools/release_supply_chain.py` to use the owner key path.
