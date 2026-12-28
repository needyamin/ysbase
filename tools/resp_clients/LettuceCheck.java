// tools/resp_clients/LettuceCheck.java
// Lettuce 6.3 client compatibility checks against a live RESP server (RESP2 +
// RESP3 connections). Usage: java LettuceCheck <host> <port>
import io.lettuce.core.*;
import io.lettuce.core.api.StatefulRedisConnection;
import io.lettuce.core.api.sync.RedisCommands;
import io.lettuce.core.pubsub.RedisPubSubAdapter;
import io.lettuce.core.pubsub.StatefulRedisPubSubConnection;
import io.lettuce.core.protocol.ProtocolVersion;

import java.util.*;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;

public class LettuceCheck {
    static int passed = 0;
    static int failed = 0;
    static String P = "lettuce:";

    interface Check { void run() throws Exception; }

    static void pass(String cmd) { System.out.println("PASS " + cmd); passed++; }

    static void fail(String cmd, String detail) {
        String d = String.valueOf(detail).replaceAll("[\\r\\n]+", " ");
        if (d.length() > 120) d = d.substring(0, 120);
        System.out.println("FAIL " + cmd + " " + d);
        failed++;
    }

    static void expect(String cmd, Object got, Object want) {
        boolean ok = Objects.equals(got, want) || String.valueOf(got).equals(String.valueOf(want));
        if (ok) pass(cmd); else fail(cmd, "got " + got + " want " + want);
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
        String uri = "redis://" + host + ":" + port;
        RedisClient client = RedisClient.create(uri);
        StatefulRedisConnection<String, String> conn = client.connect();
        RedisCommands<String, String> c = conn.sync();
        try {
            // --------------------------------------------------------- connection
            expect("PING", c.ping(), "PONG");
            expect("ECHO", c.echo("hi"), "hi");
            expect("SELECT", c.select(0), "OK");
            check("CLIENT", c.clientId() > 0, "clientId");
            check("CONFIG", c.configGet("maxmemory").containsKey("maxmemory"), "configGet");
            check("INFO", c.info("server").contains("redis_version"), "info");
            check("TIME", c.time().size() == 2, "time");

            // ------------------------------------------------------------- strings
            expect("SET", c.set(P + "k", "v"), "OK");
            expect("GET", c.get(P + "k"), "v");
            expect("SETEX", c.setex(P + "ex", 100, "v"), "OK");
            expect("PSETEX", c.psetex(P + "pex", 100000, "v"), "OK");
            expect("SETNX", c.setnx(P + "k", "x"), false);
            run("GETSET", () -> { c.set(P + "gs", "one"); expect("GETSET", c.getset(P + "gs", "two"), "one"); });
            expect("GETDEL", c.getdel(P + "gs"), "two");
            expect("APPEND", c.append(P + "ap", "ab"), 2L);
            expect("STRLEN", c.strlen(P + "ap"), 2L);
            expect("INCR", c.incr(P + "n"), 1L);
            expect("DECR", c.decr(P + "n"), 0L);
            expect("INCRBY", c.incrby(P + "n", 5), 5L);
            expect("DECRBY", c.decrby(P + "n", 2), 3L);
            expect("INCRBYFLOAT", c.incrbyfloat(P + "f", 1.5), 1.5);
            expect("MSET", c.mset(Map.of(P + "m1", "1", P + "m2", "2")), "OK");
            expect("MGET", c.mget(P + "m1", P + "m2").stream().map(kv -> kv.getValueOrElse(null)).toList(), Arrays.asList("1", "2"));
            expect("MSETNX", c.msetnx(Map.of(P + "m1", "x", P + "m3", "3")), false);

            // ---------------------------------------------------------------- keys
            expect("EXISTS", c.exists(P + "k"), 1L);
            expect("TYPE", c.type(P + "k"), "string");
            expect("EXPIRE", c.expire(P + "k", 100), true);
            long ttl = c.ttl(P + "k");
            check("TTL", ttl >= 99 && ttl <= 100, "ttl=" + ttl);
            expect("PEXPIRE", c.pexpire(P + "k", 100000), true);
            long pttl = c.pttl(P + "k");
            check("PTTL", pttl > 0 && pttl <= 100000, "pttl=" + pttl);
            expect("EXPIREAT", c.expireat(P + "k", System.currentTimeMillis() / 1000 + 200), true);
            expect("PEXPIREAT", c.pexpireat(P + "k", System.currentTimeMillis() + 200000), true);
            check("EXPIRETIME", c.expiretime(P + "k") > 0, "expiretime");
            check("PEXPIRETIME", c.pexpiretime(P + "k") > 0, "pexpiretime");
            expect("PERSIST", c.persist(P + "k"), true);
            check("RANDOMKEY", c.randomkey() != null, "randomkey");
            List<String> ks = new ArrayList<>(c.keys(P + "m*"));
            Collections.sort(ks);
            expect("KEYS", ks, Arrays.asList(P + "m1", P + "m2"));
            expect("DEL", c.del(P + "m1", P + "m2"), 2L);
            expect("UNLINK", c.unlink(P + "n"), 1L);

            // -------------------------------------------------------------- hashes
            expect("HSET", c.hset(P + "h", "a", "1"), true);
            c.hset(P + "h", "b", "2");
            expect("HGET", c.hget(P + "h", "a"), "1");
            expect("HMGET", c.hmget(P + "h", "a", "zz").stream().map(kv -> kv.getValueOrElse(null)).toList(), Arrays.asList("1", null));
            expect("HDEL", c.hdel(P + "h", "b"), 1L);
            expect("HGETALL", c.hgetall(P + "h"), Map.of("a", "1"));
            expect("HINCRBY", c.hincrby(P + "h", "cnt", 4), 4L);
            expect("HINCRBYFLOAT", c.hincrbyfloat(P + "h", "fl", 1.5), 1.5);
            expect("HLEN", c.hlen(P + "h"), 3L);
            expect("HEXISTS", c.hexists(P + "h", "a"), true);
            expect("HSETNX", c.hsetnx(P + "h", "a", "x"), false);
            check("HKEYS", c.hkeys(P + "h").size() == 3, "hkeys");
            check("HVALS", c.hvals(P + "h").size() == 3, "hvals");
            check("HSCAN", c.hscan(P + "h", ScanArgs.Builder.limit(100)).getMap().size() == 3, "hscan");

            // --------------------------------------------------------------- lists
            expect("RPUSH", c.rpush(P + "l", "a", "b", "c"), 3L);
            expect("LPUSH", c.lpush(P + "l", "z"), 4L);
            expect("LRANGE", c.lrange(P + "l", 0, -1), Arrays.asList("z", "a", "b", "c"));
            expect("LLEN", c.llen(P + "l"), 4L);
            expect("LINDEX", c.lindex(P + "l", 1), "a");
            expect("LSET", c.lset(P + "l", 1, "A"), "OK");
            expect("LPOP", c.lpop(P + "l"), "z");
            expect("RPOP", c.rpop(P + "l"), "c");
            expect("LTRIM", c.ltrim(P + "l", 0, 0), "OK");
            expect("LREM", c.lrem(P + "l", 0, "A"), 1L);

            // ---------------------------------------------------------------- sets
            expect("SADD", c.sadd(P + "s", "a", "b", "c"), 3L);
            expect("SCARD", c.scard(P + "s"), 3L);
            expect("SISMEMBER", c.sismember(P + "s", "a"), true);
            expect("SMISMEMBER", c.smismember(P + "s", "a", "zz"), Arrays.asList(true, false));
            expect("SMEMBERS", new TreeSet<>(c.smembers(P + "s")), new TreeSet<>(Arrays.asList("a", "b", "c")));
            expect("SREM", c.srem(P + "s", "a"), 1L);
            c.sadd(P + "s2", "b", "d");
            expect("SUNION", new TreeSet<>(c.sunion(P + "s", P + "s2")), new TreeSet<>(Arrays.asList("b", "c", "d")));
            expect("SINTER", new TreeSet<>(c.sinter(P + "s", P + "s2")), new TreeSet<>(Arrays.asList("b")));
            expect("SDIFF", new TreeSet<>(c.sdiff(P + "s2", P + "s")), new TreeSet<>(Arrays.asList("d")));
            run("SPOP", () -> { String v = c.spop(P + "s2"); check("SPOP", v.equals("b") || v.equals("d"), "got " + v); });
            check("SRANDMEMBER", c.srandmember(P + "s") != null, "srandmember");
            check("SSCAN", c.sscan(P + "s", ScanArgs.Builder.limit(100)).getValues().size() == 2, "sscan");

            // --------------------------------------------------------------- zsets
            expect("ZADD", c.zadd(P + "z", 1.0, "a"), 1L);
            c.zadd(P + "z", 2.5, "b");
            expect("ZSCORE", c.zscore(P + "z", "b"), 2.5);
            expect("ZCARD", c.zcard(P + "z"), 2L);
            expect("ZRANGE", c.zrange(P + "z", 0, -1), Arrays.asList("a", "b"));
            expect("ZREVRANGE", c.zrevrange(P + "z", 0, -1), Arrays.asList("b", "a"));
            expect("ZRANGEBYSCORE", c.zrangebyscore(P + "z", 2.0, Double.POSITIVE_INFINITY), Arrays.asList("b"));
            expect("ZINCRBY", c.zincrby(P + "z", 1.5, "a"), 2.5);
            expect("ZCOUNT", c.zcount(P + "z", 2.0, 3.0), 2L);
            expect("ZRANK", c.zrank(P + "z", "b"), 1L);
            expect("ZREVRANK", c.zrevrank(P + "z", "b"), 0L);
            expect("ZMSCORE", c.zmscore(P + "z", "a", "zz"), Arrays.asList(2.5, null));
            expect("ZREM", c.zrem(P + "z", "b"), 1L);

            // -------------------------------------------------------------- streams
            expect("XADD", c.xadd(P + "st", new XAddArgs().id("1-1"), "f", "v"), "1-1");
            c.xadd(P + "st", new XAddArgs().id("1-2"), "f", "v2");
            expect("XRANGE", c.xrange(P + "st", Range.unbounded()).size(), 2);
            expect("XLEN", c.xlen(P + "st"), 2L);
            run("XREAD", () -> {
                List<StreamMessage<String, String>> msgs = c.xread(XReadArgs.Builder.count(10),
                        XReadArgs.StreamOffset.from(P + "st", "0-0"));
                check("XREAD", msgs.size() == 2 && msgs.get(0).getId().equals("1-1"), "xread=" + msgs.size());
            });

            // ------------------------------------------------------------------ HLL
            expect("PFADD", c.pfadd(P + "hll", "a", "b", "c"), 1L);
            expect("PFCOUNT", c.pfcount(P + "hll"), 3L);
            expect("PFMERGE", c.pfmerge(P + "hll2", P + "hll"), "OK");

            // ------------------------------------------------------------------ geo
            expect("GEOADD", c.geoadd(P + "geo", 13.361389, 38.115556, "Palermo"), 1L);
            c.geoadd(P + "geo", 15.087269, 37.502669, "Catania");
            run("GEOPOS", () -> check("GEOPOS", c.geopos(P + "geo", "Palermo").get(0) != null, "geopos"));
            run("GEODIST", () -> {
                double d = c.geodist(P + "geo", "Palermo", "Catania", GeoArgs.Unit.km);
                check("GEODIST", d > 160 && d < 170, "dist=" + d);
            });

            // -------------------------------------------------------------- bitmaps
            expect("SETBIT", c.setbit(P + "bm", 7, 1), 0L);
            expect("GETBIT", c.getbit(P + "bm", 7), 1L);
            expect("BITCOUNT", c.bitcount(P + "bm", 0, 0), 1L);
            expect("BITOP", c.bitopAnd(P + "bm2", P + "bm"), 1L);

            // --------------------------------------------------------- transactions
            c.multi();
            c.set(P + "tx", "1");
            c.incr(P + "tx");
            TransactionResult tr = c.exec();
            check("MULTI", tr.size() == 2 && "OK".equals(tr.get(0)), "multi=" + tr);
            expect("EXEC", c.get(P + "tx"), "2");
            c.multi();
            c.set(P + "txd", "x");
            c.discard();
            check("DISCARD", c.get(P + "txd") == null, "discard");
            c.watch(P + "w");
            c.multi();
            c.set(P + "w", "1");
            check("WATCH", c.exec() != null, "watch");
            expect("UNWATCH", c.unwatch(), "OK");

            // ------------------------------------------------------------- scripting
            expect("EVAL", c.eval("SET KEYS[1] ARGV[1]; GET KEYS[1]", ScriptOutputType.VALUE, new String[]{P + "ek"}, new String[]{"ev"}), "ev");

            // ---------------------------------------------------------------- pubsub
            StatefulRedisPubSubConnection<String, String> ps = client.connectPubSub();
            final CountDownLatch subLatch = new CountDownLatch(1);
            final CountDownLatch msgLatch = new CountDownLatch(1);
            final List<String> msgs = Collections.synchronizedList(new ArrayList<>());
            ps.addListener(new RedisPubSubAdapter<String, String>() {
                @Override public void subscribed(String ch, long count) { pass("SUBSCRIBE"); subLatch.countDown(); }
                @Override public void message(String ch, String msg) { msgs.add(msg); msgLatch.countDown(); }
                @Override public void psubscribed(String pattern, long count) { pass("PSUBSCRIBE"); subLatch.countDown(); }
            });
            ps.sync().subscribe(P + "ch");
            subLatch.await(3, TimeUnit.SECONDS);
            expect("PUBLISH", c.publish(P + "ch", "hello"), 1L);
            check("SUBSCRIBE", msgLatch.await(3, TimeUnit.SECONDS) && msgs.contains("hello"), "msgs=" + msgs);
            ps.close();

            // ------------------------------------------------------------ server misc
            expect("FLUSHDB", c.flushdb(), "OK");
            expect("FLUSHALL", c.flushall(), "OK");
            expect("DBSIZE", c.dbsize(), 0L);
        } finally {
            conn.close();
        }

        // ------------------------------------------------------- RESP3 connection
        try {
            ClientOptions opts = ClientOptions.builder().protocolVersion(ProtocolVersion.RESP3).build();
            RedisClient c3 = RedisClient.create(uri);
            c3.setOptions(opts);
            StatefulRedisConnection<String, String> conn3 = c3.connect();
            RedisCommands<String, String> r3 = conn3.sync();
            r3.hset(P + "h3", Map.of("a", "1", "b", "2"));
            Map<String, String> m = r3.hgetall(P + "h3");
            check("HELLO", m.size() == 2 && "1".equals(m.get("a")), "resp3 hgetall=" + m);
            r3.zadd(P + "z3", 1.0, "a");
            r3.zadd(P + "z3", 2.0, "b");
            List<ScoredValue<String>> sv = r3.zrangeWithScores(P + "z3", 0, -1);
            check("HELLO", sv.size() == 2 && sv.get(0).getScore() == 1.0, "resp3 zrangeWithScores=" + sv);
            r3.xadd(P + "s3", new XAddArgs().id("1-1"), "f", "v");
            List<StreamMessage<String, String>> xm = r3.xread(XReadArgs.StreamOffset.from(P + "s3", "0-0"));
            check("HELLO", xm.size() == 1 && "v".equals(xm.get(0).getBody().get("f")), "resp3 xread=" + xm.size());
            conn3.close();
            c3.shutdown();
        } catch (Throwable t) {
            fail("HELLO", "RESP3 connection failed: " + t);
        }

        client.shutdown();
        System.out.println("SUMMARY client=lettuce passed=" + passed + " failed=" + failed);
        if (failed > 0) System.exit(1);
    }
}
