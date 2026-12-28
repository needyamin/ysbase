#!/usr/bin/env python3
"""Official YSBASE BI connectors: Spark JDBC, Trino catalog, DuckDB ATTACH, columnar export."""
from __future__ import annotations

import csv
import io
import json
from typing import Any


def spark_jdbc_options(host: str, port: int, database: str, table: str, user: str, fetch_size: int = 10000) -> dict[str, str]:
    return {
        "url": f"jdbc:postgresql://{host}:{port}/{database}?sslmode=require",
        "driver": "org.postgresql.Driver",
        "dbtable": table,
        "user": user,
        "fetchsize": str(int(fetch_size)),
        "pushDownPredicate": "true",
        "pushDownAggregate": "true",
    }


def parse_properties(text: str) -> dict[str, str]:
    out: dict[str, str] = {}
    for raw in text.splitlines():
        ln = raw.strip()
        if not ln or ln.startswith("#") or "=" not in ln:
            continue
        k, v = ln.split("=", 1)
        out[k.strip()] = v.strip()
    return out


def duckdb_attach_sql(alias: str, host: str, port: int, database: str, user: str) -> str:
    safe_alias = alias.replace('"', '""')
    return (
        f"ATTACH 'host={host} port={int(port)} dbname={database} user={user}' "
        f"AS \"{safe_alias}\" (TYPE POSTGRES, READ_ONLY);"
    )


def export_batch_jsonl(columns: list[str], rows: list[list[Any]]) -> str:
    return "\n".join(json.dumps(dict(zip(columns, r)), separators=(",", ":")) for r in rows) + ("\n" if rows else "")


def export_batch_csv(columns: list[str], rows: list[list[Any]]) -> str:
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    w.writerow(columns)
    w.writerows(rows)
    return buf.getvalue()
