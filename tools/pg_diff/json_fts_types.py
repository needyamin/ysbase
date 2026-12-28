#!/usr/bin/env python3
"""M4-T3 differential check: YSBASE JSON/JSONPath, full-text search, arrays and
ranges vs PostgreSQL 16.

Runs the same SQL workload on YSBASE (tools/sql_batch_runner.matrix) and on a
PostgreSQL 16 container (postgres:16-alpine). Result rows, command tags and
SQLSTATE codes must match step by step.

Usage:
  python tools/pg_diff/json_fts_types.py [--spid3r PATH] [--container NAME] [--report PATH]
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
CONTAINER = "ysbase-m4t3-pg"
PG_DB = "ysbase_m4t3_diff"
SQLSTATE_RE = re.compile(r"ERROR:\s+([0-9A-Z]{5}):")


def find_spid3r(explicit: str | None) -> Path:
    if explicit:
        return Path(explicit)
    exe = "spid3r.exe" if os.name == "nt" else "spid3r"
    for cand in (
        ROOT.parent / "spid3r" / "target" / "release" / exe,
        ROOT.parent / "spid3r" / "target" / "debug" / exe,
        ROOT / "spid3r-src" / "target" / "release" / exe,
    ):
        if cand.exists():
            return cand
    found = shutil.which("spid3r")
    if found:
        return Path(found)
    raise FileNotFoundError("spid3r binary not found; pass --spid3r")


def run(cmd, *, input_text: str | None = None, timeout: int = 120):
    return subprocess.run(
        cmd,
        input=input_text.encode("utf-8") if input_text is not None else None,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        timeout=timeout,
    )


def ensure_runner(spid3r: Path) -> Path:
    runner_src = ROOT / "tools" / "sql_batch_runner.matrix"
    runner_exe = ROOT / "build" / "sql_batch_runner.exe"
    if not runner_exe.exists() or runner_exe.stat().st_mtime < runner_src.stat().st_mtime:
        res = run([str(spid3r), "build", str(runner_src), "-o", str(runner_exe)])
        if res.returncode != 0:
            sys.stderr.write(res.stdout.decode("utf-8", "replace") + res.stderr.decode("utf-8", "replace"))
            raise RuntimeError("failed to build sql_batch_runner")
    return runner_exe


def ensure_container(container: str) -> None:
    insp = run(["docker", "inspect", "-f", "{{.State.Running}}", container])
    if insp.returncode == 0 and insp.stdout.decode().strip() == "true":
        return
    run(["docker", "rm", "-f", container])
    res = run([
        "docker", "run", "-d", "--rm", "--name", container,
        "-e", "POSTGRES_PASSWORD=pg", "-e", "POSTGRES_HOST_AUTH_METHOD=trust",
        "postgres:16-alpine",
    ])
    if res.returncode != 0:
        sys.stderr.write(res.stderr.decode("utf-8", "replace"))
        raise RuntimeError("failed to start postgres:16-alpine container")
    for _ in range(60):
        chk = run(["docker", "exec", container, "pg_isready", "-U", "postgres"])
        if chk.returncode == 0:
            return
        time.sleep(0.5)
    raise RuntimeError("postgres container did not become ready")


def reset_pg_db(container: str) -> None:
    run(["docker", "exec", container, "psql", "-U", "postgres", "-X", "-q", "-c",
         f"DROP DATABASE IF EXISTS {PG_DB};"])
    res = run(["docker", "exec", container, "psql", "-U", "postgres", "-X", "-q", "-c",
               f"CREATE DATABASE {PG_DB};"])
    if res.returncode != 0:
        raise RuntimeError("failed to create diff database: " + res.stderr.decode("utf-8", "replace"))


def pg_exec(container: str, sql: str):
    res = run(
        ["docker", "exec", "-i", container, "psql", "-U", "postgres", "-d", PG_DB, "-X", "-A", "-t",
         "-F", "\t", "-v", "VERBOSITY=verbose", "-v", "ON_ERROR_STOP=1", "-P", "null=NULL"],
        input_text=sql + "\n",
    )
    out = res.stdout.decode("utf-8", "replace")
    err = res.stderr.decode("utf-8", "replace")
    if res.returncode != 0:
        m = SQLSTATE_RE.search(err)
        return {"ok": False, "code": m.group(1) if m else "XXXXX", "message": err.strip()}
    return {"ok": True, "raw": out.strip()}


def parse_pg_rows(raw: str):
    rows = []
    if raw == "":
        return rows
    for line in raw.splitlines():
        cells = []
        for cell in line.split("\t"):
            if cell == "NULL":
                cells.append(None)
            elif cell in ("t", "f"):
                cells.append(cell == "t")
            else:
                cells.append(cell)
        rows.append(cells)
    return rows


def norm_ys_rows(rows):
    # Scalars are compared as text (jsonb numbers are text on the wire);
    # YSBASE booleans map to PG's t/f representation.
    out = []
    for r in rows:
        cells = []
        for v in r:
            if v is None:
                cells.append(None)
            elif isinstance(v, bool):
                cells.append(v)
            elif isinstance(v, (int, float)):
                cells.append(str(v))
            else:
                cells.append(v)
        out.append(cells)
    return out


def is_query(sql: str) -> bool:
    return sql.lstrip().upper().startswith("SELECT ")


def scenario_jsonb_ops():
    s = []
    add = lambda label, ys, pg=None: s.append((label, ys, pg))
    add("canonical sort", "SELECT '{\"b\":1,\"a\":[1,2,3],\"c\":{\"d\":\"x\"}}'::jsonb")
    add("canonical key length sort", "SELECT '{\"bb\":1,\"a\":2,\"cc\":3,\"dddd\":4,\"b\":5}'::jsonb")
    add("canonical nested", "SELECT '{\"z\":1,\"aa\":2,\"m\":3,\"bbb\":4}'::jsonb")
    add("json array", "SELECT '[1, 2.5, true, null, \"x\"]'::jsonb")
    add("json escaped quote", "SELECT '{\"a\": \"x\\\"y\"}'::jsonb")
    add("invalid json", "SELECT 'not json'::jsonb")
    add("typeof object", "SELECT jsonb_typeof('{\"a\":1}')")
    add("typeof all", "SELECT jsonb_typeof('{\"a\":1}'), jsonb_typeof('[1]'), jsonb_typeof('\"x\"'), jsonb_typeof('1'), jsonb_typeof('true'), jsonb_typeof('null')")
    add("array length", "SELECT jsonb_array_length('[1,2,3]'), jsonb_array_length('[]')")
    add("array length object", "SELECT jsonb_array_length('{\"a\":1}')")
    add("build object", "SELECT jsonb_build_object('b', 1, 'a', 'x')")
    add("build array", "SELECT jsonb_build_array(1, 'x', true, null)")
    add("to_jsonb", "SELECT to_jsonb(42), to_jsonb('hi'::text), to_jsonb(true)")
    add("extract path", "SELECT jsonb_extract_path('{\"a\":{\"b\":1}}', 'a', 'b'), jsonb_extract_path_text('{\"a\":{\"b\":\"x\"}}', 'a', 'b')")
    add("arrow text", "SELECT '{\"b\":1,\"a\":2}'::jsonb -> 'a', '{\"b\":1,\"a\":2}'::jsonb ->> 'a'")
    add("arrow index", "SELECT '[10,20,30]'::jsonb -> 1, '[10,20,30]'::jsonb -> -1, '[10,20,30]'::jsonb ->> 1")
    add("arrow missing", "SELECT '[1,2,3]'::jsonb -> 5, '[1,2,3]'::jsonb ->> 5")
    add("json null arrow", "SELECT '{\"a\":null}'::jsonb -> 'a'")
    add("json null arrow text", "SELECT '{\"a\":null}'::jsonb ->> 'a'")
    add("array to text types", "SELECT '[true,false,null,\"s\",1,2.5]'::jsonb ->> 0, '[true,false,null,\"s\",1,2.5]'::jsonb ->> 2, '[true,false,null,\"s\",1,2.5]'::jsonb ->> 3, '[true,false,null,\"s\",1,2.5]'::jsonb ->> 5")
    add("path op", "SELECT '{\"a\":{\"b\":[1,2]}}'::jsonb #> '{a,b,1}', '{\"a\":{\"b\":[1,2]}}'::jsonb #>> '{a,b,1}', '{\"a\":{\"b\":[1,2]}}'::jsonb #> '{a,zz}'")
    add("contains object", "SELECT '{\"a\":1,\"b\":2}'::jsonb @> '{\"a\":1}'::jsonb, '{\"a\":1,\"b\":{\"c\":2}}'::jsonb @> '{\"b\":{}}'::jsonb, '{\"a\":1,\"b\":{\"c\":2}}'::jsonb @> '{\"b\":{\"c\":2,\"d\":3}}'::jsonb")
    add("contains array", "SELECT '[1,2,3]'::jsonb @> '[2,1]'::jsonb, '[{\"a\":1},{\"b\":2}]'::jsonb @> '[{\"a\":1}]'::jsonb")
    add("contained by", "SELECT '{\"a\":1}'::jsonb <@ '{\"a\":1,\"b\":2}'::jsonb")
    add("key exists", "SELECT '{\"a\":1,\"b\":2}'::jsonb ? 'a', '{\"a\":1,\"b\":2}'::jsonb ? 'z', '[1,\"a\",true]'::jsonb ? 'a'")
    add("key exists any", "SELECT '{\"a\":1,\"b\":2}'::jsonb ?| array['x','b'], '{\"a\":1}'::jsonb ?| array['b','c']")
    add("key exists all", "SELECT '{\"a\":1,\"b\":2}'::jsonb ?& array['a','b'], '{\"a\":1}'::jsonb ?& array['a','b']")
    add("concat objects", "SELECT '{\"a\":1}'::jsonb || '{\"b\":2}'::jsonb, '{\"a\":1,\"b\":2}'::jsonb || '{\"b\":3}'::jsonb")
    add("concat arrays", "SELECT '[1,2]'::jsonb || '[3]'::jsonb")
    add("concat mixed", "SELECT '{\"a\":1}'::jsonb || '5'::jsonb, '[1,2]'::jsonb || '5'::jsonb, '5'::jsonb || '[1,2]'::jsonb")
    add("delete key", "SELECT '{\"a\":1,\"b\":2}'::jsonb - 'a'")
    add("delete index", "SELECT '[1,2,3]'::jsonb - 2, '[1,2]'::jsonb - 5")
    add("delete object by int", "SELECT '{\"a\":1}'::jsonb - 5")
    return s


def scenario_jsonpath():
    s = []
    add = lambda label, ys, pg=None: s.append((label, ys, pg))
    add("query wildcard array", "SELECT jsonb_path_query FROM jsonb_path_query('{\"a\":[1,2,3]}', '$.a[*]')")
    add("query object wildcard", "SELECT jsonb_path_query FROM jsonb_path_query('{\"a\":1,\"b\":2}', '$.*')")
    add("query recursive key", "SELECT jsonb_path_query FROM jsonb_path_query('{\"a\":{\"b\":1,\"c\":2}}', '$.**.b')")
    add("query recursive all", "SELECT jsonb_path_query FROM jsonb_path_query('{\"a\":{\"b\":1},\"x\":[1,2]}', '$.**')")
    add("query index range", "SELECT jsonb_path_query FROM jsonb_path_query('[10,20,30]', '$[0 to 1]')")
    add("query last", "SELECT jsonb_path_query_first('[10,20,30]', '$[last]')")
    add("query filter field", "SELECT jsonb_path_query FROM jsonb_path_query('{\"items\":[{\"name\":\"a\",\"price\":5},{\"name\":\"b\",\"price\":15}]}', '$.items[*] ? (@.price > 10).name')")
    add("query array filtered", "SELECT jsonb_path_query_array('{\"a\":[1,2,3]}', '$.a[*] ? (@ > 1)')")
    add("query first", "SELECT jsonb_path_query_first('{\"a\":[1,2,3]}', '$.a[*] ? (@ > 1)')")
    add("query first missing", "SELECT jsonb_path_query_first('{\"a\":1}', '$.b')")
    add("exists filter", "SELECT jsonb_path_exists('{\"a\":[1,2,3]}', '$.a[*] ? (@ > 2)'), jsonb_path_exists('{\"a\":1}', '$.b')")
    add("match cmp", "SELECT jsonb_path_match('{\"a\":1}', '$.a == 1'), jsonb_path_match('{\"a\":1}', '$.a > 0'), jsonb_path_match('{\"a\":1}', '$.a < 0')")
    add("exists func", "SELECT jsonb_path_query FROM jsonb_path_query('{\"a\":[1,2]}', '$.a ? (exists (@[*]))')")
    add("not filter", "SELECT jsonb_path_query FROM jsonb_path_query('{\"a\":[1,2]}', '$.a[*] ? (!(@ == 1))')")
    add("or filter", "SELECT jsonb_path_query FROM jsonb_path_query('{\"a\":[1,2]}', '$.a[*] ? (@ == 1 || @ == 2)')")
    add("scalar wildcard", "SELECT jsonb_path_query FROM jsonb_path_query('1', '$[*]')")
    add("jsonb @@ jsonpath", "SELECT '{\"a\":1}'::jsonb @@ '$.a == 1', '{\"a\":1}'::jsonb @? '$.b', '{\"a\":1}'::jsonb @? '$.a'")
    add("invalid path bracket", "SELECT jsonb_path_exists('{\"a\":1}', '$.[')")
    add("invalid path no dollar", "SELECT jsonb_path_exists('{\"a\":1}', 'bad')")
    add("array elements", "SELECT value FROM jsonb_array_elements('[1,2]')")
    add("array elements text", "SELECT value FROM jsonb_array_elements_text('[1,\"x\"]')")
    add("object keys", "SELECT jsonb_object_keys FROM jsonb_object_keys('{\"b\":1,\"a\":2}')")
    add("array elements object err", "SELECT value FROM jsonb_array_elements('{\"a\":1}')")
    return s


def scenario_fts():
    s = []
    add = lambda label, ys, pg=None: s.append((label, ys, pg))
    add("to_tsvector simple", "SELECT to_tsvector('simple', 'The cat sat on the mat')")
    add("to_tsvector repeats", "SELECT to_tsvector('simple', 'a a a')")
    add("to_tsvector simple mixed case", "SELECT to_tsvector('simple', 'The Cat')")
    add("tsvector literal", "SELECT 'a:1 b:2'::tsvector, 'the cat'::tsvector")
    add("to_tsquery and", "SELECT to_tsquery('simple', 'cat & sat')")
    add("to_tsquery or", "SELECT to_tsquery('simple', 'cat | dog')")
    add("to_tsquery not", "SELECT to_tsquery('simple', '!cat')")
    add("to_tsquery phrase", "SELECT to_tsquery('simple', 'cat <-> sat')")
    add("to_tsquery precedence", "SELECT to_tsquery('simple', 'a & b | c'), to_tsquery('simple', 'a | b & c'), to_tsquery('simple', '(a | b) & c')")
    add("plainto", "SELECT plainto_tsquery('simple', 'the cat sat')")
    add("phraseto", "SELECT phraseto_tsquery('simple', 'the cat sat')")
    add("tsquery literal", "SELECT 'cat & sat'::tsquery")
    add("tsquery syntax err", "SELECT to_tsquery('simple', 'a &')")
    add("tsquery literal err", "SELECT 'cat:1'::tsquery")
    add("match and", "SELECT to_tsvector('simple', 'the cat sat') @@ to_tsquery('simple', 'cat & sat')")
    add("match and miss", "SELECT to_tsvector('simple', 'the cat sat') @@ to_tsquery('simple', 'cat & dog')")
    add("match or", "SELECT to_tsvector('simple', 'the cat sat') @@ to_tsquery('simple', 'cat | dog')")
    add("match phrase", "SELECT to_tsvector('simple', 'the cat sat') @@ to_tsquery('simple', 'cat <-> sat'), to_tsvector('simple', 'the cat sat') @@ to_tsquery('simple', 'cat <-> the')")
    add("match not", "SELECT to_tsvector('simple', 'the cat sat') @@ to_tsquery('simple', '!dog'), to_tsvector('simple', 'the cat sat') @@ to_tsquery('simple', '!cat')")
    add("match reversed", "SELECT to_tsquery('simple', 'cat') @@ to_tsvector('simple', 'the cat')")
    add("match bad query", "SELECT to_tsvector('simple', 'a') @@ 'a &'")
    add("create docs",
        "CREATE TABLE docs (id INT8 PRIMARY KEY, body TSVECTOR) MODE CACHE",
        "CREATE TABLE docs (id INT8 PRIMARY KEY, body TSVECTOR)")
    add("insert docs", "INSERT INTO docs VALUES (1, 'the cat sat'), (2, 'the dog ran'), (3, 'a cat and a dog')")
    add("create gin", "CREATE INDEX docs_body_gin ON docs USING GIN (body)")
    add("gin and", "SELECT id FROM docs WHERE body @@ to_tsquery('simple', 'cat & sat') ORDER BY id")
    add("gin term", "SELECT id FROM docs WHERE body @@ to_tsquery('simple', 'cat') ORDER BY id")
    add("gin and extra", "SELECT id FROM docs WHERE body @@ to_tsquery('simple', 'cat') AND id > 1 ORDER BY id")
    add("gin or", "SELECT id FROM docs WHERE body @@ to_tsquery('simple', 'cat | ran') ORDER BY id")
    add("gin not", "SELECT id FROM docs WHERE body @@ to_tsquery('simple', '!cat') ORDER BY id")
    add("gin phrase", "SELECT id FROM docs WHERE body @@ to_tsquery('simple', 'cat <-> sat') ORDER BY id")
    add("update docs", "UPDATE docs SET body = 'quiet mouse' WHERE id = 1")
    add("gin after update", "SELECT id FROM docs WHERE body @@ to_tsquery('simple', 'cat') ORDER BY id")
    add("gin mouse", "SELECT id FROM docs WHERE body @@ to_tsquery('simple', 'mouse') ORDER BY id")
    add("delete docs", "DELETE FROM docs WHERE id = 2")
    add("gin after delete", "SELECT id FROM docs WHERE body @@ to_tsquery('simple', 'dog') ORDER BY id")
    return s


def scenario_arrays():
    s = []
    add = lambda label, ys, pg=None: s.append((label, ys, pg))
    add("int array cast", "SELECT '{1,2,3}'::int[]")
    add("int array spaces", "SELECT '{ 1 , 2 }'::int[]")
    add("array ctor", "SELECT ARRAY[1,2,3]")
    add("text array quoting", "SELECT ARRAY['a','b c','d\"e','',NULL]")
    add("text array literal", "SELECT '{a,\"b c\",NULL}'::text[]")
    add("contains", "SELECT '{1,2,3}'::int[] @> '{2,1}'::int[], '{1,2,3}'::int[] @> '{4}'::int[]")
    add("contained", "SELECT '{1,2}'::int[] <@ '{1,2,3}'::int[]")
    add("overlap", "SELECT '{1,2}'::int[] && '{2,3}'::int[], '{1,2}'::int[] && '{3,4}'::int[]")
    add("concat", "SELECT '{1,2}'::int[] || '{3}'::int[], '{1,2}'::int[] || 3, 0 || '{1,2}'::int[]")
    add("subscript", "SELECT ('{10,20,30}'::int[])[2], ('{10,20,30}'::int[])[5], (ARRAY['a','b'])[1]")
    add("equality", "SELECT '{1,2}'::int[] = '{1,2}'::int[], '{1,2}'::int[] = '{2,1}'::int[]")
    add("any all", "SELECT 2 = ANY('{1,2,3}'::int[]), 5 = ANY('{1,2,3}'::int[]), 5 <> ALL('{1,2,3}'::int[]), 2 <> ALL('{1,2,3}'::int[])")
    add("any empty", "SELECT 5 = ANY('{}'::int[])")
    add("any text", "SELECT 'a' = ANY(ARRAY['a','b'])")
    add("any nulls", "SELECT 1 = ANY('{NULL,1}'::int[]), 2 = ANY('{NULL,1}'::int[]), NULL = ANY('{1,2}'::int[])")
    add("any non array", "SELECT 1 = ANY(1)")
    add("length", "SELECT array_length('{1,2,3}'::int[], 1), array_length('{}'::int[], 1)")
    add("bounds", "SELECT array_upper('{1,2,3}'::int[], 1), array_lower('{1,2,3}'::int[], 1)")
    add("position", "SELECT array_position('{10,20,30}'::int[], 20), array_position('{10,20,30}'::int[], 99)")
    add("append prepend cat", "SELECT array_append('{1,2}'::int[], 3), array_prepend(0, '{1,2}'::int[]), array_cat('{1}'::int[], '{2,3}'::int[])")
    add("remove", "SELECT array_remove('{1,2,1}'::int[], 1)")
    add("cardinality dims", "SELECT cardinality('{1,2,3}'::int[]), cardinality('{}'::int[]), array_dims('{1,2,3}'::int[])")
    add("to from string", "SELECT array_to_string('{1,2,3}'::int[], '-'), string_to_array('a,b,c', ',')")
    add("unnest int", "SELECT unnest FROM unnest('{1,2,3}'::int[])")
    add("unnest text", "SELECT unnest FROM unnest(ARRAY['x','y'])")
    add("unnest scalar err", "SELECT unnest FROM unnest(1)")
    return s


def scenario_ranges():
    s = []
    add = lambda label, ys, pg=None: s.append((label, ys, pg))
    add("int4range ctor", "SELECT int4range(1, 10), int4range(1, 10, '[]'), int4range(1, 10, '(]'), int4range(1, 1)")
    add("int8range ctor", "SELECT int8range(1, 5)")
    add("numrange ctor", "SELECT numrange(1.5, 2.5), numrange(1.5, 2.5, '(]')")
    add("casts", "SELECT '[1,10)'::int4range, '(,5]'::int4range, '[1,)'::int4range, 'empty'::int4range")
    add("discrete cast", "SELECT '[1,5]'::int4range")
    add("continuous cast", "SELECT '[1,5]'::numrange")
    add("equality", "SELECT '[1,5)'::int4range = int4range(1,5)")
    add("lower gt upper", "SELECT int4range(5, 1)")
    add("numrange lower gt upper", "SELECT '[5,1)'::numrange")
    add("malformed", "SELECT 'abc'::int4range")
    add("contains elem", "SELECT int4range(1,10) @> 5, int4range(1,10) @> 10")
    add("contains range", "SELECT int4range(1,10) @> int4range(2,5), int4range(2,5) <@ int4range(1,10), 5 <@ int4range(1,10)")
    add("overlap", "SELECT int4range(1,5) && int4range(3,8), int4range(1,5) && int4range(5,8)")
    add("left right", "SELECT int4range(1,5) << int4range(5,8), int4range(5,8) >> int4range(1,5)")
    add("not extend", "SELECT int4range(1,5) &< int4range(3,8), int4range(3,8) &> int4range(1,5)")
    add("adjacent", "SELECT int4range(1,5) -|- int4range(5,8)")
    add("union", "SELECT int4range(1,5) + int4range(5,8)")
    add("intersect", "SELECT int4range(1,5) * int4range(3,8)")
    add("difference", "SELECT int4range(1,10) - int4range(1,3), int4range(1,10) - int4range(8,10)")
    add("union gap err", "SELECT int4range(1,5) + int4range(8,10)")
    add("difference split err", "SELECT int4range(1,10) - int4range(3,5)")
    add("numrange contains", "SELECT numrange(1.5, 2.5) @> 2.5, numrange(1.5, 2.5, '[]') @> 2.5")
    add("lower upper", "SELECT lower(int4range(1,10)), upper(int4range(1,10)), lower('ABC'), upper('abc')")
    add("inc flags", "SELECT lower_inc(int4range(1,10)), upper_inc(int4range(1,10))")
    add("inf flags", "SELECT lower_inf('(,5]'::int4range), upper_inf('(,5]'::int4range), upper_inf('[1,)'::int4range)")
    add("isempty", "SELECT isempty('empty'::int4range), isempty(int4range(1,5))")
    add("range_merge", "SELECT range_merge(int4range(1,3), int4range(5,8))")
    return s


SCENARIOS = {
    "jsonb_ops": scenario_jsonb_ops,
    "jsonpath": scenario_jsonpath,
    "fts_gin": scenario_fts,
    "arrays": scenario_arrays,
    "ranges": scenario_ranges,
}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--spid3r", default=None)
    ap.add_argument("--container", default=CONTAINER)
    ap.add_argument("--report", default=str(ROOT / "docs" / "benchmarks" / "results" / "sql" / "m4_t3_pg16_diff.json"))
    ap.add_argument("--keep-container", action="store_true")
    args = ap.parse_args()

    spid3r = find_spid3r(args.spid3r)
    runner = ensure_runner(spid3r)
    ensure_container(args.container)

    report = {"engines": {"ysbase": "sql_batch_runner (src/exec/executor.matrix)",
                          "postgres": "postgres:16-alpine (PG 16.16)"},
              "scenarios": {}, "totals": {"steps": 0, "matched": 0, "diverged": 0}}
    all_ok = True
    try:
        for sname, builder in SCENARIOS.items():
            steps = builder()
            reset_pg_db(args.container)
            ys_lines = [ys_sql for _, ys_sql, _ in steps]
            with tempfile.NamedTemporaryFile("w", suffix=".sql", delete=False, encoding="utf-8") as fh:
                fh.write("\n".join(ys_lines) + "\n")
                ys_path = fh.name
            try:
                res = run([str(runner), ys_path])
            finally:
                try:
                    os.unlink(ys_path)
                except OSError:
                    pass
            ys_out = [json.loads(l) for l in res.stdout.decode("utf-8", "replace").strip().splitlines() if l.strip()]
            if len(ys_out) != len(steps):
                raise RuntimeError(f"{sname}: runner returned {len(ys_out)} results for {len(steps)} steps")

            srep = []
            for idx, (label, ys_sql, pg_sql) in enumerate(steps):
                if pg_sql is None:
                    pg_sql = ys_sql
                ys_res = ys_out[idx]
                pg_res = pg_exec(args.container, pg_sql)
                if ys_res.get("ok") and pg_res.get("ok"):
                    if is_query(ys_sql):
                        ys_val = {"rows": norm_ys_rows(ys_res.get("rows", []))}
                        pg_val = {"rows": parse_pg_rows(pg_res["raw"])}
                    else:
                        ys_val = {"tag": ys_res.get("tag", "")}
                        pg_lines = [l for l in pg_res["raw"].splitlines() if l.strip()]
                        pg_val = {"tag": pg_lines[-1] if pg_lines else ""}
                    matched = ys_val == pg_val
                    detail = {"ys": ys_val, "pg": pg_val}
                elif (not ys_res.get("ok")) and (not pg_res.get("ok")):
                    matched = ys_res.get("code") == pg_res.get("code")
                    detail = {"ys_code": ys_res.get("code"), "pg_code": pg_res.get("code"),
                              "ys_msg": ys_res.get("message"), "pg_msg": pg_res.get("message")}
                else:
                    matched = False
                    detail = {"ys": ys_res, "pg": pg_res}
                srep.append({"step": idx + 1, "label": label, "matched": matched,
                             "ys_sql": ys_sql, "pg_sql": pg_sql, **detail})
                if not matched:
                    all_ok = False
                    print(f"[DIVERGE] {sname} #{idx + 1} {label}: {json.dumps(detail, ensure_ascii=False)}")
            matched_n = sum(1 for r in srep if r["matched"])
            report["scenarios"][sname] = {"steps": len(srep), "matched": matched_n,
                                          "diverged": len(srep) - matched_n, "results": srep}
            report["totals"]["steps"] += len(srep)
            report["totals"]["matched"] += matched_n
            report["totals"]["diverged"] += len(srep) - matched_n
            print(f"[{sname}] {matched_n}/{len(srep)} steps matched PostgreSQL 16")
    finally:
        if not args.keep_container:
            run(["docker", "rm", "-f", args.container])

    report["all_matched"] = all_ok
    rp = Path(args.report)
    rp.parent.mkdir(parents=True, exist_ok=True)
    rp.write_text(json.dumps(report, indent=2), encoding="utf-8")
    t = report["totals"]
    print(f"TOTAL {t['matched']}/{t['steps']} matched, {t['diverged']} diverged -> {rp}")
    return 0 if all_ok else 1


if __name__ == "__main__":
    sys.exit(main())
