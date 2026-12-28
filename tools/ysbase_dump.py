#!/usr/bin/env python3
"""ysbase_dump — native logical dump for YSBASE (documented native equivalent
of pg_dump plain-SQL export).

Emits a plain-SQL script containing, in restore-safe order:
  - table DDL (original CREATE TABLE + any ALTER TABLE statements)
  - functions / procedures (original CREATE ... LANGUAGE spid3r)
  - table data as batched INSERT statements (generated columns excluded)
  - indexes, views, triggers (original DDL)
Data is read over the raw pgwire text protocol so values round-trip exactly.
A canonical SHA-256 checksum per table is written to the manifest JSON.

Usage:
  python tools/ysbase_dump.py --host 127.0.0.1 --port 5432 --out dump.sql [--manifest dump.json]
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from ysbase_pgwire import PgConn  # noqa: E402

NUMERIC_TYPES = {"int2", "int4", "int8", "float8", "numeric"}
STRING_TYPES = {"text", "varchar", "uuid", "date", "time", "timestamp", "timestamptz", "jsonb", "bytea",
                "int8[]", "text[]", "tsvector", "tsquery", "int4range", "int8range", "numrange"}


def qident(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def sql_literal(value, dtype: str) -> str:
    if value is None:
        return "NULL"
    if dtype == "bool":
        return "TRUE" if value in ("t", "true", "TRUE", "1") else "FALSE"
    if dtype in NUMERIC_TYPES:
        return str(value)
    s = str(value).replace("'", "''")
    return "'" + s + "'"


def canonical_checksum(rows, ncols: int) -> str:
    h = hashlib.sha256()
    norm = []
    for r in rows:
        norm.append(json.dumps([r[i] for i in range(ncols)], ensure_ascii=False, separators=(",", ":")))
    for item in sorted(norm):
        h.update(item.encode("utf-8"))
        h.update(b"\n")
    return h.hexdigest()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, required=True)
    ap.add_argument("--user", default="ysbase")
    ap.add_argument("--out", required=True)
    ap.add_argument("--manifest", default="")
    ap.add_argument("--batch-rows", type=int, default=100)
    args = ap.parse_args()

    conn = PgConn(args.host, args.port, args.user)
    try:
        # DDL registry (ordered per object)
        ddl_rows = conn.query_rows("SELECT obj_type, obj_name, seq, ddl FROM ys_ddl")
        ddl_by_kind: dict[str, list[tuple[str, list[str]]]] = {}
        obj_index: dict[tuple[str, str], int] = {}
        for otype, oname, _seq, ddl in ddl_rows:
            key = (otype, oname)
            if key not in obj_index:
                obj_index[key] = len(ddl_by_kind.setdefault(otype, []))
                ddl_by_kind[otype].append((oname, []))
            ddl_by_kind[otype][obj_index[key]][1].append(ddl)

        table_rows = conn.query_rows("SELECT tablename FROM pg_catalog.pg_tables ORDER BY tablename")
        tables = [r[0] for r in table_rows]
        child_rows = conn.query_rows("SELECT parent_table, partition_name FROM ys_partitions")
        children = {r[1] for r in child_rows}
        col_rows = conn.query_rows(
            "SELECT table_name, column_name, data_type, is_generated FROM ys_columns ORDER BY table_name, ordinal_position"
        )
        cols_by_table: dict[str, list[tuple[str, str, bool]]] = {}
        for tname, cname, dtype, is_gen in col_rows:
            cols_by_table.setdefault(tname, []).append((cname, dtype, is_gen in ("true", "t", "TRUE")))

        lines: list[str] = []
        lines.append("-- YSBASE dump v1 (native logical dump; pg_dump plain-SQL equivalent)")
        lines.append(f"-- tables={len(tables)}")
        lines.append("BEGIN;")

        # 1) table DDL
        for oname, stmts in ddl_by_kind.get("table", []):
            for s in stmts:
                lines.append(s.rstrip(";") + ";")

        # 2) functions / procedures
        for oname, stmts in ddl_by_kind.get("function", []):
            for s in stmts:
                lines.append(s.rstrip(";") + ";")

        # 3) data
        manifest_tables = {}
        total_rows = 0
        for tname in tables:
            if tname in children:
                continue  # partition children are loaded through the parent table
            tcols = cols_by_table.get(tname, [])
            if not tcols:
                continue
            insert_cols = [c for c in tcols if not c[2]]
            idxs = [i for i, c in enumerate(tcols) if not c[2]]
            _cols, rows, _tag = conn.query("SELECT * FROM " + qident(tname))
            manifest_tables[tname] = {"rows": len(rows), "columns": [c[0] for c in tcols],
                                      "checksum": canonical_checksum(rows, len(tcols))}
            total_rows += len(rows)
            if not insert_cols or not rows:
                continue
            col_list = ", ".join(qident(c[0]) for c in insert_cols)
            for start in range(0, len(rows), args.batch_rows):
                chunk = rows[start:start + args.batch_rows]
                vals = []
                for r in chunk:
                    lits = [sql_literal(r[i], tcols[i][1]) for i in idxs]
                    vals.append("(" + ", ".join(lits) + ")")
                lines.append(f"INSERT INTO {qident(tname)} ({col_list}) VALUES " + ", ".join(vals) + ";")

        # 4) indexes, views, triggers
        for kind in ("index", "view", "trigger"):
            for oname, stmts in ddl_by_kind.get(kind, []):
                for s in stmts:
                    lines.append(s.rstrip(";") + ";")

        lines.append("COMMIT;")
        out_path = Path(args.out)
        # LF line endings regardless of host OS: the dump is consumed by Linux
        # clients (psql in containers) and CRLF inside string literals would
        # otherwise change the stored value.
        out_path.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")

        manifest = {
            "format": "ysbase-dump-v1",
            "tables": manifest_tables,
            "total_rows": total_rows,
            "ddl": {k: len(v) for k, v in ddl_by_kind.items()},
            "out": str(out_path),
            "sha256": hashlib.sha256(out_path.read_bytes()).hexdigest(),
        }
        if args.manifest:
            Path(args.manifest).write_text(json.dumps(manifest, indent=2), encoding="utf-8")
        print(f"DUMP_OK tables={len(manifest_tables)} rows={total_rows} ddl_tables={len(ddl_by_kind.get('table', []))} "
              f"ddl_indexes={len(ddl_by_kind.get('index', []))} ddl_views={len(ddl_by_kind.get('view', []))} "
              f"ddl_functions={len(ddl_by_kind.get('function', []))} ddl_triggers={len(ddl_by_kind.get('trigger', []))}")
        return 0
    finally:
        conn.close()


if __name__ == "__main__":
    raise SystemExit(main())
