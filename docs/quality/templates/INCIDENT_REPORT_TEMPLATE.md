# Incident Report — `<INC-YYYYMMDD-nn>`

> ISO/IEC/IEEE 29119-3 aligned incident (defect) report template. Raise for every P0/P1; P2/P3 at triage.
> Spid3r language/tooling issues are additionally logged in `C:\Users\needyamin\OneDrive\Desktop\spid3r\bugs.html`.

- **Incident ID:** `INC-<YYYYMMDD>-<nn>` · **Date found (UTC):** `<YYYY-MM-DD>` · **Found by:** `<name / gate>`
- **Severity:** `P0 | P1 | P2 | P3` (see `docs/quality/DEFECT_PROCESS.md`)
- **Component:** `storage | txn | sql | wire | crypto | audit | repl | backup | console | auth | platform | tooling | docs | benchmark`
- **Version / commit:** `<version>` @ `<git sha>` · **Spid3r:** `<version>` · **Host:** `<OS / arch>`
- **Related masterplan task / gate:** `<M0..M8 / task id>`

## 1. Summary

One-sentence description of the incident.

## 2. Reproducer

```
<minimal commands / SQL / input; self-contained; no secrets>
```

## 3. Expected vs actual

- **Expected:**
- **Actual:** (include exact error text / SQLSTATE / output)

## 4. Impact

- Data loss / corruption? `yes | no`
- Security impact? `yes | no`
- Affected workloads / versions:
- Workaround (if any):

## 5. Evidence

- Logs / artifacts / screenshots:
- Failing test / new regression test to add:

## 6. Triage

- Root cause (initial):
- Fix owner:
- Fix SLA (from severity): due `<date>`
- Regression test required: `yes`
- Status: `OPEN | IN PROGRESS | FIXED (commit) | VERIFIED (gate) | WONTFIX`

## 7. Verification

- Fix commit / change:
- Regression test name and result:
- Gate re-run artifact:
- Closed by / date:
