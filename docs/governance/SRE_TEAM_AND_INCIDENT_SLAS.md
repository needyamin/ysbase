# SRE Team Structure, On-Call Rotation & Incident SLAs

**Status:** `PENDING EXTERNAL SIGN-OFF` — staffing, 24/7 rotation, and executive
SLA ratification require organizational action outside source code.

## 1. Bus-Factor Elimination & Team Topology

| Role | Minimum Staffing | Responsibility |
| :--- | :--- | :--- |
| Core Database Engineers | 4 FTE | Storage, Multi-Raft, SQL CBO, wire protocols |
| Platform / Runtime Engineers | 2 FTE | Spid3r runtime, GC, LLVM AOT, sanitizer CI |
| Site Reliability Engineers (SRE) | 6 FTE (3 regions × 2) | 24/7 follow-the-sun on-call, upgrades, DR |
| Security & Compliance Lead | 1 FTE | FIPS/KMS rotation, pen-test, audit evidence |

## 2. Incident Severity & Response SLAs

| Severity | Definition | Ack SLA | Mitigation Target | Escalation |
| :--- | :--- | :--- | :--- | :--- |
| **Sev-1** | Availability `< 99.95%` or data-integrity alert | 5 min | 30 min | VP Eng + On-Call Lead |
| **Sev-2** | Single-AZ outage, degraded p99, lag > 30 s | 15 min | 2 hours | SRE Manager |
| **Sev-3** | Non-critical warning, scheduled DR drift | 1 business day | 5 business days | Team Queue |

## 3. Quarterly Full-Scale DR Fire-Drill Schedule

- **Q1:** Primary-region blackout + fenced DR cutover + reverse failback.
- **Q2:** WORM immutable backup restore to isolated air-gapped cluster.
- **Q3:** 9-node live rolling upgrade + forced pre-finalization rollback.
- **Q4:** HSM/KMS key compromise rotation + dual-CA mTLS cert rotation.
