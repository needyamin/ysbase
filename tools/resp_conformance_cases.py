#!/usr/bin/env python3
"""YSBASE M3 RESP3 conformance cases.

A declarative suite of command sequences executed against both YSBASE's RESP3
server and a Redis 7 reference server. Each case runs on a freshly flushed
database. Results are normalised (error codes, unordered-collection sorting,
TTL rounding, float tolerance) and compared differentially.

The same case list is the source for the declared command coverage matrix
(docs/resp/COMMAND_MATRIX.md) and for the per-client compatibility suite.
"""

from __future__ import annotations

import math

# Commands whose replies are compared against Redis 7 differentially.
# (Server/connection commands are validated structurally by the client matrix
# instead: HELLO, AUTH, CLIENT, COMMAND, CONFIG, INFO, ACL, SELECT, QUIT,
# RESET, TIME, WAIT, SHUTDOWN, SUBSCRIBE family, PUBLISH, PUBSUB, EVAL.)
DIFF_SKIP_COMMANDS = {
    "HELLO", "AUTH", "CLIENT", "COMMAND", "CONFIG", "INFO", "ACL", "SELECT",
    "QUIT", "RESET", "TIME", "WAIT", "SHUTDOWN", "SUBSCRIBE", "UNSUBSCRIBE",
    "PSUBSCRIBE", "PUNSUBSCRIBE", "PUBLISH", "PUBSUB", "EVAL", "MULTI", "EXEC",
    "DISCARD", "WATCH", "UNWATCH",
}

# Commands whose array replies are unordered and must be sorted before compare.
UNORDERED_REPLY_COMMANDS = {
    "SMEMBERS", "SUNION", "SINTER", "SDIFF", "HKEYS", "HVALS", "KEYS",
    "SCAN", "HSCAN", "SSCAN", "ZSCAN", "SPOP", "SRANDMEMBER",
}

# Commands with a timing component normalised before comparison.
TTL_COMMANDS = {"TTL", "PTTL"}
# Commands whose replies are inherently non-deterministic across engines.
NONDET_COMMANDS = {"TIME", "INFO", "RANDOMKEY", "SRANDMEMBER", "SPOP", "XADD", "CLIENT", "COMMAND", "CONFIG", "ACL"}

# ---------------------------------------------------------------------------
# Case format: (case_name, [cmd, ...])
# cmd is a tuple: (command, arg1, arg2, ...) with str/int/float/bytes args.
# ---------------------------------------------------------------------------
CASES: list[tuple[str, list[tuple]]] = [
    # ------------------------------------------------------------------ strings
    ("str_basic", [
        ("SET", "k1", "v1"), ("GET", "k1"), ("GET", "missing"),
        ("SET", "k1", "v2", "XX"), ("GET", "k1"),
        ("SET", "k1", "v3", "NX"), ("GET", "k1"),
        ("SET", "k2", "a", "NX"), ("GET", "k2"),
        ("SET", "k2", "b", "XX", "GET"), ("GET", "k2"),
        ("SET", "k3", "x", "GET"), ("SET", "k3", "y", "GET"),
    ]),
    ("str_set_options", [
        ("SET", "k", "v", "EX", 100), ("TTL", "k"), ("TYPE", "k"),
        ("SET", "k", "v2", "KEEPTTL"), ("TTL", "k"),
        ("SET", "k", "v3"), ("TTL", "k"),
        ("SET", "k", "v", "EX", 0),
        ("SET", "k", "v", "EX", "abc"),
        ("SET", "k", "v", "BOGUS"),
        ("SET", "k", "v", "NX", "XX"),
        ("SET", "k", "v", "PX", 100000), ("PTTL", "k"),
        ("SET", "k", "v", "EXAT", 4102444800), ("TTL", "k"),
    ]),
    ("str_setnx_setex", [
        ("SETNX", "a", "1"), ("SETNX", "a", "2"), ("GET", "a"),
        ("SETEX", "b", 100, "hello"), ("GET", "b"), ("TTL", "b"),
        ("PSETEX", "c", 100000, "world"), ("GET", "c"),
        ("SETEX", "b", 0, "x"), ("SETEX", "b", -5, "x"),
        ("PSETEX", "c", "bad", "x"),
    ]),
    ("str_getset_getdel_getex", [
        ("GETSET", "a", "1"), ("GETSET", "a", "2"), ("GET", "a"),
        ("GETDEL", "a"), ("GET", "a"), ("GETDEL", "a"),
        ("SET", "e", "v", "EX", 100), ("GETEX", "e", "PERSIST"), ("TTL", "e"),
        ("GETEX", "e", "EX", 50), ("TTL", "e"),
        ("GETEX", "missing"), ("GETEX", "e", "BOGUS"),
    ]),
    ("str_append_strlen", [
        ("APPEND", "a", "Hello"), ("APPEND", "a", " World"), ("GET", "a"), ("STRLEN", "a"),
        ("STRLEN", "missing"), ("APPEND", "a", ""), ("STRLEN", "a"),
    ]),
    ("str_incr_decr", [
        ("INCR", "c"), ("INCR", "c"), ("INCRBY", "c", 10), ("DECR", "c"), ("DECRBY", "c", 3),
        ("GET", "c"),
        ("SET", "s", "abc"), ("INCR", "s"),
        ("SET", "n", "10"), ("INCR", "n"), ("INCRBY", "n", -3), ("DECRBY", "n", -2),
        ("SET", "max", "9223372036854775807"), ("INCR", "max"),
        ("SET", "min", "-9223372036854775808"), ("DECR", "min"),
        ("SET", "zero", "0"), ("DECR", "zero"),
        ("SET", "sp", " 1"), ("INCR", "sp"),
        ("INCRBY", "c", "x"),
    ]),
    ("str_incrbyfloat", [
        ("SET", "f", "10.50"), ("INCRBYFLOAT", "f", "0.1"), ("INCRBYFLOAT", "f", "-5"),
        ("INCRBYFLOAT", "g", "3.0"), ("INCRBYFLOAT", "g", "1.000000000000000005"),
        ("SET", "bad", "abc"), ("INCRBYFLOAT", "bad", "1"),
        ("INCRBYFLOAT", "f", "abc"),
        ("SET", "e", "1e3"), ("INCRBYFLOAT", "e", "1"),
    ]),
    ("str_mget_mset", [
        ("MSET", "a", "1", "b", "2", "c", "3"), ("MGET", "a", "b", "missing", "c"),
        ("MSET", "a", "1", "b"),
        ("MSETNX", "x", "1", "y", "2"), ("MSETNX", "y", "3", "z", "4"),
        ("MGET", "x", "y", "z"),
        ("SET", "h", "1"), ("HSET", "hh", "f", "v"), ("MGET", "h", "hh"),
    ]),
    ("str_wrongtype", [
        ("LPUSH", "l", "a"), ("GET", "l"), ("APPEND", "l", "x"), ("STRLEN", "l"),
        ("INCR", "l"), ("SET", "l", "v", "GET"), ("GETSET", "l", "v"),
    ]),
    # --------------------------------------------------------------------- keys
    ("key_basic", [
        ("SET", "a", "1"), ("SET", "b", "2"),
        ("EXISTS", "a"), ("EXISTS", "a", "b", "missing"), ("EXISTS", "a", "a"),
        ("TYPE", "a"), ("TYPE", "missing"),
        ("DEL", "a"), ("DEL", "a", "b", "missing"), ("EXISTS", "a", "b"),
        ("SET", "u", "1"), ("UNLINK", "u"), ("EXISTS", "u"),
    ]),
    ("key_expire", [
        ("SET", "a", "1"), ("EXPIRE", "a", 100), ("TTL", "a"), ("PERSIST", "a"), ("TTL", "a"),
        ("PERSIST", "a"), ("EXPIRE", "missing", 10),
        ("EXPIRE", "a", 100, "NX"), ("EXPIRE", "a", 50, "NX"), ("TTL", "a"),
        ("EXPIRE", "a", 200, "XX"), ("TTL", "a"),
        ("EXPIRE", "a", 100, "GT"), ("TTL", "a"),
        ("EXPIRE", "a", 300, "GT"), ("TTL", "a"),
        ("EXPIRE", "a", 100, "LT"), ("TTL", "a"),
        ("EXPIRE", "a", 0), ("EXISTS", "a"),
        ("SET", "b", "1"), ("PEXPIRE", "b", 100000), ("PTTL", "b"),
        ("PEXPIREAT", "b", 4102444800000), ("PEXPIRETIME", "b"), ("EXPIRETIME", "b"),
        ("EXPIREAT", "b", 4102444800), ("TTL", "b"),
        ("SET", "c", "1"), ("EXPIRE", "c", -1), ("EXISTS", "c"),
        ("EXPIRE", "a", "bad"), ("EXPIRE", "a", 10, "ZZ"),
        ("PEXPIRETIME", "missing"), ("EXPIRETIME", "missing"),
    ]),
    ("key_scan_keys", [
        ("MSET", "user:1", "a", "user:2", "b", "user:3", "c", "other", "d"),
        ("KEYS", "user:*"), ("KEYS", "*"), ("KEYS", "user:?"), ("KEYS", "user:[12]"),
        ("KEYS", "nomatch*"),
        ("SCAN", 0, "MATCH", "user:*", "COUNT", 100),
        ("SCAN", "bad"),
        ("SET", "num", "1"), ("TYPE", "num"),
    ]),
    # ------------------------------------------------------------------- hashes
    ("hash_basic", [
        ("HSET", "h", "f1", "v1", "f2", "v2"), ("HGET", "h", "f1"), ("HGET", "h", "nope"),
        ("HSET", "h", "f1", "v1b"), ("HGET", "h", "f1"), ("HLEN", "h"),
        ("HEXISTS", "h", "f1"), ("HEXISTS", "h", "nope"),
        ("HGETALL", "h"), ("HKEYS", "h"), ("HVALS", "h"),
        ("HMGET", "h", "f1", "nope", "f2"),
        ("HSETNX", "h", "f1", "x"), ("HSETNX", "h", "f3", "v3"), ("HGET", "h", "f3"),
        ("HDEL", "h", "f1", "nope"), ("HLEN", "h"), ("HDEL", "h", "f2", "f3"), ("EXISTS", "h"),
        ("HMSET", "h2", "a", "1", "b", "2"), ("HGETALL", "h2"),
        ("HSET", "h", "odd"),
        ("HGETALL", "missing"), ("HLEN", "missing"), ("HGET", "missing", "f"),
    ]),
    ("hash_incr", [
        ("HINCRBY", "h", "n", 5), ("HINCRBY", "h", "n", -2), ("HGET", "h", "n"),
        ("HSET", "h", "s", "abc"), ("HINCRBY", "h", "s", 1),
        ("HINCRBYFLOAT", "h", "f", "1.5"), ("HINCRBYFLOAT", "h", "f", "0.25"),
        ("HINCRBYFLOAT", "h", "s", "1"),
        ("HINCRBYFLOAT", "h", "n", "0.5"),
        ("SET", "str", "x"), ("HSET", "str", "f", "v"), ("HGET", "str", "f"),
    ]),
    ("hash_scan", [
        ("HSET", "h", "a:1", "1", "a:2", "2", "b:1", "3"),
        ("HSCAN", "h", 0, "MATCH", "a:*", "COUNT", 100),
        ("HSCAN", "h", 0, "COUNT", 100),
        ("HSCAN", "missing", 0),
    ]),
    # -------------------------------------------------------------------- lists
    ("list_basic", [
        ("RPUSH", "l", "a", "b", "c"), ("LRANGE", "l", 0, -1), ("LLEN", "l"),
        ("LPUSH", "l", "x", "y"), ("LRANGE", "l", 0, -1),
        ("LINDEX", "l", 0), ("LINDEX", "l", -1), ("LINDEX", "l", 99),
        ("LPOP", "l"), ("RPOP", "l"), ("LRANGE", "l", 0, -1),
        ("LPOP", "l", 2), ("LRANGE", "l", 0, -1),
        ("LPOP", "missing"), ("LPOP", "missing", 2), ("LRANGE", "missing", 0, -1), ("LLEN", "missing"),
        ("RPUSH", "l2", "1", "2", "3", "4", "5"), ("LRANGE", "l2", 1, 2), ("LRANGE", "l2", -2, -1),
        ("LRANGE", "l2", 3, 1), ("LRANGE", "l2", -100, 100),
        ("LPOP", "l2", 0), ("LPOP", "l2", -1),
        ("LPOP", "l2", 99), ("EXISTS", "l2"),
    ]),
    ("list_mutate", [
        ("RPUSH", "l", "a", "b", "c", "d"), ("LSET", "l", 1, "B"), ("LRANGE", "l", 0, -1),
        ("LSET", "l", 99, "x"), ("LSET", "missing", 0, "x"),
        ("LTRIM", "l", 1, 2), ("LRANGE", "l", 0, -1),
        ("RPUSH", "l", "b", "x", "b", "b"), ("LREM", "l", 2, "b"), ("LRANGE", "l", 0, -1),
        ("LREM", "l", -1, "b"), ("LRANGE", "l", 0, -1),
        ("LREM", "l", 0, "x"), ("LRANGE", "l", 0, -1),
        ("LTRIM", "l", 5, 1), ("EXISTS", "l"),
        ("RPUSH", "e", "only"), ("LTRIM", "e", 0, -1), ("LRANGE", "e", 0, -1),
        ("SET", "s", "v"), ("LPUSH", "s", "x"), ("LRANGE", "s", 0, -1),
    ]),
    # --------------------------------------------------------------------- sets
    ("set_basic", [
        ("SADD", "s", "a", "b", "c"), ("SADD", "s", "b", "d"), ("SCARD", "s"),
        ("SISMEMBER", "s", "a"), ("SISMEMBER", "s", "z"),
        ("SMISMEMBER", "s", "a", "z", "c"),
        ("SMEMBERS", "s"), ("SREM", "s", "a", "zz"), ("SMEMBERS", "s"),
        ("SREM", "s", "b", "c", "d"), ("EXISTS", "s"),
        ("SMEMBERS", "missing"), ("SCARD", "missing"), ("SISMEMBER", "missing", "a"),
    ]),
    ("set_ops", [
        ("SADD", "s1", "a", "b", "c", "d"), ("SADD", "s2", "c", "d", "e"),
        ("SUNION", "s1", "s2"), ("SINTER", "s1", "s2"), ("SDIFF", "s1", "s2"),
        ("SDIFF", "s2", "s1"), ("SUNION", "s1", "missing"),
        ("SADD", "s3", "x"), ("SSCAN", "s3", 0, "COUNT", 100),
        ("SPOP", "missing"), ("SPOP", "missing", 2),
        ("SADD", "sp", "only"), ("SPOP", "sp"), ("EXISTS", "sp"),
        ("SADD", "sp2", "a", "b", "c"), ("SPOP", "sp2", 5), ("SCARD", "sp2"),
        ("SADD", "sp3", "a"), ("SPOP", "sp3", 0),
        ("SRANDMEMBER", "missing"), ("SRANDMEMBER", "missing", 2),
    ]),
    # --------------------------------------------------------------- sorted sets
    ("zset_basic", [
        ("ZADD", "z", 1, "a", 2, "b", 3, "c"), ("ZCARD", "z"),
        ("ZSCORE", "z", "a"), ("ZSCORE", "z", "zz"),
        ("ZRANGE", "z", 0, -1), ("ZRANGE", "z", 0, -1, "WITHSCORES"),
        ("ZRANGE", "z", 1, 1), ("ZRANGE", "z", -2, -1), ("ZRANGE", "z", 5, 10),
        ("ZREVRANGE", "z", 0, -1), ("ZREVRANGE", "z", 0, 0, "WITHSCORES"),
        ("ZRANK", "z", "b"), ("ZRANK", "z", "zz"), ("ZREVRANK", "z", "b"),
        ("ZMSCORE", "z", "a", "zz", "c"),
        ("ZADD", "z", 1.5, "a"), ("ZSCORE", "z", "a"), ("ZRANGE", "z", 0, -1),
        ("ZADD", "z", "NX", 9, "a"), ("ZSCORE", "z", "a"),
        ("ZADD", "z", "XX", 9, "new"), ("ZSCORE", "z", "new"),
        ("ZADD", "z", "XX", "CH", 4, "b", 5, "c"), ("ZRANGE", "z", 0, -1, "WITHSCORES"),
        ("ZADD", "z", "GT", 1, "c"), ("ZSCORE", "z", "c"),
        ("ZADD", "z", "GT", "CH", 7, "c"), ("ZSCORE", "z", "c"),
        ("ZADD", "z", "LT", "CH", 2, "c"), ("ZSCORE", "z", "c"),
        ("ZADD", "z", "INCR", 2, "a"), ("ZSCORE", "z", "a"),
        ("ZADD", "z", "NX", "XX", 1, "q"),
        ("ZADD", "z", "GT", "NX", 1, "q"),
        ("ZADD", "z", "INCR", 1, "a", 1, "b"),
        ("ZADD", "z", "nan", "q"),
        ("ZADD", "z", "abc", "q"),
    ]),
    ("zset_range", [
        ("ZADD", "z", 1, "a", 2, "b", 3, "c", 4, "d"),
        ("ZRANGEBYSCORE", "z", 2, 3), ("ZRANGEBYSCORE", "z", "(2", 3),
        ("ZRANGEBYSCORE", "z", "-inf", "+inf"), ("ZRANGEBYSCORE", "z", 2, 3, "WITHSCORES"),
        ("ZRANGEBYSCORE", "z", "-inf", "+inf", "LIMIT", 1, 2),
        ("ZRANGEBYSCORE", "z", 3, 2),
        ("ZRANGE", "z", 3, 1, "BYSCORE"), ("ZRANGE", "z", 3, 1, "BYSCORE", "REV"),
        ("ZRANGE", "z", 3, 1, "BYSCORE", "REV", "LIMIT", 0, 1),
        ("ZRANGE", "z", 0, -1, "REV"),
        ("ZCOUNT", "z", 2, 3), ("ZCOUNT", "z", "(2", "+inf"), ("ZCOUNT", "z", 5, 10),
        ("ZRANGEBYSCORE", "z", "bad", 3),
        ("ZADD", "lex", 0, "a", 0, "b", 0, "c", 0, "d"),
        ("ZRANGE", "lex", "[b", "[c", "BYLEX"), ("ZRANGE", "lex", "-", "+", "BYLEX"),
        ("ZRANGE", "lex", "+", "-", "BYLEX", "REV"), ("ZRANGE", "lex", "(b", "+", "BYLEX"),
        ("ZREM", "z", "a", "zz"), ("ZREM", "z", "b", "c", "d"), ("EXISTS", "z"),
        ("ZCARD", "missing"), ("ZSCORE", "missing", "a"), ("ZRANGE", "missing", 0, -1),
        ("ZSCAN", "lex", 0, "COUNT", 100),
        ("ZINCRBY", "zi", 2.5, "m"), ("ZINCRBY", "zi", -1, "m"), ("ZSCORE", "zi", "m"),
    ]),
    # ------------------------------------------------------------------ streams
    ("stream_basic", [
        ("XADD", "st", "1-1", "f1", "v1", "f2", "v2"),
        ("XADD", "st", "1-2", "f1", "v1b"),
        ("XADD", "st", "2-0", "f1", "v2"),
        ("XLEN", "st"),
        ("XRANGE", "st", "-", "+"),
        ("XRANGE", "st", "1-1", "1-2"),
        ("XRANGE", "st", "-", "+", "COUNT", 2),
        ("XRANGE", "st", "1-2", "+"),
        ("XRANGE", "st", "(1-1", "+"),
        ("XRANGE", "missing", "-", "+"), ("XLEN", "missing"),
        ("XADD", "st", "1-2", "f", "v"),
        ("XADD", "st", "0-0", "f", "v"),
        ("XADD", "st", "bad", "f", "v"),
        ("XADD", "st", "3-0", "f"),
        ("XREAD", "STREAMS", "st", "0-0"),
        ("XREAD", "COUNT", 1, "STREAMS", "st", "0-0"),
        ("XREAD", "STREAMS", "st", "2-0"),
        ("XREAD", "STREAMS", "st", "$"),
        ("XREAD", "STREAMS", "st", "9-9"),
        ("XREAD", "STREAMS", "missing", "0-0"),
        ("XADD", "st2", "5-0", "a", "1", "b", "2"),
        ("XRANGE", "st2", "-", "+"),
        ("SET", "strk", "x"), ("XADD", "strk", "*", "f", "v"), ("XLEN", "strk"),
        ("XREAD", "STREAMS", "strk", "0-0"),
    ]),
    ("stream_maxlen", [
        ("XADD", "m", "1-0", "a", "1"),
        ("XADD", "m", "2-0", "a", "2"),
        ("XADD", "m", "3-0", "a", "3"),
        ("XADD", "m", "MAXLEN", 2, "4-0", "a", "4"),
        ("XRANGE", "m", "-", "+"),
        ("XADD", "m", "MAXLEN", "=", 1, "5-0", "a", "5"),
        ("XRANGE", "m", "-", "+"),
        ("XADD", "m", "MINID", "6-0", "6-0", "a", "6"),
        ("XRANGE", "m", "-", "+"),
        ("XADD", "n", "NOMKSTREAM", "*", "a", "1"), ("EXISTS", "n"),
    ]),
    # ------------------------------------------------------------------ HLL
    ("hll_basic", [
        ("PFADD", "h", "a", "b", "c"), ("PFCOUNT", "h"), ("PFADD", "h", "a"),
        ("PFADD", "h2", "c", "d", "e"), ("PFCOUNT", "h", "h2"),
        ("PFMERGE", "dst", "h", "h2"), ("PFCOUNT", "dst"),
        ("PFADD", "empty"), ("PFCOUNT", "empty"), ("PFCOUNT", "missing"),
        ("SET", "notahll", "plain"), ("PFADD", "notahll", "x"), ("PFCOUNT", "notahll"),
    ]),
    # ------------------------------------------------------------------ geo
    ("geo_basic", [
        ("GEOADD", "Sicily", "13.361389", "38.115556", "Palermo"),
        ("GEOADD", "Sicily", "15.087269", "37.502669", "Catania"),
        ("GEOADD", "Sicily", "2.349014", "48.864716", "Paris"),
        ("ZSCORE", "Sicily", "Palermo"),
        ("GEOSEARCH", "Sicily", "FROMLONLAT", "15", "37", "BYRADIUS", "200", "km", "ASC"),
        ("GEOSEARCH", "Sicily", "FROMLONLAT", "15", "37", "BYRADIUS", "200", "km", "DESC"),
        ("GEOSEARCH", "Sicily", "FROMLONLAT", "15", "37", "BYRADIUS", "200", "km", "ASC", "COUNT", 1),
        ("GEOSEARCH", "Sicily", "FROMMEMBER", "Palermo", "BYRADIUS", "200", "km", "ASC", "WITHDIST"),
        ("GEOSEARCH", "Sicily", "FROMLONLAT", "15", "37", "BYBOX", "400", "400", "km", "ASC", "WITHCOORD", "WITHDIST"),
        ("GEOSEARCH", "Sicily", "FROMLONLAT", "15", "37", "BYBOX", "400", "400", "km", "ASC", "WITHHASH"),
        ("GEODIST", "Sicily", "Palermo", "Catania"),
        ("GEODIST", "Sicily", "Palermo", "Catania", "km"),
        ("GEODIST", "Sicily", "Palermo", "Missing"),
        ("GEOPOS", "Sicily", "Palermo", "Missing"),
        ("GEOSEARCH", "Sicily", "FROMMEMBER", "Missing", "BYRADIUS", "1", "km"),
        ("GEOSEARCH", "missing", "FROMLONLAT", "15", "37", "BYRADIUS", "1", "km"),
        ("GEOADD", "Sicily", "200", "38", "Bad"),
        ("GEOADD", "Sicily", "NX", "15.087269", "37.502669", "Catania"),
        ("GEOADD", "Sicily", "XX", "CH", "15.1", "37.5", "Catania"),
    ]),
    # --------------------------------------------------------------- bitmaps
    ("bitmap_basic", [
        ("SETBIT", "b", 7, 1), ("GETBIT", "b", 7), ("GETBIT", "b", 0), ("GETBIT", "b", 100),
        ("SETBIT", "b", 7, 0), ("GETBIT", "b", 7),
        ("SETBIT", "b", 0, 1), ("SETBIT", "b", 1, 1), ("SETBIT", "b", 2, 1), ("GET", "b"),
        ("BITCOUNT", "b"), ("BITCOUNT", "b", 0, 0), ("BITCOUNT", "b", 0, 0, "BIT"),
        ("SETBIT", "b", 100, 1), ("BITCOUNT", "b"), ("STRLEN", "b"),
        ("SETBIT", "b", -1, 1), ("SETBIT", "b", 1, 2), ("SETBIT", "b", "x", 1),
        ("GETBIT", "missing", 0), ("BITCOUNT", "missing"),
        ("SET", "a", "foobar"),
        ("BITCOUNT", "a"), ("BITCOUNT", "a", 0, 0), ("BITCOUNT", "a", 1, 1),
        ("BITCOUNT", "a", -1, -1), ("BITCOUNT", "a", 0, 5, "BIT"), ("BITCOUNT", "a", 5, 30, "BIT"),
        ("SETBIT", "x", 0, 1), ("SETBIT", "y", 1, 1),
        ("BITOP", "AND", "d1", "x", "y"), ("GET", "d1"),
        ("BITOP", "OR", "d2", "x", "y"), ("GET", "d2"),
        ("BITOP", "XOR", "d3", "x", "y"), ("GET", "d3"),
        ("BITOP", "NOT", "d4", "x"), ("GET", "d4"),
        ("BITOP", "NOT", "d5", "x", "y"),
        ("BITOP", "BAD", "d6", "x"),
        ("BITOP", "AND", "d7", "x", "missing"), ("GET", "d7"),
    ]),
    # ------------------------------------------------------------ transactions
    ("tx_multi_exec", [
        ("MULTI",), ("SET", "a", "1"), ("INCR", "a"), ("GET", "a"), ("EXEC",),
        ("GET", "a"),
        ("MULTI",), ("SET", "b", "2"), ("DISCARD",), ("GET", "b"),
        ("EXEC",), ("DISCARD",),
        ("MULTI",), ("SET", "c", "1"), ("BOGUSCMD", "x"), ("SET", "d", "2"), ("EXEC",), ("GET", "c"), ("GET", "d"),
        ("MULTI",), ("SET", "e", "1"), ("GET",), ("EXEC",), ("GET", "e"),
        ("MULTI",), ("MULTI",), ("EXEC",),
    ]),
    ("tx_watch", [
        ("SET", "w", "1"),
        ("WATCH", "w"), ("MULTI",), ("SET", "w", "2"), ("EXEC",), ("GET", "w"),
        ("WATCH", "w"), ("SET", "w", "3"), ("MULTI",), ("SET", "w", "4"), ("EXEC",), ("GET", "w"),
        ("WATCH", "w"), ("UNWATCH",), ("SET", "w", "5"), ("MULTI",), ("SET", "w", "6"), ("EXEC",), ("GET", "w"),
        ("WATCH", "w"), ("MULTI",), ("WATCH", "w"), ("EXEC",),
        ("MULTI",), ("WATCH", "w"), ("EXEC",),
    ]),
    # --------------------------------------------------------------- misc/type
    ("misc_type_errors", [
        ("SET", "s", "v"), ("LPUSH", "l", "x"), ("SADD", "st", "x"), ("ZADD", "z", 1, "x"), ("HSET", "h", "f", "v"),
        ("GET", "s"), ("GET", "l"), ("LPUSH", "s", "x"), ("SADD", "s", "x"), ("ZADD", "s", 1, "x"),
        ("HSET", "s", "f", "v"), ("GET", "s"), ("TYPE", "s"), ("TYPE", "l"), ("TYPE", "st"), ("TYPE", "z"), ("TYPE", "h"),
        ("ZADD", "z", 1, "m"), ("ZINCRBY", "z", 1, "m"),
        ("EXPIRE", "s", 100), ("TTL", "s"), ("PERSIST", "s"), ("TTL", "s"),
        ("SET", "b", "1"), ("INCRBY", "b", 2), ("INCRBYFLOAT", "b", 1.5), ("GET", "b"),
    ]),
    ("misc_large_and_binary", [
        ("SET", "big", "x" * 100000), ("STRLEN", "big"), ("GET", "big"),
        ("SET", "bin", bytes([0, 1, 2, 255, 254, 0, 65])), ("STRLEN", "bin"),
        ("SETBIT", "bin2", 0, 1), ("SETBIT", "bin2", 15, 1), ("STRLEN", "bin2"), ("BITCOUNT", "bin2"),
        ("SET", b"\x00\xffkey", b"\x00\x01"), ("GET", b"\x00\xffkey"), ("EXISTS", b"\x00\xffkey"),
    ]),
]

# Commands that the server must reject with a deterministic error naming the command.
UNSUPPORTED_PROBE = ["FOOBAR", "SCRIPT", "CLUSTER", "SENTINEL", "OBJECT", "SORT", "BGSAVE", "REPLICAOF", "MEMORY", "XGROUP"]


def norm_error(msg: str) -> str:
    """Reduce an engine error to its code token (first word) for comparison."""
    m = msg.strip()
    if m.startswith("-"):
        m = m[1:]
    code = m.split(" ", 1)[0].strip().upper()
    if code in ("ERR", "WRONGTYPE", "NOPERM", "NOAUTH", "WRONGPASS", "EXECABORT", "NOPROTO", "BUSY", "CROSSSLOT"):
        return code
    # Redis unknown command errors are "ERR unknown command ..." (same code).
    return code or "ERR"


def norm_value(cmd_name: str, value, ttl_like: bool = False):
    """Normalise a reply for differential comparison."""
    if isinstance(value, bytes):
        return value
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, float):
        if math.isnan(value):
            return "nan"
        return round(value, 4)
    if isinstance(value, int):
        return value
    if isinstance(value, (list, tuple)):
        items = [norm_value(cmd_name, v) for v in value]
        if cmd_name in UNORDERED_REPLY_COMMANDS and cmd_name not in ("SCAN", "HSCAN", "SSCAN", "ZSCAN"):
            try:
                return sorted(items, key=lambda x: (str(type(x)), x if isinstance(x, (bytes, int)) else str(x)))
            except Exception:
                return sorted(items, key=lambda x: str(x))
        if cmd_name in ("SCAN", "HSCAN", "SSCAN", "ZSCAN") and len(items) == 2:
            # [cursor, [items...]] — compare cursor 0-ness and sorted items
            return [items[0], sorted(items[1], key=lambda x: str(x)) if isinstance(items[1], list) else items[1]]
        return items
    if isinstance(value, dict):
        return {k: norm_value(cmd_name, v) for k, v in sorted(value.items(), key=lambda kv: str(kv[0]))}
    if value is None:
        return None
    return value


def norm_ttl(cmd_name: str, value):
    """Normalise TTL/PTTL replies (avoid millisecond boundary flakiness)."""
    if isinstance(value, int):
        if value in (-1, -2):
            return value
        if cmd_name == "TTL":
            return "TTL_POS" if value >= 0 else value
        return "PTTL_POS" if value >= 0 else value
    return value
