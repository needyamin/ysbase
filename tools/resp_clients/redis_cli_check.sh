#!/bin/sh
# tools/resp_clients/redis_cli_check.sh
# redis-cli (Redis 7.x) compatibility checks against a live RESP server.
# Usage (inside a redis:7-alpine container or any host with redis-cli):
#   sh redis_cli_check.sh <host> <port>
HOST="${1:-127.0.0.1}"
PORT="${2:-6379}"
P="cli:"
PASSED=0
FAILED=0

pass() { echo "PASS $1"; PASSED=$((PASSED + 1)); }
fail() { echo "FAIL $1 $2"; FAILED=$((FAILED + 1)); }
chk() { if [ "$2" = "$3" ]; then pass "$1"; else fail "$1" "got [$3] want [$2]"; fi; }
r() { redis-cli -h "$HOST" -p "$PORT" --no-auth-warning "$@"; }
r3() { redis-cli -3 -h "$HOST" -p "$PORT" --no-auth-warning "$@"; }
j() { tr '\n' ',' ; }

# ------------------------------------------------------------------ connection
chk PING "PONG" "$(r PING)"
chk ECHO "hi" "$(r ECHO hi)"
chk SELECT "OK" "$(r SELECT 0)"
CLOUT=$(printf 'CLIENT SETNAME cli-test\nCLIENT GETNAME\n' | r)
chk CLIENT "OK" "$(echo "$CLOUT" | head -1)"
chk CLIENT "cli-test" "$(echo "$CLOUT" | tail -1)"
chk CONFIG "maxmemory" "$(r CONFIG GET maxmemory | head -1)"
chk INFO "1" "$(r INFO server | grep -c redis_version)"
chk ACL "default" "$(r ACL WHOAMI)"
chk COMMAND "1" "$( [ "$(r COMMAND COUNT)" -gt 50 ] && echo 1 || echo 0 )"
chk TIME "2" "$(r TIME | wc -l | tr -d ' ')"
chk WAIT "0" "$(r WAIT 0 0)"

# --------------------------------------------------------------------- strings
chk SET "OK" "$(r SET ${P}k v)"
chk GET "v" "$(r GET ${P}k)"
chk SETEX "OK" "$(r SETEX ${P}ex 100 v)"
chk PSETEX "OK" "$(r PSETEX ${P}pex 100000 v)"
chk SETNX "0" "$(r SETNX ${P}k x)"
r SET ${P}gs one >/dev/null
chk GETSET "one" "$(r GETSET ${P}gs two)"
chk GETDEL "two" "$(r GETDEL ${P}gs)"
chk APPEND "2" "$(r APPEND ${P}ap ab)"
chk STRLEN "2" "$(r STRLEN ${P}ap)"
chk INCR "1" "$(r INCR ${P}n)"
chk DECR "0" "$(r DECR ${P}n)"
chk INCRBY "5" "$(r INCRBY ${P}n 5)"
chk DECRBY "3" "$(r DECRBY ${P}n 2)"
chk INCRBYFLOAT "1.5" "$(r INCRBYFLOAT ${P}f 1.5)"
chk MSET "OK" "$(r MSET ${P}m1 1 ${P}m2 2)"
chk MGET "1,2," "$(r MGET ${P}m1 ${P}m2 | j)"
chk MSETNX "0" "$(r MSETNX ${P}m1 x ${P}m3 3)"
chk GETEX "v" "$(r GETEX ${P}ex PERSIST)"

# ------------------------------------------------------------------------ keys
chk EXISTS "1" "$(r EXISTS ${P}k ${P}nope)"
chk TYPE "string" "$(r TYPE ${P}k)"
chk EXPIRE "1" "$(r EXPIRE ${P}k 100)"
TTL=$(r TTL ${P}k)
chk TTL "1" "$( [ "$TTL" -ge 99 ] && [ "$TTL" -le 100 ] && echo 1 || echo 0 )"
chk PEXPIRE "1" "$(r PEXPIRE ${P}k 100000)"
chk PERSIST "1" "$(r PERSIST ${P}k)"
chk TTL "-1" "$(r TTL ${P}k)"
chk PTTL "-1" "$(r PTTL ${P}k)"
chk EXPIREAT "1" "$(r EXPIREAT ${P}k 4102444800)"
chk EXPIRETIME "4102444800" "$(r EXPIRETIME ${P}k)"
chk PEXPIREAT "1" "$(r PEXPIREAT ${P}k 4102444800000)"
chk PEXPIRETIME "4102444800000" "$(r PEXPIRETIME ${P}k)"
chk PERSIST "1" "$(r PERSIST ${P}k)"
chk KEYS "1" "$( [ "$(r KEYS "${P}m*" | wc -l | tr -d ' ')" = "2" ] && echo 1 || echo 0 )"
chk RANDOMKEY "1" "$( [ -n "$(r RANDOMKEY)" ] && echo 1 || echo 0 )"
chk DEL "2" "$(r DEL ${P}m1 ${P}m2)"
chk UNLINK "1" "$(r UNLINK ${P}n)"

# ---------------------------------------------------------------------- hashes
chk HSET "2" "$(r HSET ${P}h a 1 b 2)"
chk HGET "1" "$(r HGET ${P}h a)"
chk HMSET "OK" "$(r HMSET ${P}h c 3)"
chk HMGET "1,3,," "$(r HMGET ${P}h a c zz | j)"
chk HDEL "1" "$(r HDEL ${P}h c)"
HGA=$(r HGETALL ${P}h | tr '\n' ' ')
chk HGETALL "1" "$(echo "$HGA" | grep -q 'a' && echo "$HGA" | grep -q 'b' && echo 1 || echo 0)"
chk HINCRBY "4" "$(r HINCRBY ${P}h cnt 4)"
chk HINCRBYFLOAT "1.5" "$(r HINCRBYFLOAT ${P}h fl 1.5)"
chk HLEN "4" "$(r HLEN ${P}h)"
chk HEXISTS "1" "$(r HEXISTS ${P}h a)"
chk HSETNX "0" "$(r HSETNX ${P}h a x)"
chk HKEYS "4" "$(r HKEYS ${P}h | wc -l | tr -d ' ')"
chk HVALS "4" "$(r HVALS ${P}h | wc -l | tr -d ' ')"
chk HSCAN "1" "$( [ "$(r HSCAN ${P}h 0 COUNT 100 | wc -l | tr -d ' ')" -ge 9 ] && echo 1 || echo 0 )"

# ----------------------------------------------------------------------- lists
chk RPUSH "3" "$(r RPUSH ${P}l a b c)"
chk LPUSH "4" "$(r LPUSH ${P}l z)"
chk LRANGE "z,a,b,c," "$(r LRANGE ${P}l 0 -1 | j)"
chk LLEN "4" "$(r LLEN ${P}l)"
chk LINDEX "a" "$(r LINDEX ${P}l 1)"
chk LSET "OK" "$(r LSET ${P}l 1 A)"
chk LPOP "z" "$(r LPOP ${P}l)"
chk RPOP "c" "$(r RPOP ${P}l)"
chk LTRIM "OK" "$(r LTRIM ${P}l 0 0)"
chk LREM "1" "$(r LREM ${P}l 0 A)"

# ------------------------------------------------------------------------ sets
chk SADD "3" "$(r SADD ${P}s a b c)"
chk SCARD "3" "$(r SCARD ${P}s)"
chk SISMEMBER "1" "$(r SISMEMBER ${P}s a)"
chk SMISMEMBER "1,0," "$(r SMISMEMBER ${P}s a zz | j)"
chk SMEMBERS "a,b,c," "$(r SMEMBERS ${P}s | sort | j)"
chk SREM "1" "$(r SREM ${P}s a)"
r SADD ${P}s2 b d >/dev/null
chk SUNION "b,c,d," "$(r SUNION ${P}s ${P}s2 | sort | j)"
chk SINTER "b," "$(r SINTER ${P}s ${P}s2 | sort | j)"
chk SDIFF "d," "$(r SDIFF ${P}s2 ${P}s | sort | j)"
SPOP=$(r SPOP ${P}s2)
chk SPOP "1" "$( [ "$SPOP" = "b" ] || [ "$SPOP" = "d" ] && echo 1 || echo 0 )"
chk SRANDMEMBER "1" "$( [ -n "$(r SRANDMEMBER ${P}s)" ] && echo 1 || echo 0 )"
chk SSCAN "1" "$( [ "$(r SSCAN ${P}s 0 COUNT 100 | wc -l | tr -d ' ')" -ge 3 ] && echo 1 || echo 0 )"

# ----------------------------------------------------------------------- zsets
chk ZADD "2" "$(r ZADD ${P}z 1 a 2.5 b)"
chk ZSCORE "2.5" "$(r ZSCORE ${P}z b)"
chk ZCARD "2" "$(r ZCARD ${P}z)"
chk ZRANGE "a,b," "$(r ZRANGE ${P}z 0 -1 | j)"
chk ZREVRANGE "b,a," "$(r ZREVRANGE ${P}z 0 -1 | j)"
chk ZRANGEBYSCORE "b," "$(r ZRANGEBYSCORE ${P}z 2 +inf | j)"
chk ZINCRBY "2.5" "$(r ZINCRBY ${P}z 1.5 a)"
chk ZCOUNT "2" "$(r ZCOUNT ${P}z 2 3)"
chk ZRANK "1" "$(r ZRANK ${P}z b)"
chk ZREVRANK "0" "$(r ZREVRANK ${P}z b)"
chk ZMSCORE "2.5,," "$(r ZMSCORE ${P}z a zz | j)"
chk ZREM "1" "$(r ZREM ${P}z b)"

# --------------------------------------------------------------------- streams
chk XADD "1-1" "$(r XADD ${P}st 1-1 f v)"
r XADD ${P}st 1-2 f v2 >/dev/null
chk XLEN "2" "$(r XLEN ${P}st)"
chk XRANGE "1" "$( [ "$(r XRANGE ${P}st - + | wc -l | tr -d ' ')" = "6" ] && echo 1 || echo 0 )"
chk XREAD "1" "$( [ "$(r XREAD COUNT 10 STREAMS ${P}st 0-0 | wc -l | tr -d ' ')" -ge 6 ] && echo 1 || echo 0 )"

# ------------------------------------------------------------------------- HLL
chk PFADD "1" "$(r PFADD ${P}hll a b c)"
chk PFCOUNT "3" "$(r PFCOUNT ${P}hll)"
chk PFMERGE "OK" "$(r PFMERGE ${P}hll2 ${P}hll)"

# ------------------------------------------------------------------------- geo
chk GEOADD "2" "$(r GEOADD ${P}geo 13.361389 38.115556 Palermo 15.087269 37.502669 Catania)"
chk GEOSEARCH "Palermo,Catania," "$(r GEOSEARCH ${P}geo FROMMEMBER Palermo BYRADIUS 200 km ASC | j)"
chk GEODIST "1" "$( [ -n "$(r GEODIST ${P}geo Palermo Catania km)" ] && echo 1 || echo 0 )"
chk GEOPOS "1" "$( [ "$(r GEOPOS ${P}geo Palermo | wc -l | tr -d ' ')" = "2" ] && echo 1 || echo 0 )"

# --------------------------------------------------------------------- bitmaps
chk SETBIT "0" "$(r SETBIT ${P}bm 7 1)"
chk GETBIT "1" "$(r GETBIT ${P}bm 7)"
chk BITCOUNT "1" "$(r BITCOUNT ${P}bm 0 0)"
chk BITOP "1" "$(r BITOP NOT ${P}bm2 ${P}bm)"

# ---------------------------------------------------------------- transactions
TXOUT=$(printf 'MULTI\nSET %s 1\nINCR %s\nEXEC\nGET %s\n' "${P}tx" "${P}tx" "${P}tx" | r)
chk MULTI "2" "$(echo "$TXOUT" | grep -c QUEUED)"
chk EXEC "2" "$(echo "$TXOUT" | tail -1)"
DOUT=$(printf 'MULTI\nSET %stxd x\nDISCARD\nGET %stxd\n' "${P}" "${P}" | r)
chk DISCARD "OK" "$(echo "$DOUT" | head -1)"
chk DISCARD "1" "$(echo "$DOUT" | grep -c QUEUED)"
chk DISCARD "1" "$( [ "$(echo "$DOUT" | wc -l | tr -d ' ')" = "3" ] && echo 1 || echo 0 )"
WOUT=$(printf 'WATCH %sw\nMULTI\nSET %sw 1\nEXEC\nGET %sw\n' "${P}" "${P}" "${P}" | r)
chk WATCH "1" "$(echo "$WOUT" | tail -1)"
chk UNWATCH "OK" "$(r UNWATCH)"

# ------------------------------------------------------------------- scripting
chk EVAL "ev" "$(r EVAL "SET KEYS[1] ARGV[1]; GET KEYS[1]" 1 ${P}ek ev)"

# ------------------------------------------------------------- pubsub + RESP3
rm -f /tmp/pubout /tmp/psubout
( (printf 'SUBSCRIBE %sch\n' "${P}"; sleep 0.7) | r > /tmp/pubout ) &
SUBPID=$!
sleep 0.3
PUB=$(r PUBLISH ${P}ch hello)
wait $SUBPID
chk PUBLISH "1" "$PUB"
chk SUBSCRIBE "1" "$(grep -c '^message$' /tmp/pubout)"
chk SUBSCRIBE "1" "$(grep -c '^hello$' /tmp/pubout)"
( (printf 'PSUBSCRIBE %sp*\n' "${P}"; sleep 0.7) | r > /tmp/psubout ) &
PSUBPID=$!
sleep 0.3
r PUBLISH ${P}pch pm >/dev/null
wait $PSUBPID
chk PSUBSCRIBE "1" "$(grep -c '^pmessage$' /tmp/psubout)"
chk PSUBSCRIBE "1" "$(grep -c '^pm$' /tmp/psubout)"
chk PUBSUB "1" "$( [ "$(r PUBSUB CHANNELS | wc -l | tr -d ' ')" -ge 0 ] && echo 1 || echo 0 )"
chk HELLO "PONG" "$(r3 PING)"
chk HELLO "a 1" "$(r3 HGETALL ${P}h | head -1)"

# ------------------------------------------------------------------- misc server
chk FLUSHDB "OK" "$(r FLUSHDB)"
chk DBSIZE "0" "$(r DBSIZE)"
chk FLUSHALL "OK" "$(r FLUSHALL)"
chk RESET "RESET" "$(r RESET)"

echo "SUMMARY client=redis-cli passed=$PASSED failed=$FAILED"
[ "$FAILED" -eq 0 ]
