#!/usr/bin/env python3
"""ysbase_cdc_apply — native logical replication applier for YSBASE CDC.

Polls `ys_cdc_changes(publication, since_lsn)` on the source server and applies
each change (INSERT / UPDATE / DELETE) to the target server in LSN order, then
reports the last applied LSN (optionally persisted to a checkpoint file).

Usage:
  python tools/ysbase_cdc_apply.py --source 127.0.0.1:5401 --target 127.0.0.1:5402 \
      --publication pub [--since 0] [--checkpoint state.json] [--follow]
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from ysbase_pgwire import PgConn, PgError, parse_addr  # noqa: E402


def qident(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def lit(value, dtype: str) -> str:
    if value is None:
        return "NULL"
    if dtype == "bool":
        if isinstance(value, bool):
            return "TRUE" if value else "FALSE"
        return "TRUE" if str(value) in ("t", "true", "TRUE", "1") else "FALSE"
    if dtype in ("int2", "int4", "int8", "float8", "numeric"):
        return str(value)
    return "'" + str(value).replace("'", "''") + "'"


class Applier:
    def __init__(self, target: PgConn):
        self.target = target
        self.meta: dict[str, dict] = {}

    def table_meta(self, tbl: str):
        if tbl not in self.meta:
            rows = self.target.query_rows(
                "SELECT column_name, data_type, is_pk, is_generated FROM ys_columns "
                f"WHERE table_name = '{tbl}' ORDER BY ordinal_position"
            )
            cols = [(r[0], r[1], r[2] in ("true", "t", "TRUE"), r[3] in ("true", "t", "TRUE")) for r in rows]
            self.meta[tbl] = {
                "cols": cols,
                "pk": [c[0] for c in cols if c[2]],
                "writable": [c for c in cols if not c[3]],
                "types": {c[0]: c[1] for c in cols},
            }
        return self.meta[tbl]

    def where_clause(self, meta, old: dict) -> str:
        keys = meta["pk"] if meta["pk"] else [c[0] for c in meta["writable"]]
        parts = []
        for k in keys:
            if k not in old:
                continue
            v = old[k]
            if v is None:
                parts.append(f"{qident(k)} IS NULL")
            else:
                parts.append(f"{qident(k)} = {lit(v, meta['types'].get(k, 'text'))}")
        return " AND ".join(parts) if parts else "TRUE"

    def apply(self, tbl: str, op: str, old: dict | None, new: dict | None) -> None:
        meta = self.table_meta(tbl)
        if op == "I":
            cols = [c[0] for c in meta["writable"] if new is not None and c[0] in new]
            vals = ", ".join(lit(new[c], meta["types"].get(c, "text")) for c in cols)
            sql = f"INSERT INTO {qident(tbl)} ({', '.join(qident(c) for c in cols)}) VALUES ({vals})"
        elif op == "U":
            pk = set(meta["pk"])
            sets = []
            for c in meta["writable"]:
                name = c[0]
                if name not in new:
                    continue
                if name in pk and old is not None and old.get(name) == new.get(name):
                    continue
                sets.append(f"{qident(name)} = {lit(new[name], meta['types'].get(name, 'text'))}")
            sql = f"UPDATE {qident(tbl)} SET {', '.join(sets)} WHERE {self.where_clause(meta, old or {})}"
        elif op == "D":
            sql = f"DELETE FROM {qident(tbl)} WHERE {self.where_clause(meta, old or {})}"
        else:
            raise ValueError(f"unknown CDC op {op!r}")
        self.target.query(sql)


def poll_once(source: PgConn, applier: Applier, publication: str, since: int) -> tuple[int, int]:
    rows = source.query_rows(
        f"SELECT lsn, op, tbl, old_row, new_row FROM ys_cdc_changes('{publication}', {int(since)}) ORDER BY lsn"
    )
    applied = 0
    last = since
    for lsn, op, tbl, old_j, new_j in rows:
        old = json.loads(old_j) if old_j is not None else None
        new = json.loads(new_j) if new_j is not None else None
        applier.apply(tbl, op, old, new)
        last = int(lsn)
        applied += 1
    return applied, last


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--source", required=True)
    ap.add_argument("--target", required=True)
    ap.add_argument("--publication", required=True)
    ap.add_argument("--since", type=int, default=0)
    ap.add_argument("--checkpoint", default="")
    ap.add_argument("--follow", action="store_true")
    ap.add_argument("--interval-ms", type=int, default=200)
    args = ap.parse_args()

    since = args.since
    if args.checkpoint and Path(args.checkpoint).is_file() and args.since == 0:
        try:
            since = int(json.loads(Path(args.checkpoint).read_text(encoding="utf-8")).get("last_lsn", 0))
        except Exception:  # noqa: BLE001
            pass

    sh, sp = parse_addr(args.source)
    th, tp = parse_addr(args.target)
    source = PgConn(sh, sp)
    target = PgConn(th, tp)
    applier = Applier(target)
    total = 0
    last = since
    try:
        while True:
            try:
                applied, last = poll_once(source, applier, args.publication, last)
            except PgError as e:
                sys.stderr.write(f"CDC_APPLY_FAIL code={e.code} message={e.message}\n")
                return 1
            total += applied
            if args.checkpoint:
                Path(args.checkpoint).write_text(json.dumps({"last_lsn": last}) + "\n", encoding="utf-8")
            if not args.follow:
                break
            if applied == 0:
                time.sleep(args.interval_ms / 1000.0)
        print(f"CDC_APPLY_OK changes={total} last_lsn={last}")
        return 0
    finally:
        source.close()
        target.close()


if __name__ == "__main__":
    raise SystemExit(main())
