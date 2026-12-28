# YSBASE Static Analysis Report (M1)

- **Generated (UTC):** `2026-12-28T19:16:31Z`
- **Spid3r:** `1.7.5`
- **Gate:** **PASS** — blocking findings: 0
- **ISO/IEC 5055 mapping:** reliability, security, performance efficiency and maintainability weakness categories (see §4).

## 1. Spid3r check + lints

- Files checked: **190** · platform-excluded: **1**
- Regular diagnostics (blocking, `--deny-warnings` semantics): **0**
- Strict-types diagnostics (advisory, E1300): **499** across **130** files

| Platform-excluded file | Reason |
| :--- | :--- |
| `src/platform/yamos_adapter.matrix` | requires YamOS stdlib module `yamos`; verified on x86_64-unknown-yamos (yamos_qemu.md: 15/15 suites) |

## 2. Complexity hotspots (heuristic, advisory except hard ceiling)

- Method: token-based decision-point count (if/while/for/and/or/match/case) + 1 per function; comments and string literals stripped
- Functions analysed: **2630** · median: 2 · max: **199** (ceiling 200)
- Functions > 60: **37** · > 100: **14** (tracked for M4/M5 refactoring; not blocking)

| Complexity | Function | File | Line |
| ---: | :--- | :--- | ---: |
| 199 | `ex_exec_select` | `src/exec/executor.matrix` | 4831 |
| 198 | `ex_execute_stmt_core` | `src/exec/executor.matrix` | 6271 |
| 194 | `resp_exec_adv` | `src/resp/cmd_adv.matrix` | 26 |
| 184 | `parse_one` | `src/sql/parser.matrix` | 2284 |
| 169 | `query_system_table` | `src/catalog/catalog.matrix` | 2746 |
| 158 | `ex_eval_expr` | `src/exec/executor.matrix` | 646 |
| 139 | `tokenize` | `src/sql/lexer.matrix` | 64 |
| 134 | `ex_eval_func` | `src/exec/executor.matrix` | 270 |
| 121 | `resp_grp_string` | `src/resp/commands.matrix` | 795 |
| 114 | `build_console_app` | `src/console/server.matrix` | 141 |
| 111 | `resp_apply_effect` | `src/resp/commands.matrix` | 2835 |
| 110 | `resp_grp_zset_b` | `src/resp/commands.matrix` | 2217 |
| 107 | `_serve_msg` | `src/wire/server.matrix` | 1950 |
| 102 | `parse_create_table` | `src/sql/parser.matrix` | 1384 |
| 100 | `resp_grp_set` | `src/resp/commands.matrix` | 1745 |

## 3. Secret scan

- Files scanned: **555** · findings: **0** · allowlisted test sentinels: **3**
- Allowlisted: `tools/run_resp_client_matrix.py:520` (generic_secret) — ephemeral localhost RESP ACL test-server fixture password (--resp-requirepass)
- Allowlisted: `tools/run_resp_client_matrix.py:525` (generic_secret) — ephemeral localhost RESP ACL read-only test user fixture password (--resp-ro-user)
- Allowlisted: `tools/e2e/overload_e2e.py:223` (generic_secret) — test canary asserting zero secret leak in error paths

## 4. Dependency & supply-chain audit

- Third-party packages (`spid3r list --json`): **[]** (zero third-party = True)
- `spid3r audit --json`: ok = **True** · checked = 0 · findings = []
- `src/main.matrix` module graph: 84 modules, origins {'disk': 84}, classes {'repo': 82, 'spid3r_stdlib': 2}, external modules: 0
- Spid3r stdlib modules linked into the graph: `http.matrix`, `web.matrix`

## 5. Formatting advisory

- `spid3r fmt --check` on `src/**/*.matrix`: **15 / 134** files canonically formatted; 119 differ (advisory, not blocking — baseline predates canonical formatting).

## 6. ISO/IEC 5055 category mapping

| Check | ISO/IEC 5055 weakness category | Rationale |
| :--- | :--- | :--- |
| spid3r check (errors) | Reliability / Maintainability | syntax, name resolution, type and semantic errors block execution |
| spid3r lints (--deny-warnings) | Maintainability / Security | unused imports/variables, unreachable code, unsanitized log output, shared mutable capture, unhoisted loop work, result-in-string, builtin shadow |
| strict-types (advisory) | Reliability / Maintainability | missing explicit type annotations on public API surface (E1300 strict-types) |
| complexity hotspots (heuristic) | Maintainability | functions with high decision-point counts are harder to test and modify |
| secret scan | Security | hard-coded credentials / private keys in repository files |
| dependency audit | Security / Supply chain | third-party package inventory and module-origin verification |
| formatting (advisory) | Maintainability | canonical formatter conformance |

## 7. Reproduce

```bash
python tools/static_gate.py
```

> Blocking: regular `spid3r check` diagnostics (errors and warnings), secret-scan findings after explicit allowlist, dependency audit failure, any function above the complexity ceiling. Advisory: strict-types readiness, complexity hotspots > 60, formatting.
