// tools/resp_clients/JedisCheck.java
// Jedis 5.1 client compatibility checks against a live RESP server.
// Usage: java JedisCheck <host> <port>
import redis.clients.jedis.*;
import redis.clients.jedis.params.*;
import redis.clients.jedis.resps.*;
import redis.clients.jedis.args.*;

import java.util.*;

public class JedisCheck {
    static int passed = 0;
    static int failed = 0;
    static String P = "jedis:";

    interface Check { void run() throws Exception; }

    static void pass(String cmd) { System.out.println("PASS " + cmd); passed++; }

    static void fail(String cmd, String detail) {
        String d = String.valueOf(detail).replaceAll("[\\r\\n]+", " ");
        if (d.length() > 120) d = d.substring(0, 120);
        System.out.println("FAIL " + cmd + " " + d);
        failed++;
    }

    static boolean eq(Object a, Object b) {
        if (Objects.equals(a, b)) return true;
        if (a instanceof Map && b instanceof Map) return a.equals(b);
        return String.valueOf(a).equals(String.valueOf(b));
    }

    static void expect(String cmd, Object got, Object want) {
        if (eq(got, want)) pass(cmd); else fail(cmd, "got " + got + " want " + want);
    }

    static void check(String cmd, boolean cond, String detail) {
        if (cond) pass(cmd); else fail(cmd, detail);
    }

    static void run(String cmd, Check c) {
        try { c.run(); } catch (Throwable t) { fail(cmd, t.toString()); }
    }

    public static void main(String[] args) throws Exception {
        String host = args.length >= 2 ? args[0] : "127.0.0.1";
        int port = args.length >= 2 ? Integer.parseInt(args[1]) : 6379;
        try (Jedis j = new Jedis(host, port)) {
            // ------------------------------------------------------ connection
            expect("PING", j.ping(), "PONG");
            expect("ECHO", j.echo("hi"), "hi");
            expect("SELECT", j.select(0), "OK");
            check("CLIENT", j.clientId() > 0, "clientId");
            check("CONFIG", j.configGet("maxmemory").containsKey("maxmemory"), "configGet");
            check("INFO", j.info("server").contains("redis_version"), "info");
            check("COMMAND", j.commandCount() > 50, "commandCount");
            expect("ACL", new String((byte[]) j.sendCommand(Protocol.Command.ACL, "WHOAMI")), "default");
            expect("TIME", j.time().size(), 2);
            expect("RESET", j.reset(), "RESET");

            // --------------------------------------------------------- strings
            expect("SET", j.set(P + "k", "v"), "OK");
            expect("GET", j.get(P + "k"), "v");
            expect("SETEX", j.setex(P + "ex", 100, "v"), "OK");
            expect("PSETEX", j.psetex(P + "pex", 100000, "v"), "OK");
            expect("SETNX", j.setnx(P + "k", "x"), 0L);
            run("GETSET", () -> { j.set(P + "gs", "one"); expect("GETSET", j.getSet(P + "gs", "two"), "one"); });
            expect("GETDEL", j.getDel(P + "gs"), "two");
            expect("APPEND", j.append(P + "ap", "ab"), 2L);
            expect("STRLEN", j.strlen(P + "ap"), 2L);
            expect("INCR", j.incr(P + "n"), 1L);
            expect("DECR", j.decr(P + "n"), 0L);
            expect("INCRBY", j.incrBy(P + "n", 5), 5L);
            expect("DECRBY", j.decrBy(P + "n", 2), 3L);
            expect("INCRBYFLOAT", j.incrByFloat(P + "f", 1.5), "1.5");
            expect("MSET", j.mset(P + "m1", "1", P + "m2", "2"), "OK");
            expect("MGET", j.mget(P + "m1", P + "m2"), Arrays.asList("1", "2"));
            expect("MSETNX", j.msetnx(P + "m1", "x", P + "m3", "3"), 0L);

            // ------------------------------------------------------------ keys
            expect("EXISTS", j.exists(P + "k", P + "nope"), 1L);
            expect("TYPE", j.type(P + "k"), "string");
            expect("EXPIRE", j.expire(P + "k", 100), 1L);
            long ttl = j.ttl(P + "k");
            check("TTL", ttl >= 99 && ttl <= 100, "ttl=" + ttl);
            expect("PEXPIRE", j.pexpire(P + "k", 100000), 1L);
            long pttl = j.pttl(P + "k");
            check("PTTL", pttl > 0 && pttl <= 100000, "pttl=" + pttl);
            expect("EXPIREAT", j.expireAt(P + "k", System.currentTimeMillis() / 1000 + 200), 1L);
            expect("PEXPIREAT", j.pexpireAt(P + "k", System.currentTimeMillis() + 200000), 1L);
            check("EXPIRETIME", j.expireTime(P + "k") > 0, "expiretime");
            check("PEXPIRETIME", j.pexpireTime(P + "k") > 0, "pexpiretime");
            expect("PERSIST", j.persist(P + "k"), 1L);
            check("RANDOMKEY", j.randomKey() != null, "randomkey");
            List<String> ks = new ArrayList<>(j.keys(P + "m*"));
            Collections.sort(ks);
            expect("KEYS", ks, Arrays.asList(P + "m1", P + "m2"));
            check("SCAN", j.scan("0", new ScanParams().match(P + "m*").count(100)).getResult().size() == 2, "scan");
            expect("DEL", j.del(P + "m1", P + "m2"), 2L);
            expect("UNLINK", j.unlink(P + "n"), 1L);

            // ---------------------------------------------------------- hashes
            expect("HSET", j.hset(P + "h", "a", "1"), 1L);
            j.hset(P + "h", "b", "2");
            expect("HGET", j.hget(P + "h", "a"), "1");
            expect("HMSET", j.hmset(P + "h", Map.of("c", "3")), "OK");
            expect("HMGET", j.hmget(P + "h", "a", "c", "zz"), Arrays.asList("1", "3", null));
            expect("HDEL", j.hdel(P + "h", "c"), 1L);
            Map<String, String> hall = new HashMap<>();
            hall.put("a", "1"); hall.put("b", "2");
            expect("HGETALL", j.hgetAll(P + "h"), hall);
            expect("HINCRBY", j.hincrBy(P + "h", "cnt", 4), 4L);
            expect("HINCRBYFLOAT", j.hincrByFloat(P + "h", "fl", 1.5), "1.5");
            expect("HLEN", j.hlen(P + "h"), 4L);
            expect("HEXISTS", j.hexists(P + "h", "a"), true);
            expect("HSETNX", j.hsetnx(P + "h", "a", "x"), 0L);
            check("HKEYS", j.hkeys(P + "h").size() == 4, "hkeys");
            check("HVALS", j.hvals(P + "h").size() == 4, "hvals");
            check("HSCAN", j.hscan(P + "h", "0", new ScanParams().count(100)).getResult().size() == 4, "hscan");

            // ----------------------------------------------------------- lists
            expect("RPUSH", j.rpush(P + "l", "a", "b", "c"), 3L);
            expect("LPUSH", j.lpush(P + "l", "z"), 4L);
            expect("LRANGE", j.lrange(P + "l", 0, -1), Arrays.asList("z", "a", "b", "c"));
            expect("LLEN", j.llen(P + "l"), 4L);
            expect("LINDEX", j.lindex(P + "l", 1), "a");
            expect("LSET", j.lset(P + "l", 1, "A"), "OK");
            expect("LPOP", j.lpop(P + "l"), "z");
            expect("RPOP", j.rpop(P + "l"), "c");
            expect("LTRIM", j.ltrim(P + "l", 0, 0), "OK");
            expect("LREM", j.lrem(P + "l", 0, "A"), 1L);

            // ------------------------------------------------------------ sets
            expect("SADD", j.sadd(P + "s", "a", "b", "c"), 3L);
            expect("SCARD", j.scard(P + "s"), 3L);
            expect("SISMEMBER", j.sismember(P + "s", "a"), true);
            expect("SMISMEMBER", j.smismember(P + "s", "a", "zz"), Arrays.asList(true, false));
            Set<String> sm = new TreeSet<>(j.smembers(P + "s"));
            expect("SMEMBERS", sm, new TreeSet<>(Arrays.asList("a", "b", "c")));
            expect("SREM", j.srem(P + "s", "a"), 1L);
            j.sadd(P + "s2", "b", "d");
            expect("SUNION", new TreeSet<>(j.sunion(P + "s", P + "s2")), new TreeSet<>(Arrays.asList("b", "c", "d")));
            expect("SINTER", new TreeSet<>(j.sinter(P + "s", P + "s2")), new TreeSet<>(Arrays.asList("b")));
            expect("SDIFF", new TreeSet<>(j.sdiff(P + "s2", P + "s")), new TreeSet<>(Arrays.asList("d")));
            run("SPOP", () -> { String v = j.spop(P + "s2"); check("SPOP", v.equals("b") || v.equals("d"), "got " + v); });
            check("SRANDMEMBER", j.srandmember(P + "s") != null, "srandmember");
            check("SSCAN", j.sscan(P + "s", "0", new ScanParams().count(100)).getResult().size() == 2, "sscan");

            // ----------------------------------------------------------- zsets
            expect("ZADD", j.zadd(P + "z", 1.0, "a"), 1L);
            j.zadd(P + "z", 2.5, "b");
            expect("ZSCORE", j.zscore(P + "z", "b"), 2.5);
            expect("ZCARD", j.zcard(P + "z"), 2L);
            expect("ZRANGE", j.zrange(P + "z", 0, -1), Arrays.asList("a", "b"));
            expect("ZREVRANGE", j.zrevrange(P + "z", 0, -1), Arrays.asList("b", "a"));
            expect("ZRANGEBYSCORE", j.zrangeByScore(P + "z", 2.0, Double.POSITIVE_INFINITY), Arrays.asList("b"));
            expect("ZINCRBY", j.zincrby(P + "z", 1.5, "a"), 2.5);
            expect("ZCOUNT", j.zcount(P + "z", 2.0, 3.0), 2L);
            expect("ZRANK", j.zrank(P + "z", "b"), 1L);
            expect("ZREVRANK", j.zrevrank(P + "z", "b"), 0L);
            expect("ZMSCORE", j.zmscore(P + "z", "a", "zz"), Arrays.asList(2.5, null));
            expect("ZREM", j.zrem(P + "z", "b"), 1L);
            check("ZSCAN", j.zscan(P + "z", "0", new ScanParams().count(100)).getResult().size() == 1, "zscan");

            // --------------------------------------------------------- streams
            expect("XADD", j.xadd(P + "st", new StreamEntryID("1-1"), Map.of("f", "v")), "1-1");
            j.xadd(P + "st", new StreamEntryID("1-2"), Map.of("f", "v2"));
            expect("XRANGE", j.xrange(P + "st", "-", "+").size(), 2);
            expect("XLEN", j.xlen(P + "st"), 2L);
            run("XREAD", () -> {
                List<Map.Entry<String, List<StreamEntry>>> res = j.xread(
                        new XReadParams().count(10), Map.of(P + "st", new StreamEntryID("0-0")));
                check("XREAD", res.size() == 1 && res.get(0).getValue().size() == 2, "xread=" + res);
            });

            // ------------------------------------------------------------- HLL
            expect("PFADD", j.pfadd(P + "hll", "a", "b", "c"), 1L);
            expect("PFCOUNT", j.pfcount(P + "hll"), 3L);
            expect("PFMERGE", j.pfmerge(P + "hll2", P + "hll"), "OK");

            // ------------------------------------------------------------- geo
            Map<String, GeoCoordinate> geo = new HashMap<>();
            geo.put("Palermo", new GeoCoordinate(13.361389, 38.115556));
            geo.put("Catania", new GeoCoordinate(15.087269, 37.502669));
            expect("GEOADD", j.geoadd(P + "geo", geo), 2L);
            run("GEOPOS", () -> check("GEOPOS", j.geopos(P + "geo", "Palermo").get(0) != null, "geopos"));
            run("GEODIST", () -> {
                double d = j.geodist(P + "geo", "Palermo", "Catania", GeoUnit.KM);
                check("GEODIST", d > 160 && d < 170, "dist=" + d);
            });

            // --------------------------------------------------------- bitmaps
            expect("SETBIT", j.setbit(P + "bm", 7, true), false);
            expect("GETBIT", j.getbit(P + "bm", 7), true);
            expect("BITCOUNT", j.bitcount(P + "bm", 0, 0), 1L);
            expect("BITOP", j.bitop(BitOP.NOT, P + "bm2", P + "bm"), 1L);

            // ------------------------------------------------------ transactions
            Transaction tx = j.multi();
            tx.set(P + "tx", "1");
            tx.incr(P + "tx");
            List<Object> res = tx.exec();
            check("MULTI", res.size() == 2 && res.get(0).equals("OK") && res.get(1).equals(2L), "multi=" + res);
            expect("EXEC", j.get(P + "tx"), "2");
            Transaction tx2 = j.multi();
            tx2.set(P + "txd", "x");
            tx2.discard();
            check("DISCARD", j.get(P + "txd") == null, "discard");
            j.watch(P + "w");
            Transaction tx3 = j.multi();
            tx3.set(P + "w", "1");
            check("WATCH", tx3.exec() != null, "watch");
            expect("UNWATCH", j.unwatch(), "OK");

            // ---------------------------------------------------------- scripting
            expect("EVAL", j.eval("SET KEYS[1] ARGV[1]; GET KEYS[1]", List.of(P + "ek"), List.of("ev")), "ev");

            // ------------------------------------------------------------- pubsub
            try (Jedis sub = new Jedis(host, port)) {
                final java.util.concurrent.CountDownLatch latch = new java.util.concurrent.CountDownLatch(1);
                final List<String> got = Collections.synchronizedList(new ArrayList<>());
                Thread th = new Thread(() -> sub.subscribe(new JedisPubSub() {
                    @Override public void onSubscribe(String ch, int count) { pass("SUBSCRIBE"); latch.countDown(); }
                    @Override public void onMessage(String ch, String msg) { got.add(msg); }
                    @Override public void onPSubscribe(String pattern, int count) { pass("PSUBSCRIBE"); latch.countDown(); }
                    @Override public void onPMessage(String pattern, String ch, String msg) { got.add(msg); }
                }, P + "ch"));
                th.start();
                latch.await(3, java.util.concurrent.TimeUnit.SECONDS);
                expect("PUBLISH", j.publish(P + "ch", "hello"), 1L);
                for (int i = 0; i < 40 && got.isEmpty(); i++) Thread.sleep(50);
                check("SUBSCRIBE", got.contains("hello"), "got=" + got);
            }

            // --------------------------------------------------------- server misc
            expect("FLUSHDB", j.flushDB(), "OK");
            expect("FLUSHALL", j.flushAll(), "OK");
            expect("DBSIZE", j.dbSize(), 0L);
        }
        System.out.println("SUMMARY client=jedis passed=" + passed + " failed=" + failed);
        if (failed > 0) System.exit(1);
    }
}
