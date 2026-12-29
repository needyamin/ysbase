# YSBASE Defect Taxonomy and Process (M1)

- **Document ID:** YS-QA-DP-001 · **Version:** 1.0 · **Date:** 2026-12-26 · **Owner:** QA / reliability lead
- **Applies to:** all YSBASE components and tooling. Spid3r language/tooling issues are additionally logged in `C:\Users\needyamin\OneDrive\Desktop\spid3r\bugs.html` (permanent owner rule).

## 1. Severity taxonomy

| Severity | Definition | Examples | Fix SLA (target) | Release impact |
| :---: | :--- | :--- | :--- | :--- |
| **P0** | Data loss/corruption, security breach, or total outage of a core path with no workaround | committed `STRICT` txn lost after crash; cross-tenant RLS leak; audit chain bypass; backup restore produces wrong data | Acknowledge ≤ 24 h; fix or mitigation before any release; regression test mandatory | **Blocks release.** P0 suspends the release train and triggers a blameless postmortem |
| **P1** | Wrong result, crash, or broken documented workflow with a workaround, or a security weakness without direct breach | wrong SQL aggregate on a supported construct; driver regression; failover split-brain; secret leaked to logs | Triage ≤ 2 business days; fix before next phase gate | Blocks the affected gate; regression test mandatory |
| **P2** | Degraded behaviour, tooling/measurement inaccuracy, or edge-case bug with a clear workaround | Spid3r BUG-001 (`--coverage` misses spawned tasks); non-canonical formatting; a lint warning | Triage ≤ 10 business days; schedule in current or next phase | Does not block release; tracked in phase notes |
| **P3** | Cosmetic, documentation, or low-impact polish | typo in docs; wording of an error hint | Backlog, reviewed quarterly | None |

**Defect vs observation:** an `OBS-xxx` entry in the Spid3r bug log is an observed issue that is not yet proven to be a language/tooling defect; it is triaged to `BUG-xxx` (confirmed) or closed. Only P0/P1 defects affect gate verdicts.

## 2. Lifecycle

```text
Detect (gate / fuzz / user report)
  → Log incident (templates/INCIDENT_REPORT_TEMPLATE.md; ID INC-YYYYMMDD-nn)
  → Triage: severity, component, owner, SLA, workaround
  → Fix (smallest correct change; no Spid3r edits unless owner asks)
  → Regression test (required for P0/P1; added to tests/ or tests/fuzz_corpus/)
  → Re-run affected gate(s) + full CI gate; link the artifact
  → Close: status VERIFIED with commit + gate artifact
  → If P0/P1: blameless postmortem within 5 business days (templates/POSTMORTEM_TEMPLATE.md)
```

## 3. Regression-test rule

- Every P0/P1 fix **must** add or extend an automated regression test that fails before the fix and passes after it.
- Fuzzer-found crashes add a saved seed to `tests/fuzz_corpus/` and a replay assertion in `tests/test_protocol_fuzz.matrix`.
- Benchmark/gate fixes (e.g., M0-G1 amendment) are recorded as ADRs + phase-record rationale, and prior failed artifacts are preserved, never deleted.
- A fix without a regression test stays `IN PROGRESS`, not `FIXED`.

## 4. Defect-escape metric

- **Definition:** defects discovered after the gate that should have caught them (post-gate / post-release) divided by all defects found in the release cycle.
- **Formula:** `escape_rate = escaped_defects / (pre_gate_defects + escaped_defects) × 100` (%).
- **Target (M1):** 0 P0/P1 escapes per release. **Measured:** 0 escapes in the M0/M1 cycle (0 P0/P1 defects raised; 1 P2 Spid3r tooling bug BUG-001 logged; 1 P2 unconfirmed observation OBS-001).
- **Collection:** incident IDs in `docs/quality/` + Spid3r bug log; reported in `docs/quality/QUALITY_REPORT.md`.

## 5. Current defect status (26 Dec 2026)

| ID | Severity | Status | Summary | Where |
| :--- | :---: | :--- | :--- | :--- |
| — | P0/P1 | — | **0 open P0/P1 defects in YSBASE** | this document |
| BUG-001 | P2 | FIXED (v1.7.5) | Spid3r `run --engine vm --coverage` now merges lines executed in spawned tasks (`wire` re-enabled in blocking coverage gate at 38%; measured 42.96%) | `spid3r/bugs.html` |
| OBS-001 | P2 | FIXED (v1.7.5) | Spid3r same-filename AOT release rebuilds are now bit-reproducible (`-Brepro` on Windows, `-Wl,--build-id=sha1` on Linux; verified identical SHA-256 on `ysbased.exe`) | `spid3r/bugs.html` |
| BUG-002..005, OBS-003, OBS-004 | P1/P2 | FIXED (v1.7.5) | Scoped AOT aliases, `Arc<UpvalueSlot>` GC lifetime, `json_parse` UTF-8 validation, `db_connect` error propagation, task-scoped mutex/rwlock guards — all verified via `tests/test_spid3r_fixes.matrix` | `spid3r/bugs.html` |
| OBS-002 | P2 | OPEN | Stage-1 `native-tls 0.2` server acceptor lacks mTLS `client_ca` verification & session-resumption API (remains fail-closed; proxy template provided) | `spid3r/bugs.html` |

## 6. Roles

- **Reporter:** anyone (CI gate, fuzzer, user, contributor) — logs the incident with a reproducer.
- **Triage owner:** component lead (storage/txn, sql, wire, security, platform, tooling).
- **Release owner:** project owner; only the owner can waive a gate or re-baseline a threshold, and the waiver must be recorded in the `masterplan.html` phase record.
- **Postmortem facilitator:** someone not directly responsible for the change; blameless by rule.
