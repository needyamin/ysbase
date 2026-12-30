<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/ysbase-logo-dark.svg">
    <img alt="YSBASE" src="assets/ysbase-logo.svg" width="420">
  </picture>
</p>

<p align="center">
  <a href="https://github.com/needyamin/ysbase/actions/workflows/release.yml"><img src="https://github.com/needyamin/ysbase/actions/workflows/release.yml/badge.svg" alt="Release Installers"></a>
  <a href="https://github.com/needyamin/ysbase/actions/workflows/ci.yml"><img src="https://github.com/needyamin/ysbase/actions/workflows/ci.yml/badge.svg" alt="CI Gates"></a>
  <a href="https://github.com/needyamin/ysbase/releases/latest"><img src="https://img.shields.io/github/v/release/needyamin/ysbase?include_prereleases&label=release" alt="Latest Release"></a>
  <img src="https://img.shields.io/badge/platform-Windows%20%7C%20macOS%20%7C%20Linux-111827" alt="Platforms">
  <img src="https://img.shields.io/badge/runtime%20deps-0-16a34a" alt="Zero Runtime Dependencies">
</p>

## About YSBASE

YSBASE is a PostgreSQL-compatible distributed database engine with expressive, predictable operations and zero external runtime dependencies. It combines relational SQL, Redis-compatible caching, compressed columnar analytics, and multi-region durability in a single native binary built in [Spid3r](https://github.com/needyamin/spid3r).

- **One binary, two protocols** — serve relational SQL over `pgwire v3` (`:5432`) and caching over `RESP2/RESP3` (`:6379`) from the same process.
- **Four per-table storage modes** — mix `STRICT` (sync WAL, RPO 0), `TURBO` (group-async flush), `CACHE` (TTL wheel + LRU), and `COLUMN` (compressed OLAP) with a disk-first `16 KiB` buffer pool for `>RAM` datasets.
- **Modern SQL & indexing** — cost-based query optimizer (CBO), online DDL, SQL:2023 analytics (window functions, recursive CTEs, `MERGE`), JSONB, full-text GIN, and vector (`IVFFlat`/`HNSW`) indexes.
- **Distributed & resilient** — Multi-Raft consensus, HLC Parallel Commits, multi-region Geo-DR, automatic failover with fencing, and encrypted microsecond PITR.
- **Zero-trust security** — TLS 1.3, SCRAM-SHA-256, dual-CA mTLS, `FORCE RLS`, live AES-256-GCM key rotation, and tamper-evident Ed25519 Merkle audit chains.
- **phpMyAdmin-style Web GUI** — built-in zero-CDN browser database manager over `pgwire v3`: browse tables, edit rows, run SQL with `EXPLAIN`, manage users, RLS policies, and audit seals.
- **XAMPP-style Control Panel (the only GUI)** — open **YSBASE Control Panel** (`ysbase-control.exe`) to start/stop the engine and the Web GUI with one click, watch live logs, change ports or data directory, and click **Open YSBASE Web GUI** once the engine is running. It opens a dedicated app window (Edge/Chrome app mode, no tabs or address bar) backed by a loopback-only dashboard (`http://127.0.0.1:8090`), starts the engine automatically, and names any process that is blocking a port.
- **Portable native binaries** — compiled with zero third-party runtime dependencies and a strict OS-isolation boundary inside `src/platform/`.

## Install

Choose your platform from [GitHub Releases](https://github.com/needyamin/ysbase/releases/latest) (all assets verified against `SHA256SUMS.txt`):

| Platform | Method | Asset / Command |
| :--- | :--- | :--- |
| **Windows x64** | Graphical Installer (NSIS) | `ysbase-<ver>-windows-x64-setup.exe` (installs **YSBASE Control Panel** — the only GUI; open it to start the engine and open the Web GUI) |
| **Windows x64** | Microsoft Store (`.msix`) | `ysbase-<ver>-windows-x64.msix` (Store ID `9MV0WR2HPVSB`) |
| **Windows x64** | CLI One-Liner (PowerShell) | `irm https://github.com/needyamin/ysbase/releases/latest/download/install.ps1 \| iex` |
| **macOS** | Native Installer (`.pkg`) | `ysbase-<ver>-macos-arm64.pkg` · `ysbase-<ver>-macos-x64.pkg` |
| **macOS & Linux** | CLI One-Liner (POSIX `sh`) | `curl -fsSL https://github.com/needyamin/ysbase/releases/latest/download/install.sh \| sh` |

### Windows (PowerShell)

```powershell
irm https://github.com/needyamin/ysbase/releases/latest/download/install.ps1 | iex
```

### macOS & Linux

```sh
curl -fsSL https://github.com/needyamin/ysbase/releases/latest/download/install.sh | sh
```

### Build from Source

Requires [Spid3r v1.7.5+](https://github.com/needyamin/spid3r/releases/tag/v1.7.5):

```sh
git clone https://github.com/needyamin/ysbase.git
cd ysbase
spid3r build src/main.matrix --release -o build/ysbased
spid3r build src/console/main.matrix --release -o build/ysbase-console
spid3r build src/control/main.matrix --release --subsystem windows -o build/ysbase-control
```

## Quick Start

### GUI (recommended): YSBASE Control Panel

After installing on Windows, open **YSBASE Control Panel** from the Start Menu (or run `ysbase-control.exe`).
It opens a dedicated desktop window (Edge/Chrome app mode — no tabs, no address bar) with **Start / Stop / Restart**
buttons for the database engine and the Web GUI, a live log, port settings, and an **Open YSBASE Web GUI** button
(starts the engine and Web GUI if needed, then opens the phpMyAdmin-style browser manager).
The engine starts automatically when the panel opens. If 5432 / 6379 / 8080 are already taken by another app
(for example Docker Desktop), the panel automatically switches to the next free ports, saves them to its config,
and logs the change; port conflicts are also reported with the name and PID of the process holding the port.
You can turn this off in Settings ("If a port is busy, automatically switch to the next free port"). The window is served by a loopback-only dashboard at `http://127.0.0.1:8090` (it falls
back to a normal browser tab if no Chromium-based browser is installed).

### CLI

```sh
# 1. Verify installation
ysbased version

# 2. Start SQL (:5432) and Redis/RESP (:6379) on loopback
ysbased serve \
  --listen 127.0.0.1:5432 \
  --resp-listen 127.0.0.1:6379 \
  --data-dir ~/ysbase-data \
  --allow-plaintext-loopback

# 3. Connect with any PostgreSQL client
psql -h 127.0.0.1 -p 5432 -U ysbase

# 4. Launch the YSBASE Web GUI (phpMyAdmin-style, http://127.0.0.1:8080)
ysbase-console --listen 127.0.0.1:8080 --db 127.0.0.1:5432
```

Non-loopback binds fail closed unless `--tls-cert <pkcs12_path>` is provided. Default local Web GUI dev logins match their usernames (`admin`/`admin`, `editor`/`editor`, `analyst`/`analyst`) — override them with `--admin-pass`, `--editor-pass`, and `--analyst-pass`.

## Learning YSBASE

- **[Developer Guide (`docs/dev.html`)](docs/dev.html)** — complete guide covering installation, SQL, clustering, Geo-DR, security, operations, and client drivers.
- **[SQL Compatibility Matrix](docs/SQL_COMPATIBILITY_MATRIX.md)** — supported SQL:2023 syntax, data types, operators, and documented limits.
- **[Architecture Overview](docs/quality/ARCHITECTURE.md)** — storage engine, query execution, platform boundary, and subsystem design.
- **[Benchmarks](docs/benchmarks/embedded_oltp.md)** — published on-host measurements, configurations, and honest trade-offs.
- **[TLS Policy](docs/security/TLS_POLICY.md)** — TLS 1.3 requirements, live certificate rotation, and transport security.
- **[LTS Release Policy](docs/release/LTS_POLICY.md)** — support window, signed releases, SBOM, and provenance verification.
- **[Microsoft Store Packaging](deploy/installers/msix/README.md)** — Partner Center identity and `.msix` packaging instructions.

## Security Vulnerabilities

Please review [SECURITY.md](SECURITY.md) for reporting security vulnerabilities and our security posture.

## Repository Boundary

See [AGENTS.md](AGENTS.md) for project scope and portability boundary rules. 100% of YSBASE lives inside this repository — all OS-specific calls are isolated behind `src/platform/`.
