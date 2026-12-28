# YSBASE — Industry Reference Architectures & TCO Models (M7-T6)

- **Document ID:** YS-REF-IND-001 · **Version:** 1.0 · **Date:** 2026-12-28

> **[MODEL / ESTIMATE]:** TCO figures below are illustrative **engineering sizing models** comparing a unified YSBASE deployment (single binary handling hot state + relational ACID SQL + RLS + audit) against a typical dual-stack deployment (managed PostgreSQL + Redis cluster + cache-invalidation glue). Actual cloud pricing varies by region, discounts, and traffic shape; verify with `tools/ysbase_capacity_calc.py`.

## 1. Financial Services — Ledger + Hot Balance State
- **Topology:** Primary + sync standby (`STRICT`, RPO `0`) + 3-witness quorum (`quorum.matrix`), `FORCE RLS`, Ed25519 audit chain anchored externally, encrypted S3 Object Lock backups.
- **Tables:** `accounts`/`ledger_entries` (`MODE STRICT`, `RANGE` partitioned by month); `rate_limits`/`fraud_scores` (`MODE CACHE`, TTL).
- **Why unified:** Eliminates dual-write race conditions between Redis balance cache and PostgreSQL ledger.
- **TCO Model (10k TPS peak, 3-node HA):** Dual-stack (PG + Redis + glue) `~$2,800–$4,200/mo` vs YSBASE single-binary cluster `~$1,400–$2,100/mo` (`[ESTIMATE]`, ~40–50% lower infra/ops overhead).

## 2. Telecom — Session, Quota & Rating Engine
- **Topology:** Shard-per-core `MODE CACHE` (TTL wheel + atomic counters) for active sessions + `MODE TURBO`/`STRICT` CDR summaries.
- **Protocols:** `RESP3` edge for low-latency session counters + `pgwire v3` for billing/reporting SQL.
- **TCO Model (50M active sessions):** Eliminates separate Redis Sentinel + PG sync pipeline (`[ESTIMATE]`, ~35–45% lower RAM duplication).

## 3. Retail & E-Commerce — Cart, Catalog & Inventory
- **Topology:** `carts` (`MODE CACHE` TTL `24 h`), `inventory` (`MODE STRICT` atomic decrement + `CHECK (qty >= 0)`), `orders` (`MODE STRICT` + `MODE COLUMN` replica for analytics).
- **Why unified:** Atomic checkout prevents overselling without distributed locks across Redis + PostgreSQL.
- **TCO Model (peak flash sale):** `~30–40%` fewer nodes via admission control (`53300`/`53200`) replacing over-provisioned dual stacks (`[ESTIMATE]`).

## 4. SaaS Multi-Tenant Platform
- **Topology:** `HASH (tenant_id)` partitioning + `ENABLE/FORCE ROW LEVEL SECURITY` + `TenantKeyVault` per-tenant DEKs & crypto-shredding + per-tenant QPS/memory quotas.
- **Compliance fit:** Supports ISO/IEC 27018/27701 mappings (`COMPLIANCE_CONTROL_MATRIX.md`; **no certification claimed**).
- **TCO Model (1,000+ tenants):** Single multi-tenant cluster vs per-tenant DB instances (`[ESTIMATE]`, ~50–65% lower baseline cost).

## 5. Healthcare — PHI Isolation & Tamper-Evident Audit
- **Topology:** TLS 1.3 + mTLS proxy (`deploy/mtls/nginx-mtls.conf`), AES-256-GCM field envelopes, HMAC blind-index lookups, zero-PII fingerprinted audit trail (`siem.matrix`), crypto-shredding on erasure requests.
- **Disclosure:** YSBASE does **not** claim HIPAA certification; operational BAA/compliance controls remain customer/org responsibility.
- **TCO Model:** Built-in audit chain + field encryption replaces separate SIEM-scrubbing + KMS sidecar tooling (`[ESTIMATE]`, ~25–35% lower ops cost).

## 6. IoT & Edge — Time-Series Partition Retention
- **Topology:** `RANGE (ts)` partitioned telemetry tables + instant `DETACH PARTITION` retention + `MODE COLUMN` compressed scans + single `~9–14 MiB` binary at edge/YamOS sites.
- **TCO Model (edge gateways):** `~10–15 MiB` binary + `173 ms` cold start fits constrained edge/YamOS devices where containerized PG + Redis cannot run (`[ESTIMATE]`).
