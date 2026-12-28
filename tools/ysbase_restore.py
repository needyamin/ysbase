#!/usr/bin/env python3
"""ysbase_restore — restore a `ysbase_dump.py` plain-SQL dump into a YSBASE server.

Splits the script into statements (quotes, dollar-quoted bodies and comments
aware) and executes them in order over pgwire simple query. Stops on the first
error and reports the statement index and SQLSTATE.

Usage:
  python tools/ysbase_restore.py --host 127.0.0.1 --port 5432 --file dump.sql
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from ysbase_pgwire import PgConn, PgError  # noqa: E402


def split_statements(sql: str) -> list[str]:
    out: list[str] = []
    n = len(sql)
    i = 0
    start = 0
    while i < n:
        c = sql[i]
        if c == "-" and i + 1 < n and sql[i + 1] == "-":
            while i < n and sql[i] != "\n":
                i += 1
            if sql[start:i].strip() == "":
                start = i
        elif c == "/" and i + 1 < n and sql[i + 1] == "*":
            i += 2
            while i + 1 < n and not (sql[i] == "*" and sql[i + 1] == "/"):
                i += 1
            i += 2
            if sql[start:i].strip() == "":
                start = i
        elif c == "'":
            i += 1
            while i < n:
                if sql[i] == "'":
                    if i + 1 < n and sql[i + 1] == "'":
                        i += 2
                    else:
                        i += 1
                        break
                else:
                    i += 1
        elif c == '"':
            i += 1
            while i < n:
                if sql[i] == '"':
                    if i + 1 < n and sql[i + 1] == '"':
                        i += 2
                    else:
                        i += 1
                        break
                else:
                    i += 1
        elif c == "$":
            j = i + 1
            while j < n and (sql[j].isalnum() or sql[j] == "_"):
                j += 1
            if j < n and sql[j] == "$":
                tag = sql[i:j + 1]
                k = sql.find(tag, j + 1)
                i = n if k < 0 else k + len(tag)
            else:
                i += 1
        elif c == ";":
            piece = sql[start:i].strip()
            if piece:
                out.append(piece)
            start = i + 1
            i += 1
        else:
            i += 1
    tail = sql[start:].strip()
    if tail:
        out.append(tail)
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, required=True)
    ap.add_argument("--user", default="ysbase")
    ap.add_argument("--file", required=True)
    args = ap.parse_args()

    text = Path(args.file).read_text(encoding="utf-8")
    stmts = split_statements(text)
    conn = PgConn(args.host, args.port, args.user)
    executed = 0
    try:
        for idx, stmt in enumerate(stmts, 1):
            try:
                conn.query(stmt)
                executed += 1
            except PgError as e:
                sys.stderr.write(f"RESTORE_FAIL statement={idx} code={e.code} message={e.message}\n")
                sys.stderr.write(f"  SQL: {stmt[:300]}\n")
                return 1
            except Exception as e:  # noqa: BLE001
                sys.stderr.write(f"RESTORE_FAIL statement={idx} error={e}\n")
                return 1
        print(f"RESTORE_OK statements={executed}")
        return 0
    finally:
        conn.close()


if __name__ == "__main__":
    raise SystemExit(main())
