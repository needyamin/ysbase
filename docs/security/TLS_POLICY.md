# YSBASE TLS Policy (M2)

- **Document ID:** YS-SEC-TLS-001 · **Version:** 1.0 · **Date:** 2026-12-26 · **Owner:** Security lead
- **Scope:** `pgwire v3` transport security for `ysbased serve` on Stage-1 desktop hosts and Stage-2 YamOS.

## 1. Transport policy

| Rule | Behaviour | Verification |
| :--- | :--- | :--- |
| Minimum protocol | **TLS 1.3** (`min_protocol = "tls1.3"`) | `openssl s_client -starttls postgres -tls1_3` negotiates TLSv1.3 |
| Certificate format | PKCS#12 (`.p12` / `.pfx`) with passphrase; PEM is rejected with a clear error | `src/auth/tls.matrix`, Spid3r `build_tls_acceptor` |
| Non-loopback plaintext | **Fail closed**: `SQLSTATE 28000` ("TLS 1.3 transport required for non-loopback connection") | `test_phase5_security_rls`, driver matrix TLS checks |
| Loopback plaintext | Allowed only when `--allow-plaintext-loopback` (dev default) | driver matrix, PHASE8 QEMU report |
| Auth | SCRAM-SHA-256 (`RFC 5802` / `RFC 7677`), verifier-only storage; `28P01` on failure | Phase 5 suites |
| Cipher suites | OS `native-tls` defaults for TLS 1.3 (AEAD: AES-GCM / ChaCha20-Poly1305 as offered by the OS stack); YSBASE does not pin a custom cipher list on Stage 1 | — |

## 2. Certificate rotation without restart — VERIFIED

`tls_accept_upgrade` rebuilds the TLS acceptor from the configured PKCS#12 file on **every new connection**, so replacing the file on disk rotates the certificate for new connections with no restart (existing connections keep their session until closed).

Verified 26 Dec 2026 with OpenSSL 3.5.7 `s_client -starttls postgres -tls1_3`:

1. Server started with `--tls-cert server.p12 --tls-pass ysbase` (cert A, `CN=ysbase-cert-a`) → handshake TLSv1.3, subject `CN=ysbase-cert-a`.
2. `server.p12` overwritten in place with cert B (`CN=ysbase-cert-b`) while the server stayed running.
3. Next connection → handshake TLSv1.3, subject `CN=ysbase-cert-b`.

Operational note: replace the file atomically (write temp + rename) so a concurrent handshake never reads a partially written PKCS#12.

## 3. Known limitations (Spid3r OBS-002 in `spid3r/bugs.html`)

| Capability | Status | Reason / workaround |
| :--- | :--- | :--- |
| **mTLS (client-certificate verification)** | **Not available on Stage 1 desktop** | Spid3r's OS `native-tls 0.2` server acceptor rejects `client_ca` / `require_client_cert` with an explicit error. Workaround: terminate mTLS at the YamOS mbedTLS PAL path or a TLS-terminating proxy in front of YSBASE. |
| **TLS 1.3 session resumption** | **Not verified / not exposed** | Spid3r's server TLS options expose only `min_protocol`, `max_protocol`, `nonblocking`, `timeout_ms`; no session-cache/ticket control. Observed `Reused=False` on Windows SChannel with OpenSSL `s_client -sess_in`. Handshake-cost reduction is therefore not claimed. |

These are logged upstream as **OBS-002**; YSBASE does not claim mTLS or session-resumption support until Spid3r exposes them (or the YamOS mbedTLS path is wired).

## 4. Verification commands

```bash
# Generate a test PKCS#12
openssl req -x509 -newkey rsa:2048 -nodes -keyout k.pem -out c.pem -days 2 \
  -subj "/CN=ysbase-cert-a" -addext "subjectAltName=DNS:localhost,IP:127.0.0.1"
openssl pkcs12 -export -out server.p12 -inkey k.pem -in c.pem -passout pass:ysbase

# Start server and probe TLS 1.3
build/ysbased.exe serve --listen 127.0.0.1:5432 --tls-cert server.p12 --tls-pass ysbase
openssl s_client -connect 127.0.0.1:5432 -starttls postgres -tls1_3 -servername localhost
```

Evidence: driver matrix TLS 1.3 checks (`docs/benchmarks/ci/20261226-m2/logs/driver_matrix.log`), `tests/test_security_rls.matrix`, PHASE8 YamOS report.
