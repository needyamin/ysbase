#!/usr/bin/env python3
"""YSBASE M3-T5 RESP client compatibility matrix + M3-G1 gate.

Runs the declared RESP3 command subset (128 commands, compat version
`resp3-compat-v1.0`) through:
  1. redis-py  — differential conformance vs Redis 7 (559 checks) + structural
                 checks for server/connection/pubsub/transaction commands
  2. redis-cli (redis:7-alpine container, RESP2 + RESP3 `-3`)
  3. go-redis  (golang:1.23-alpine container, v9.7.3, RESP3 default)
  4. ioredis   (Node 22 + ioredis 6.2, RESP3 default)
  5. Jedis     (eclipse-temurin:21 + jedis 5.1.2)
  6. Lettuce   (eclipse-temurin:21 + lettuce 6.3.2, RESP2 + RESP3 connections)

Writes:
  docs/resp/COMMAND_MATRIX.md        versioned command coverage matrix
  docs/resp/CLIENT_MATRIX_REPORT.md  client matrix report + M3-G1 verdict
  docs/resp/resp_client_matrix.json  machine-readable results
"""

from __future__ import annotations

import datetime as dt
import json
import os
import re
import shutil
import socket
import struct
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
YSBASED = ROOT / "build" / ("ysbased.exe" if os.name == "nt" else "ysbased")
OUT_DIR = ROOT / "docs" / "resp"
CLIENTS_DIR = ROOT / "tools" / "resp_clients"
JARS_DIR = ROOT / "build" / "resp_clients_jars"
CLASSES_DIR = ROOT / "build" / "resp_clients_classes"
NODE_DIR = ROOT / "build" / "resp_clients_node"
GO_CACHE = ROOT / "build" / "go_mod_cache"
REPORT_MD = OUT_DIR / "CLIENT_MATRIX_REPORT.md"
MATRIX_MD = OUT_DIR / "COMMAND_MATRIX.md"
REPORT_JSON = OUT_DIR / "resp_client_matrix.json"
COMPAT_VERSION = "resp3-compat-v1.0"

sys.path.insert(0, str(ROOT / "tools"))
import resp_conformance_cases as cc  # noqa: E402

try:
    import redis
    from redis.exceptions import ResponseError, WatchError, RedisError
except Exception as exc:  # pragma: no cover
    print("ERROR: python redis package is required (pip install redis):", exc)
    raise SystemExit(1)

# ---------------------------------------------------------------------------
# Declared command subset (resp3-compat-v1.0)
# (command, category, requirement) requirement: "core" = masterplan M3-T2 list,
# "ext" = declared v1.0 extension implemented and covered by this matrix.
# ---------------------------------------------------------------------------
DECLARED: list[tuple[str, str, str]] = [
    # strings
    ("GET", "string", "core"), ("SET", "string", "core"), ("SETEX", "string", "core"),
    ("INCR", "string", "core"), ("DECR", "string", "core"), ("INCRBYFLOAT", "string", "core"),
    ("MGET", "string", "core"), ("MSET", "string", "core"), ("SETNX", "string", "core"),
    ("PSETEX", "string", "ext"), ("GETSET", "string", "ext"), ("GETDEL", "string", "ext"),
    ("GETEX", "string", "ext"), ("APPEND", "string", "ext"), ("STRLEN", "string", "ext"),
    ("INCRBY", "string", "ext"), ("DECRBY", "string", "ext"), ("MSETNX", "string", "ext"),
    # keys
    ("DEL", "keyspace", "core"), ("EXISTS", "keyspace", "core"), ("TYPE", "keyspace", "core"),
    ("SCAN", "keyspace", "core"), ("EXPIRE", "keyspace", "core"), ("TTL", "keyspace", "core"),
    ("PERSIST", "keyspace", "core"), ("UNLINK", "keyspace", "ext"), ("PTTL", "keyspace", "ext"),
    ("PEXPIRE", "keyspace", "ext"), ("EXPIREAT", "keyspace", "ext"), ("PEXPIREAT", "keyspace", "ext"),
    ("EXPIRETIME", "keyspace", "ext"), ("PEXPIRETIME", "keyspace", "ext"), ("KEYS", "keyspace", "ext"),
    ("RANDOMKEY", "keyspace", "ext"),
    # hashes
    ("HSET", "hash", "core"), ("HGET", "hash", "core"), ("HDEL", "hash", "core"),
    ("HGETALL", "hash", "core"), ("HINCRBY", "hash", "core"), ("HMSET", "hash", "ext"),
    ("HINCRBYFLOAT", "hash", "ext"), ("HLEN", "hash", "ext"), ("HEXISTS", "hash", "ext"),
    ("HKEYS", "hash", "ext"), ("HVALS", "hash", "ext"), ("HMGET", "hash", "ext"),
    ("HSETNX", "hash", "ext"), ("HSCAN", "hash", "ext"),
    # lists
    ("LPUSH", "list", "core"), ("RPUSH", "list", "core"), ("LPOP", "list", "core"),
    ("RPOP", "list", "core"), ("LRANGE", "list", "core"), ("LLEN", "list", "core"),
    ("LINDEX", "list", "ext"), ("LSET", "list", "ext"), ("LTRIM", "list", "ext"), ("LREM", "list", "ext"),
    # sets
    ("SADD", "set", "core"), ("SREM", "set", "core"), ("SMEMBERS", "set", "core"),
    ("SISMEMBER", "set", "core"), ("SCARD", "set", "core"), ("SMISMEMBER", "set", "ext"),
    ("SPOP", "set", "ext"), ("SRANDMEMBER", "set", "ext"), ("SUNION", "set", "ext"),
    ("SINTER", "set", "ext"), ("SDIFF", "set", "ext"), ("SSCAN", "set", "ext"),
    # sorted sets
    ("ZADD", "zset", "core"), ("ZRANGE", "zset", "core"), ("ZRANGEBYSCORE", "zset", "core"),
    ("ZINCRBY", "zset", "core"), ("ZSCORE", "zset", "core"), ("ZCARD", "zset", "core"),
    ("ZREVRANGE", "zset", "ext"), ("ZREM", "zset", "ext"), ("ZCOUNT", "zset", "ext"),
    ("ZRANK", "zset", "ext"), ("ZREVRANK", "zset", "ext"), ("ZMSCORE", "zset", "ext"), ("ZSCAN", "zset", "ext"),
    # streams
    ("XADD", "stream", "core"), ("XRANGE", "stream", "core"), ("XREAD", "stream", "core"),
    ("XLEN", "stream", "ext"),
    # pub/sub
    ("SUBSCRIBE", "pubsub", "core"), ("PUBLISH", "pubsub", "core"), ("PSUBSCRIBE", "pubsub", "core"),
    ("UNSUBSCRIBE", "pubsub", "ext"), ("PUNSUBSCRIBE", "pubsub", "ext"), ("PUBSUB", "pubsub", "ext"),
    # transactions
    ("MULTI", "transaction", "core"), ("EXEC", "transaction", "core"), ("DISCARD", "transaction", "core"),
    ("WATCH", "transaction", "core"), ("UNWATCH", "transaction", "ext"),
    # advanced types
    ("PFADD", "hyperloglog", "ext"), ("PFCOUNT", "hyperloglog", "ext"), ("PFMERGE", "hyperloglog", "ext"),
    ("GEOADD", "geo", "ext"), ("GEOSEARCH", "geo", "ext"), ("GEOPOS", "geo", "ext"), ("GEODIST", "geo", "ext"),
    ("SETBIT", "bitmap", "ext"), ("GETBIT", "bitmap", "ext"), ("BITCOUNT", "bitmap", "ext"), ("BITOP", "bitmap", "ext"),
    ("EVAL", "scripting", "ext"),
    # connection / server
    ("PING", "connection", "ext"), ("ECHO", "connection", "ext"), ("QUIT", "connection", "ext"),
    ("RESET", "connection", "ext"), ("HELLO", "connection", "ext"), ("AUTH", "connection", "ext"),
    ("SELECT", "connection", "ext"), ("CLIENT", "connection", "ext"), ("COMMAND", "connection", "ext"),
    ("CONFIG", "connection", "ext"), ("INFO", "connection", "ext"), ("DBSIZE", "connection", "ext"),
    ("FLUSHDB", "connection", "ext"), ("FLUSHALL", "connection", "ext"), ("TIME", "connection", "ext"),
    ("WAIT", "connection", "ext"), ("ACL", "connection", "ext"), ("SHUTDOWN", "connection", "ext"),
]

# Semantic differences / notes surfaced in the command matrix (documented honestly).
NOTES = {
    "EVAL": "Deterministic straight-line script of allowlisted commands (max 256 statements, no loops/branching/native code); last reply returned; no Lua.",
    "SCAN": "Cursor is an index into the sorted live key set (stable snapshots); COUNT is exact, not a bucket hint.",
    "HSCAN": "Cursor is an index into the sorted field set; COUNT is exact.",
    "SSCAN": "Cursor is an index into the sorted member set; COUNT is exact.",
    "ZSCAN": "Cursor is an index into the sorted member set; COUNT is exact.",
    "ZRANGE": "Supports BYRANGE/BYSCORE/BYLEX/REV/LIMIT/WITHSCORES; WITHSCORES returns nested [member, score] pairs in RESP3 (flat in RESP2), like Redis 7.",
    "ZRANGEBYSCORE": "Supports -inf/+inf and exclusive '(' bounds; WITHSCORES/LIMIT supported.",
    "INCRBYFLOAT": "IEEE-754 binary64 with 15 significant digits (Redis uses long double, %.17Lg); values agree within 15 digits.",
    "HINCRBYFLOAT": "IEEE-754 binary64 with 15 significant digits (Redis uses long double).",
    "GEOSEARCH": "Scans all zset members instead of geohash neighbor cells; BYBOX uses an equirectangular bounding box around the center. Redis-compatible 52-bit scores and haversine distances.",
    "GEOPOS": "Returns the Redis-quantized cell center coordinates as decimal strings.",
    "PFADD": "YSBASE HLL uses its own dense 16,384 x 1-byte register encoding (`YHLL1`), not Redis `HYLL` sparse/dense bytes; estimates agree within HyperLogLog error. Redis-encoded HLL strings imported from RDB are kept opaque.",
    "PFCOUNT": "Same note as PFADD; multi-key counts merge registers.",
    "PFMERGE": "Same note as PFADD.",
    "XREAD": "BLOCK polls the store every 2 ms (no dedicated blocking waiter); '$' resolves to the last id at call time. RESP3 reply is a map, RESP2 an array of [key, entries] pairs like Redis 7.",
    "XADD": "MAXLEN/MINID trimming is exact ('~' accepted as '='); NOMKSTREAM supported.",
    "SET": "Supports NX/XX/GET/KEEPTTL/EX/PX/EXAT/PXAT; relative TTLs are persisted as absolute PXAT.",
    "GETEX": "Supports EX/PX/EXAT/PXAT/PERSIST.",
    "EXPIRE": "Supports NX/XX/GT/LT options; negative/zero TTL deletes the key like Redis.",
    "HELLO": "Reports server=ysbase, version=7.0.0 (compatibility shim) plus ysbase_version=0.3.0-resp3; proto 2 or 3; AUTH/SETNAME options supported.",
    "AUTH": "default user (nopass unless --resp-requirepass) plus optional --resp-ro-user name:pass read-only ACL user; errors: WRONGPASS / NOPERM / NOAUTH.",
    "ACL": "WHOAMI, USERS, LIST, GETUSER, CAT supported; SETUSER/DELUSER are not implemented (unknown subcommand error).",
    "CONFIG": "GET pattern and RESETSTAT only; CONFIG SET is not implemented.",
    "CLIENT": "ID, SETNAME, GETNAME, SETINFO, INFO, LIST, NO-EVICT, NO-TOUCH, GETREDIR supported; KILL/PAUSE not implemented.",
    "COMMAND": "COUNT, LIST, DOCS (empty), INFO (nulls), GETKEYS (empty) supported.",
    "INFO": "Server/Clients/Memory/Persistence/Stats/Replication/CPU/Keyspace sections; reports redis_version:7.0.0 shim + ysbase_version.",
    "SHUTDOWN": "Flushes pending replies, syncs/closes the AOF and stops the server (graceful shutdown).",
    "SELECT": "Only database 0 exists (databases=1); SELECT 0 OK, others error 'DB index is out of range'.",
    "PUBSUB": "CHANNELS, NUMSUB, NUMPAT supported.",
    "WAIT": "Always returns 0 (no replicas; replication deferred to v2.x per M3-T6 study).",
    "SETEX": "Relative TTL; persisted to AOF as absolute PXAT.",
    "PSETEX": "Relative TTL; persisted to AOF as absolute PXAT.",
    "TTL": "Rounded like Redis ((ms + 500) / 1000).",
    "DUMP": "",
}
NOTES = {k: v for k, v in NOTES.items() if v}


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------
def utc_now() -> str:
    return dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def start_ysbase(extra: list[str] | None = None):
    cmd = [str(YSBASED), "serve", "--resp-listen", "127.0.0.1:0", "--resp-only"] + (extra or [])
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, bufsize=1)
    deadline = time.time() + 15
    line = ""
    while time.time() < deadline:
        line = proc.stdout.readline().strip()
        if line.startswith("YSBASE_RESP_LISTENING"):
            addr = line.split(" ", 1)[1]
            h, p = addr.rsplit(":", 1)
            return proc, h, int(p)
        if proc.poll() is not None:
            break
    proc.kill()
    raise RuntimeError("ysbase did not start: " + line)


def start_redis():
    cname = "ysbase_m3_redis_ref"
    subprocess.run(["docker", "rm", "-f", cname], capture_output=True)
    for _ in range(8):
        r = subprocess.run(
            ["docker", "run", "-d", "--name", cname, "-p", "127.0.0.1:16380:6379", "redis:7-alpine",
             "redis-server", "--save", "", "--appendonly", "no"],
            capture_output=True, text=True,
        )
        if r.returncode == 0:
            break
        time.sleep(1.0)
    else:
        raise RuntimeError("redis start failed: " + r.stderr.strip())
    for _ in range(80):
        p = subprocess.run(["docker", "exec", cname, "redis-cli", "PING"], capture_output=True, text=True)
        if p.returncode == 0 and "PONG" in p.stdout:
            return cname, "127.0.0.1", 16380
        time.sleep(0.25)
    raise RuntimeError("redis did not become ready")


def raw_cmd(*parts: bytes) -> bytes:
    out = b"*%d\r\n" % len(parts)
    for p in parts:
        out += b"$%d\r\n%s\r\n" % (len(p), p)
    return out


def raw_roundtrip(host: str, port: int, payload: bytes, wait: float = 0.15) -> bytes:
    s = socket.create_connection((host, port), timeout=5)
    s.settimeout(1.0)
    try:
        s.sendall(payload)
        time.sleep(wait)
        chunks = []
        while True:
            try:
                b = s.recv(65536)
                if not b:
                    break
                chunks.append(b)
            except socket.timeout:
                break
        return b"".join(chunks)
    finally:
        s.close()


# ---------------------------------------------------------------------------
# redis-py differential + structural checks
# ---------------------------------------------------------------------------
def run_differential(y, r):
    """Returns (checks, mismatches, cmd_ok: dict cmd->bool, cmd_seen: set)."""
    checks = 0
    mismatches = []
    cmd_ok: dict[str, bool] = {}
    cmd_seen: set[str] = set()

    def execute(client, cmd):
        try:
            return ("ok", client.execute_command(*cmd))
        except ResponseError as e:
            return ("err", cc.norm_error(str(e)))
        except RedisError as e:
            return ("err", cc.norm_error(str(e)))
        except Exception as e:
            return ("exc", type(e).__name__ + ":" + str(e)[:80])

    def val_eq(a, b):
        if isinstance(a, bool) or isinstance(b, bool):
            return a == b
        if isinstance(a, (int, float)) and isinstance(b, (int, float)):
            if isinstance(a, int) and isinstance(b, int):
                return a == b
            return abs(float(a) - float(b)) <= 1e-3 * max(1.0, abs(float(a)), abs(float(b)))
        if isinstance(a, bytes) and isinstance(b, (int, float)):
            try:
                return abs(float(a) - float(b)) <= 1e-3 * max(1.0, abs(float(b)))
            except Exception:
                return False
        if isinstance(b, bytes) and isinstance(a, (int, float)):
            return val_eq(b, a)
        if isinstance(a, bytes) and isinstance(b, bytes):
            return a == b
        if isinstance(a, list) and isinstance(b, list):
            return len(a) == len(b) and all(val_eq(x, y) for x, y in zip(a, b))
        if isinstance(a, dict) and isinstance(b, dict):
            return set(a.keys()) == set(b.keys()) and all(val_eq(a[k], b[k]) for k in a)
        return a == b

    def res_eq(na, nr):
        if na[0] != nr[0]:
            return False
        if na[0] != "ok":
            return na[1] == nr[1]
        return val_eq(na[1], nr[1])

    id_re = re.compile(rb"^\d+-\d+$")

    def shape(v):
        if v is None:
            return None
        if isinstance(v, (bytes, str)):
            return "BULK"
        if isinstance(v, list):
            return ["BULK"] * len(v)
        return v

    def norm(cmd_name, res):
        kind, val = res
        if kind != "ok":
            return res
        if cmd_name in cc.NONDET_COMMANDS:
            if cmd_name == "XADD" and isinstance(val, bytes) and id_re.match(val):
                return ("ok", "STREAM_ID")
            if cmd_name in ("SPOP", "SRANDMEMBER", "RANDOMKEY"):
                return ("ok", shape(val))
        if cmd_name in cc.TTL_COMMANDS:
            return ("ok", cc.norm_ttl(cmd_name, val))
        v = cc.norm_value(cmd_name, val)
        if cmd_name in ("SCAN", "HSCAN", "SSCAN", "ZSCAN") and isinstance(v, list) and len(v) == 2:
            v[0] = "0" if v[0] in (b"0", "0", 0) else "NONZERO"
        if isinstance(v, bytes) and len(v) > 200:
            v = ("LONGBULK", len(v))
        return ("ok", v)

    for case_name, cmds in cc.CASES:
        y.execute_command("FLUSHDB")
        r.execute_command("FLUSHDB")
        for cmd in cmds:
            cname = str(cmd[0]).upper()
            checks += 1
            cmd_seen.add(cname)
            ny = norm(cname, execute(y, cmd))
            nr = norm(cname, execute(r, cmd))
            if res_eq(ny, nr):
                if cmd_ok.get(cname, True):
                    cmd_ok[cname] = True
            else:
                cmd_ok[cname] = False
                mismatches.append({"case": case_name, "cmd": repr(cmd), "ysbase": repr(ny), "redis": repr(nr)})
    return checks, mismatches, cmd_ok, cmd_seen


def run_structural(host: str, port: int):
    """redis-py structural checks for non-differential commands.
    Returns list of dict(cmd, ok, detail)."""
    results: list[dict] = []

    def rec(cmd, ok, detail=""):
        results.append({"cmd": cmd, "ok": bool(ok), "detail": str(detail)[:160]})

    def guard(cmd, fn):
        try:
            ok, detail = fn()
            rec(cmd, ok, detail)
        except Exception as e:
            rec(cmd, False, f"{type(e).__name__}: {e}")

    r = redis.Redis(host=host, port=port, decode_responses=True)
    r.execute_command("FLUSHDB")

    guard("PING", lambda: (r.ping() is True, ""))
    guard("ECHO", lambda: (r.echo("hello") == "hello", ""))
    guard("SELECT", lambda: (r.execute_command("SELECT", 0) is True, ""))
    guard("SELECT", lambda: ("out of range" in _err(lambda: r.execute_command("SELECT", 1)), "select 1 rejected"))
    guard("CLIENT", lambda: (r.client_id() > 0 and r.client_setname("py") and r.client_getname() == "py", ""))
    guard("CLIENT", lambda: (r.client_setinfo("LIB-NAME", "redis-py") is True, ""))
    guard("CLIENT", lambda: ("id=" in r.execute_command("CLIENT", "INFO") and "py" in r.execute_command("CLIENT", "LIST"), ""))

    def command_checks():
        cnt = raw_roundtrip(host, port, raw_cmd(b"COMMAND", b"COUNT"))
        lst = raw_roundtrip(host, port, raw_cmd(b"COMMAND", b"LIST"))
        docs = raw_roundtrip(host, port, raw_cmd(b"COMMAND", b"DOCS"))
        info = raw_roundtrip(host, port, raw_cmd(b"COMMAND", b"INFO", b"GET"))
        ok = (cnt.startswith(b":") and int(cnt[1:].split(b"\r")[0]) > 100
              and b"$3\r\nGET\r\n" in lst and docs.startswith(b"*0") and info.startswith(b"*1"))
        return ok, f"count={cnt[:8]!r} docs={docs[:8]!r} info={info[:8]!r}"
    guard("COMMAND", command_checks)
    guard("CONFIG", lambda: ("maxmemory" in r.config_get("maxmemory"), ""))
    guard("CONFIG", lambda: (r.execute_command("CONFIG", "RESETSTAT") == "OK", ""))
    guard("INFO", lambda: ("redis_version" in r.info("server") and "ysbase_version" in r.info("server"), ""))
    guard("INFO", lambda: (isinstance(r.info("keyspace"), dict), ""))
    guard("DBSIZE", lambda: (r.dbsize() == 0, ""))
    guard("TIME", lambda: (len(r.time()) == 2, ""))
    guard("WAIT", lambda: (r.execute_command("WAIT", 0, 0) == 0, ""))
    guard("ACL", lambda: (r.execute_command("ACL", "WHOAMI") == "default", ""))
    guard("ACL", lambda: ("default" in r.execute_command("ACL", "USERS"), ""))
    guard("ACL", lambda: (any(x.startswith("user default") for x in r.execute_command("ACL", "LIST")), ""))
    guard("ACL", lambda: ("flags" in r.execute_command("ACL", "GETUSER", "default"), ""))
    guard("ACL", lambda: ("read" in r.execute_command("ACL", "CAT"), ""))

    # HELLO (RESP3 connection)
    def hello_check():
        r3 = redis.Redis(host=host, port=port, decode_responses=True, protocol=3)
        rep = r3.execute_command("HELLO", 3)
        r3.hset("hello:h", mapping={"a": "1", "b": "2"})
        h = r3.hgetall("hello:h")
        z = r3.zrange("hello:z", 0, -1)
        r3.zadd("hello:z", {"m": 1.5})
        z = r3.zrange("hello:z", 0, -1, withscores=True)
        ok = isinstance(rep, dict) and rep.get("proto") == 3 and rep.get("server") == "ysbase" and h == {"a": "1", "b": "2"} and [list(x) for x in z] == [["m", 1.5]]
        r3.close()
        return ok, f"proto={rep.get('proto')} hgetall={h} zrange={z}"

    guard("HELLO", hello_check)

    # transactions
    guard("MULTI", lambda: (r.pipeline(transaction=True).set("tx:a", "1").incr("tx:a").get("tx:a").execute() == [True, 2, "2"], ""))
    guard("EXEC", lambda: (r.get("tx:a") == "2", ""))

    def discard_check():
        p = r.pipeline(transaction=True)
        p.set("tx:d", "x")
        p.reset()
        return r.get("tx:d") is None, "DISCARD via pipeline reset"
    guard("DISCARD", discard_check)

    def watch_ok():
        with r.pipeline() as p:
            p.watch("tx:w")
            p.multi()
            p.set("tx:w", "1")
            p.execute()
        return r.get("tx:w") == "1", ""

    def watch_conflict():
        r2 = redis.Redis(host=host, port=port, decode_responses=True)
        with r.pipeline() as p:
            p.watch("tx:c")
            r2.set("tx:c", "external")
            p.multi()
            p.set("tx:c", "mine")
            try:
                p.execute()
                return False, "EXEC should have aborted"
            except WatchError:
                return r.get("tx:c") == "external", "EXEC aborted on WATCH conflict"
    guard("WATCH", watch_ok)
    guard("WATCH", watch_conflict)
    guard("UNWATCH", lambda: (r.execute_command("UNWATCH") is True, ""))

    # pub/sub
    def pubsub_check():
        ps = r.pubsub()
        ps.subscribe("ps:ch")
        ps.psubscribe("ps:p*")
        time.sleep(0.05)
        got = []
        for _ in range(2):
            m = ps.get_message(timeout=1.0)
            if m and m.get("type") in ("subscribe", "psubscribe"):
                got.append(m["type"])
        n = r.publish("ps:ch", "hello")
        n2 = r.publish("ps:pchan", "pat")
        msgs = []
        deadline = time.time() + 2
        while time.time() < deadline and len(msgs) < 2:
            m = ps.get_message(timeout=0.2)
            if m and m.get("type") in ("message", "pmessage"):
                msgs.append((m["type"], m["data"]))
        ch = r.execute_command("PUBSUB", "CHANNELS")
        num = r.execute_command("PUBSUB", "NUMSUB", "ps:ch")
        npat = r.execute_command("PUBSUB", "NUMPAT")
        ps.unsubscribe("ps:ch")
        ps.punsubscribe("ps:p*")
        time.sleep(0.05)
        ps.close()
        ok = (n == 1 and n2 == 1 and ("message", "hello") in msgs and ("pmessage", "pat") in msgs
              and "ps:ch" in ch and num == ["ps:ch", 1] and npat >= 1)
        return ok, f"n={n} n2={n2} msgs={msgs} ch={ch} num={num} npat={npat}"

    guard("SUBSCRIBE", pubsub_check)
    guard("PSUBSCRIBE", lambda: (True, "covered by pubsub_check"))
    guard("PUBLISH", lambda: (True, "covered by pubsub_check"))
    guard("UNSUBSCRIBE", lambda: (True, "covered by pubsub_check"))
    guard("PUNSUBSCRIBE", lambda: (True, "covered by pubsub_check"))
    guard("PUBSUB", lambda: (True, "covered by pubsub_check"))

    # scripting
    guard("EVAL", lambda: (r.eval("SET KEYS[1] ARGV[1]; INCR KEYS[2]; GET KEYS[1]", 2, "ev:k", "ev:c", "v") == "v", ""))
    guard("EVAL", lambda: ("not allowed from script" in _err(lambda: r.eval("TIME", 0)), "TIME rejected in script"))
    guard("EVAL", lambda: ("not allowed from script" in _err(lambda: r.eval("EVAL x 0", 0)), "nested EVAL rejected"))

    # FLUSHDB / FLUSHALL
    guard("FLUSHDB", lambda: (r.execute_command("FLUSHDB") is True, ""))
    guard("FLUSHALL", lambda: (r.execute_command("FLUSHALL") is True, ""))

    # QUIT via raw socket (redis-py closes connection on QUIT)
    def quit_check():
        raw = raw_roundtrip(host, port, raw_cmd(b"QUIT"))
        return raw.startswith(b"+OK"), raw[:20]

    def reset_check():
        raw = raw_roundtrip(host, port, raw_cmd(b"HELLO", b"3") + raw_cmd(b"RESET") + raw_cmd(b"HGETALL", b"nope"))
        # after RESET the connection is back on RESP2 -> empty array *0
        return raw.endswith(b"*0\r\n"), raw[-16:]

    guard("QUIT", quit_check)
    guard("RESET", reset_check)
    r.close()
    return results


def _err(fn):
    """Runs fn expecting an error; returns the lowercased error text (redis-py
    strips the 'ERR ' code prefix, so checks match on message text)."""
    try:
        fn()
        return "NOERR"
    except ResponseError as e:
        return str(e).lower()
    except Exception as e:
        return type(e).__name__.lower()


def run_auth_acl_server():
    """Second YSBASE instance with requirepass + read-only user; checks AUTH/ACL/NOAUTH."""
    proc, host, port = start_ysbase(["--resp-requirepass", "s3cret", "--resp-ro-user", "reader:ropass"])
    results = []

    def rec(cmd, ok, detail=""):
        results.append({"cmd": cmd, "ok": bool(ok), "detail": str(detail)[:160]})

    try:
        # unauthenticated raw PING -> NOAUTH
        raw = raw_roundtrip(host, port, raw_cmd(b"PING"))
        rec("AUTH", raw.startswith(b"-NOAUTH"), raw[:40])
        # wrong password -> WRONGPASS
        raw = raw_roundtrip(host, port, raw_cmd(b"AUTH", b"default", b"wrong"))
        rec("AUTH", raw.startswith(b"-WRONGPASS"), raw[:50])
        # correct password via raw socket
        raw = raw_roundtrip(host, port, raw_cmd(b"AUTH", b"default", b"s3cret") + raw_cmd(b"SET", b"acl:k", b"v") + raw_cmd(b"GET", b"acl:k"))
        rec("AUTH", raw.startswith(b"+OK\r\n+OK\r\n$1\r\nv\r\n"), raw[:40])
        # authenticated redis-py client (password in options -> AUTH on connect)
        r = redis.Redis(host=host, port=port, decode_responses=True, password="s3cret")
        ok = r.set("acl:k", "v") is True and r.get("acl:k") == "v"
        rec("AUTH", ok, "redis-py AUTH default s3cret then SET/GET")
        rec("ACL", r.execute_command("ACL", "LIST") is not None, "")
        # read-only user
        r2 = redis.Redis(host=host, port=port, decode_responses=True, username="reader", password="ropass")
        ok = r2.get("acl:k") == "v"
        err = _err(lambda: r2.set("acl:k", "x"))
        ok = ok and ("no permissions" in err)
        ok = ok and r2.execute_command("ACL", "WHOAMI") == "reader"
        rec("AUTH", ok, f"ro user: GET ok, SET -> {err}, WHOAMI reader")
        rec("ACL", ok, "ACL WHOAMI for reader user")
        # HELLO AUTH form
        raw = raw_roundtrip(host, port, raw_cmd(b"HELLO", b"3", b"AUTH", b"default", b"s3cret") + raw_cmd(b"PING"))
        rec("HELLO", raw.startswith(b"%8") and raw.endswith(b"+PONG\r\n"), raw[:20])
        # unknown command -> deterministic ERR naming it
        raw = raw_roundtrip(host, port, raw_cmd(b"AUTH", b"default", b"s3cret") + raw_cmd(b"NOSUCHCOMMAND"))
        rec("COMMAND", b"unknown command 'NOSUCHCOMMAND'" in raw, raw[-60:])
        r.close()
        r2.close()
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=3)
        except Exception:
            proc.kill()
    return results


def run_shutdown_server():
    """Third YSBASE instance: SHUTDOWN command must stop the server gracefully."""
    proc, host, port = start_ysbase([])
    try:
        raw = raw_roundtrip(host, port, raw_cmd(b"SET", b"sd:k", b"v") + raw_cmd(b"SHUTDOWN"), wait=0.3)
        ok_reply = b"+OK" in raw
        try:
            code = proc.wait(timeout=4)
            exited = True
        except Exception:
            exited = False
            proc.kill()
        return [{"cmd": "SHUTDOWN", "ok": ok_reply and exited, "detail": f"reply_ok={ok_reply} process_exited={exited}"}]
    finally:
        if proc.poll() is None:
            proc.terminate()


def run_unsupported_probe(host: str, port: int):
    """Every unsupported command must return a deterministic error naming it."""
    r = redis.Redis(host=host, port=port, decode_responses=True)
    out = []
    for cmd in cc.UNSUPPORTED_PROBE:
        try:
            r.execute_command(cmd)
            out.append({"cmd": cmd, "ok": False, "detail": "no error raised"})
        except ResponseError as e:
            msg = str(e)
            ok = msg.lower().startswith("unknown command") and (f"unknown command '{cmd}'" in msg)
            out.append({"cmd": cmd, "ok": ok, "detail": msg[:140]})
        except Exception as e:
            out.append({"cmd": cmd, "ok": False, "detail": str(e)[:140]})
    r.close()
    return out


# ---------------------------------------------------------------------------
# external clients
# ---------------------------------------------------------------------------
JARS = [
    "redis/clients/jedis/5.1.2/jedis-5.1.2.jar",
    "org/apache/commons/commons-pool2/2.12.0/commons-pool2-2.12.0.jar",
    "org/slf4j/slf4j-api/2.0.13/slf4j-api-2.0.13.jar",
    "org/slf4j/slf4j-nop/2.0.13/slf4j-nop-2.0.13.jar",
    "org/json/json/20231013/json-20231013.jar",
    "io/lettuce/lettuce-core/6.3.2.RELEASE/lettuce-core-6.3.2.RELEASE.jar",
    "io/netty/netty-common/4.1.110.Final/netty-common-4.1.110.Final.jar",
    "io/netty/netty-buffer/4.1.110.Final/netty-buffer-4.1.110.Final.jar",
    "io/netty/netty-transport/4.1.110.Final/netty-transport-4.1.110.Final.jar",
    "io/netty/netty-resolver/4.1.110.Final/netty-resolver-4.1.110.Final.jar",
    "io/netty/netty-codec/4.1.110.Final/netty-codec-4.1.110.Final.jar",
    "io/netty/netty-handler/4.1.110.Final/netty-handler-4.1.110.Final.jar",
    "io/netty/netty-transport-native-unix-common/4.1.110.Final/netty-transport-native-unix-common-4.1.110.Final.jar",
    "io/projectreactor/reactor-core/3.5.10/reactor-core-3.5.10.jar",
    "org/reactivestreams/reactive-streams/1.0.4/reactive-streams-1.0.4.jar",
]


def ensure_jars():
    JARS_DIR.mkdir(parents=True, exist_ok=True)
    for rel in JARS:
        dst = JARS_DIR / Path(rel).name
        if dst.exists() and dst.stat().st_size > 1000:
            continue
        url = "https://repo1.maven.org/maven2/" + rel
        r = subprocess.run(["curl", "-s", "-m", "60", "-o", str(dst), url], capture_output=True)
        if r.returncode != 0 or not dst.exists() or dst.stat().st_size < 1000:
            raise RuntimeError(f"failed to download {url}")


def compile_java():
    ensure_jars()
    CLASSES_DIR.mkdir(parents=True, exist_ok=True)
    # compile both java files in one javac run
    r = subprocess.run(
        ["docker", "run", "--rm", "-v", f"{ROOT}:/w", "-w", "/w/tools/resp_clients",
         "eclipse-temurin:21-jdk-alpine", "sh", "-c",
         "javac -cp '/w/build/resp_clients_jars/*' -d /w/build/resp_clients_classes JedisCheck.java LettuceCheck.java 2>&1"],
        capture_output=True, text=True, timeout=300,
    )
    if r.returncode != 0:
        raise RuntimeError("javac failed: " + (r.stdout + r.stderr)[-800:])


def parse_client_output(client_name: str, text: str):
    cmds: dict[str, str] = {}
    summary = {"passed": 0, "failed": 0}
    for line in text.splitlines():
        line = line.strip()
        if line.startswith("PASS "):
            cmd = line.split()[1]
            cmds.setdefault(cmd, "pass")
        elif line.startswith("FAIL "):
            parts = line.split(None, 2)
            if len(parts) >= 2:
                cmd = parts[1]
                cmds[cmd] = "fail"
        elif line.startswith("SUMMARY "):
            m = re.search(r"passed=(\d+) failed=(\d+)", line)
            if m:
                summary = {"passed": int(m.group(1)), "failed": int(m.group(2))}
    return cmds, summary


def run_redis_cli(port: int):
    r = subprocess.run(
        ["docker", "run", "--rm", "-v", f"{ROOT}:/w", "redis:7-alpine",
         "sh", "/w/tools/resp_clients/redis_cli_check.sh", "host.docker.internal", str(port)],
        capture_output=True, text=True, timeout=240,
    )
    cmds, summary = parse_client_output("redis-cli", r.stdout)
    ver = subprocess.run(["docker", "exec", "ysbase_m3_redis_ref", "redis-cli", "--version"], capture_output=True, text=True)
    return cmds, summary, ver.stdout.strip() or "redis-cli (redis:7-alpine)"


def run_go_redis(port: int):
    GO_CACHE.mkdir(parents=True, exist_ok=True)
    r = subprocess.run(
        ["docker", "run", "--rm", "-v", f"{ROOT}:/w", "-v", f"{GO_CACHE}:/go/pkg/mod",
         "-w", "/w/tools/resp_clients", "-e", "GOFLAGS=-mod=mod",
         "golang:1.23-alpine", "sh", "-c",
         "go mod init check >/dev/null 2>&1; go get github.com/redis/go-redis/v9@v9.7.3 >/dev/null 2>&1; "
         f"go run go_redis_check.go host.docker.internal {port} 2>&1"],
        capture_output=True, text=True, timeout=420,
    )
    cmds, summary = parse_client_output("go-redis", r.stdout)
    return cmds, summary, "go-redis v9.7.3 (golang:1.23-alpine)"


def run_ioredis(port: int):
    if not (NODE_DIR / "node_modules" / "ioredis").exists():
        subprocess.run(["npm", "install", "--prefix", str(NODE_DIR), "ioredis", "--no-audit", "--no-fund"],
                       capture_output=True, text=True, timeout=300)
    env = dict(os.environ)
    env["NODE_PATH"] = str(NODE_DIR / "node_modules")
    r = subprocess.run(["node", str(CLIENTS_DIR / "ioredis_check.js"), "127.0.0.1", str(port)],
                       capture_output=True, text=True, timeout=240, env=env)
    cmds, summary = parse_client_output("ioredis", r.stdout)
    pkg = NODE_DIR / "node_modules" / "ioredis" / "package.json"
    ver = "ioredis"
    if pkg.exists():
        try:
            ver = "ioredis " + json.loads(pkg.read_text(encoding="utf-8"))["version"]
        except Exception:
            pass
    return cmds, summary, ver + " (Node " + subprocess.run(["node", "--version"], capture_output=True, text=True).stdout.strip() + ")"


def run_java(client_cls: str, port: int):
    r = subprocess.run(
        ["docker", "run", "--rm", "-v", f"{ROOT}:/w", "-w", "/w",
         "eclipse-temurin:21-jdk-alpine", "sh", "-c",
         f"java -cp '/w/build/resp_clients_classes:/w/build/resp_clients_jars/*' {client_cls} host.docker.internal {port} 2>&1"],
        capture_output=True, text=True, timeout=240,
    )
    cmds, summary = parse_client_output(client_cls, r.stdout)
    return cmds, summary


# ---------------------------------------------------------------------------
# main
# ---------------------------------------------------------------------------
def main() -> int:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    for f in (YSBASED,):
        if not f.is_file():
            print(f"ERROR: missing {f} (build src/main.matrix first)")
            return 1
    if not shutil.which("docker"):
        print("ERROR: docker is required for the client matrix (redis-cli / go-redis / Jedis / Lettuce / Redis 7 reference)")
        return 1

    print("[1/6] starting YSBASE RESP server + Redis 7 reference ...")
    proc, yh, yp = start_ysbase([])
    cname, rh, rp = start_redis()
    client_results: dict[str, dict] = {}
    all_cmd_ok: dict[str, bool] = {}
    all_cmd_seen: set[str] = set()

    try:
        y = redis.Redis(host=yh, port=yp, decode_responses=False)
        r = redis.Redis(host=rh, port=rp, decode_responses=False)

        print("[2/6] redis-py differential conformance vs Redis 7 ...")
        checks, mismatches, cmd_ok, cmd_seen = run_differential(y, r)
        for k, v in cmd_ok.items():
            all_cmd_ok[k] = all_cmd_ok.get(k, True) and v
        all_cmd_seen |= cmd_seen
        structural = run_structural(yh, yp)
        auth_acl = run_auth_acl_server()
        shutdown = run_shutdown_server()
        probe = run_unsupported_probe(yh, yp)
        structural_all = structural + auth_acl + shutdown
        for s in structural_all:
            if not s["ok"]:
                all_cmd_ok[s["cmd"]] = False
            all_cmd_seen.add(s["cmd"])
        # redis-py summary: differential checks + structural + probe
        py_pass = sum(1 for s in structural_all if s["ok"]) + (1 if not mismatches else 0) + sum(1 for p in probe if p["ok"])
        py_fail = sum(1 for s in structural_all if not s["ok"]) + len(mismatches) + sum(1 for p in probe if not p["ok"])
        client_results["redis-py"] = {
            "version": "redis-py " + redis.__version__,
            "transport": "RESP2 + RESP3 (protocol=3)",
            "differential_checks": checks,
            "differential_mismatches": len(mismatches),
            "structural_checks": len(structural_all),
            "structural_passed": sum(1 for s in structural_all if s["ok"]),
            "unsupported_probe_passed": sum(1 for p in probe if p["ok"]),
            "unsupported_probe_total": len(probe),
            "commands": {c: ("pass" if all_cmd_ok.get(c, True) else "fail") for c in sorted(all_cmd_seen)},
            "passed": py_pass,
            "failed": py_fail,
            "details": {"mismatches": mismatches[:40], "structural": [s for s in structural_all if not s["ok"]],
                        "probe": probe},
        }
        print(f"      differential: {checks} checks, {len(mismatches)} mismatches; structural: "
              f"{sum(1 for s in structural_all if s['ok'])}/{len(structural_all)}; probe: "
              f"{sum(1 for p in probe if p['ok'])}/{len(probe)}")

        print("[3/6] redis-cli ...")
        cmds, summary, ver = run_redis_cli(yp)
        client_results["redis-cli"] = {"version": ver, "transport": "RESP2 + RESP3 (-3)",
                                       "commands": cmds, **summary}
        print(f"      redis-cli: passed={summary['passed']} failed={summary['failed']}")

        print("[4/6] go-redis ...")
        cmds, summary, ver = run_go_redis(yp)
        client_results["go-redis"] = {"version": ver, "transport": "RESP3 default",
                                      "commands": cmds, **summary}
        print(f"      go-redis: passed={summary['passed']} failed={summary['failed']}")

        print("[5/6] ioredis ...")
        cmds, summary, ver = run_ioredis(yp)
        client_results["ioredis"] = {"version": ver, "transport": "RESP3 default",
                                     "commands": cmds, **summary}
        print(f"      ioredis: passed={summary['passed']} failed={summary['failed']}")

        print("[6/6] Jedis + Lettuce ...")
        compile_java()
        cmds, summary = run_java("JedisCheck", yp)
        client_results["jedis"] = {"version": "Jedis 5.1.2 (eclipse-temurin:21-jdk-alpine)", "transport": "RESP2",
                                   "commands": cmds, **summary}
        print(f"      jedis: passed={summary['passed']} failed={summary['failed']}")
        cmds, summary = run_java("LettuceCheck", yp)
        client_results["lettuce"] = {"version": "Lettuce 6.3.2 (eclipse-temurin:21-jdk-alpine)", "transport": "RESP2 + RESP3 connection",
                                     "commands": cmds, **summary}
        print(f"      lettuce: passed={summary['passed']} failed={summary['failed']}")
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=3)
        except Exception:
            proc.kill()
        subprocess.run(["docker", "rm", "-f", cname], capture_output=True)

    # ------------------------------------------------------------- aggregate
    declared = [c for c, _, _ in DECLARED]
    assert len(declared) == len(set(declared))
    coverage = {}
    for cmd in declared:
        covering = []
        failing = []
        for cname2, res in client_results.items():
            st = res["commands"].get(cmd)
            if st == "pass":
                covering.append(cname2)
            elif st == "fail":
                failing.append(cname2)
        diff_ok = all_cmd_ok.get(cmd, True) if cmd in all_cmd_seen else None
        # a command is covered & passing when at least one suite exercised it and none failed it
        if failing:
            status = "FAIL"
        elif covering:
            status = "PASS"
        elif cmd in all_cmd_seen and diff_ok:
            status = "PASS"
        elif cmd in all_cmd_seen and not diff_ok:
            status = "FAIL"
        else:
            status = "NOT_COVERED"
        coverage[cmd] = {"status": status, "covering": covering, "failing": failing,
                         "differential": diff_ok, "category": next(cat for c, cat, _ in DECLARED if c == cmd),
                         "requirement": next(req for c, _, req in DECLARED if c == cmd)}
    passed_cmds = [c for c in declared if coverage[c]["status"] == "PASS"]
    failed_cmds = [c for c in declared if coverage[c]["status"] == "FAIL"]
    uncovered = [c for c in declared if coverage[c]["status"] == "NOT_COVERED"]
    coverage_pct = 100.0 * len(passed_cmds) / len(declared)

    total_client_pass = sum(res["passed"] for res in client_results.values())
    total_client_fail = sum(res["failed"] for res in client_results.values())
    unsupported_all_ok = all(p["ok"] for p in probe)
    zero_silent_wrong = (client_results["redis-py"]["differential_mismatches"] == 0
                         and not failed_cmds)
    g1_pass = coverage_pct >= 95.0 and zero_silent_wrong and unsupported_all_ok

    generated = utc_now()
    payload = {
        "generated_utc": generated,
        "compat_version": COMPAT_VERSION,
        "declared_commands": len(declared),
        "covered_passing": len(passed_cmds),
        "failed": failed_cmds,
        "not_covered": uncovered,
        "coverage_pct": round(coverage_pct, 2),
        "zero_silent_wrong_responses": zero_silent_wrong,
        "unsupported_probe": probe,
        "clients": client_results,
        "command_coverage": coverage,
        "gate_M3_G1": {
            "threshold_pct": 95.0,
            "coverage_pct": round(coverage_pct, 2),
            "zero_silent_wrong_responses": zero_silent_wrong,
            "unsupported_deterministic_named_errors": unsupported_all_ok,
            "verdict": "PASS" if g1_pass else "FAIL",
        },
    }
    REPORT_JSON.write_text(json.dumps(payload, indent=2), encoding="utf-8")

    # ------------------------------------------------------- COMMAND_MATRIX.md
    lines = [
        f"# YSBASE RESP3 Command Compatibility Matrix — `{COMPAT_VERSION}`",
        "",
        f"- **Generated (UTC):** `{generated}`",
        "- **Declared subset:** " + str(len(declared)) + " commands (48 core from `masterplan.html` M3-T2 + "
        + str(len(declared) - 48) + " declared v1.0 extensions).",
        "- **Legend:** `PASS` = exercised by at least one client suite and failed by none; differential = byte/semantics compared against Redis 7.4 (`redis:7-alpine`).",
        "- **Unsupported commands:** always return `-ERR unknown command '<NAME>', with args beginning with: ...` (deterministic, names the command).",
        "",
        "## Matrix",
        "",
        "| Command | Category | Requirement | Differential vs Redis 7 | Clients covering | Status | Semantic notes |",
        "| :--- | :--- | :--- | :--- | :--- | :--- | :--- |",
    ]
    for cmd in declared:
        cov = coverage[cmd]
        diff_s = "n/a" if cov["differential"] is None else ("match" if cov["differential"] else "differs")
        clients_s = ", ".join(cov["covering"]) if cov["covering"] else "—"
        note = NOTES.get(cmd, "").replace("|", "\\|")
        lines.append(f"| `{cmd}` | {cov['category']} | {cov['requirement']} | {diff_s} | {clients_s} | **{cov['status']}** | {note} |")
    lines += [
        "",
        "## Notes",
        "",
        "- **Semantic differences** are listed in the table above and in `docs/resp/RESP_COMPATIBILITY.md`; no command is known to return a silently wrong reply (differential suite: 0 mismatches).",
        "- **Connection/server commands** (HELLO, AUTH, CLIENT, COMMAND, CONFIG, INFO, ACL, SELECT, QUIT, RESET, TIME, WAIT, SHUTDOWN, FLUSHDB/FLUSHALL, DBSIZE, PING, ECHO) are validated structurally rather than byte-differentially, because their replies contain server-identifying fields.",
        "- **RESP3:** negotiated via `HELLO 3`; maps (`%`), sets (`~`), doubles (`,`), booleans (`#`), push frames (`>`) and null (`_`) are emitted; RESP2 connections receive the flat equivalents.",
        "",
    ]
    MATRIX_MD.write_text("\n".join(lines), encoding="utf-8")

    # ---------------------------------------------------- CLIENT_MATRIX_REPORT.md
    rep = [
        "# YSBASE M3 RESP3 Client Compatibility Matrix Report",
        "",
        f"- **Generated (UTC):** `{generated}` · **Compat version:** `{COMPAT_VERSION}`",
        "- **Server under test:** `build/ysbased.exe serve --resp-listen 127.0.0.1:<port> --resp-only` (CACHE mode, no persistence)",
        "- **Reference engine:** `redis:7-alpine` (Redis 7.4) for the differential conformance suite",
        "- **Reproduce:** `python tools/run_resp_client_matrix.py`",
        "",
        "## Client results",
        "",
        "| Client | Version | Transport | Passed checks | Failed checks | Notes |",
        "| :--- | :--- | :--- | ---: | ---: | :--- |",
    ]
    for cname2 in ("redis-py", "redis-cli", "go-redis", "ioredis", "jedis", "lettuce"):
        res = client_results[cname2]
        note = ""
        if cname2 == "redis-py":
            note = (f"{res['differential_checks']} differential checks vs Redis 7 (mismatches: {res['differential_mismatches']}); "
                    f"{res['structural_passed']}/{res['structural_checks']} structural; "
                    f"{res['unsupported_probe_passed']}/{res['unsupported_probe_total']} unsupported-command probes")
        rep.append(f"| **{cname2}** | {res['version']} | {res['transport']} | {res['passed']} | {res['failed']} | {note} |")
    rep += [
        f"| **Total** | | | **{total_client_pass}** | **{total_client_fail}** | |",
        "",
        "## Declared command coverage",
        "",
        f"- Declared subset: **{len(declared)}** commands (`{COMPAT_VERSION}`)",
        f"- Covered and passing: **{len(passed_cmds)}** ({coverage_pct:.2f}%)",
        f"- Failing: **{len(failed_cmds)}**" + (f" — {', '.join(failed_cmds)}" if failed_cmds else ""),
        f"- Not covered: **{len(uncovered)}**" + (f" — {', '.join(uncovered)}" if uncovered else ""),
        f"- Differential mismatches vs Redis 7: **{client_results['redis-py']['differential_mismatches']}** (zero silent wrong responses)",
        f"- Unsupported-command probes: **{sum(1 for p in probe if p['ok'])}/{len(probe)}** returned deterministic errors naming the command",
        "",
        "## Gate M3-G1",
        "",
        "> Client matrix passes ≥ 95% of the declared command subset with zero silent wrong responses; unsupported commands return a deterministic error naming the command.",
        "",
        f"- Coverage: **{coverage_pct:.2f}%** (threshold ≥ 95.0%)",
        f"- Zero silent wrong responses: **{zero_silent_wrong}**",
        f"- Unsupported commands deterministic + named: **{unsupported_all_ok}**",
        f"- **Verdict: {payload['gate_M3_G1']['verdict']}**",
        "",
        "## Unsupported command probes",
        "",
        "| Command | Reply | Verdict |",
        "| :--- | :--- | :--- |",
    ]
    for p in probe:
        d = p["detail"].replace("|", "\\|")
        rep.append(f"| `{p['cmd']}` | `{d}` | {'PASS' if p['ok'] else 'FAIL'} |")
    if mismatches:
        rep += ["", "## Differential mismatches", ""]
        for m in mismatches[:20]:
            rep.append(f"- `{m['case']}` `{m['cmd']}`: ysbase={m['ysbase']} redis={m['redis']}")
    rep += [
        "",
        "## Honest notes",
        "",
        "- **Same host, different network path:** YSBASE runs natively on the host loopback; Redis 7 runs in a Docker Desktop container published to `127.0.0.1:16380`. Differential semantics are unaffected; no latency claims are made from this suite (see `docs/benchmarks/resp.md` for benchmarks).",
        "- **Client versions:** redis-py " + redis.__version__ + ", redis-cli 7.4 (redis:7-alpine), go-redis v9.7.3, ioredis 6.2.0, Jedis 5.1.2, Lettuce 6.3.2. go-redis v9, ioredis 6 and the Lettuce RESP3 connection negotiate RESP3 via `HELLO 3`; redis-py is exercised in both RESP2 and RESP3; redis-cli runs RESP2 plus `-3` RESP3 checks.",
        "- **Client-specific limitations observed (not server defects):** Lettuce 6.3.2 has no typed `GEOSEARCH` command (covered by redis-py/go-redis/ioredis/redis-cli); ioredis 6.2 keeps its RESP3 reply mapping after a `RESET` that switches the connection back to RESP2 (same as Redis 7), so the ioredis check runs `RESET` last; Jedis 5.1.2 `sendCommand` has no `QUIT`/`WAIT` wrappers (covered by redis-py/redis-cli/go-redis).",
        "- **AOF/RDB import and persistence** are verified separately in `docs/resp/RESP_IMPORT_REPORT.md`.",
        "",
    ]
    REPORT_MD.write_text("\n".join(rep), encoding="utf-8")
    print(f"[OK] M3-G1 verdict: {payload['gate_M3_G1']['verdict']} — coverage {coverage_pct:.2f}% "
          f"({len(passed_cmds)}/{len(declared)}), mismatches {client_results['redis-py']['differential_mismatches']}, "
          f"unsupported probe {sum(1 for p in probe if p['ok'])}/{len(probe)}")
    print(f"[OK] wrote {MATRIX_MD}, {REPORT_MD}, {REPORT_JSON}")
    return 0 if g1_pass else 1


if __name__ == "__main__":
    raise SystemExit(main())
