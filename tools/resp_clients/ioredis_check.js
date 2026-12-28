// tools/resp_clients/ioredis_check.js
// ioredis client compatibility checks against a live RESP server.
// Usage: node ioredis_check.js <host> <port>
// Prints "PASS <CMD>" / "FAIL <CMD> <detail>" lines and a SUMMARY line.
const Redis = require("ioredis");

const host = process.argv[2] || "127.0.0.1";
const port = parseInt(process.argv[3] || "6379", 10);
const P = "node:";
let passed = 0;
let failed = 0;

function pass(cmd) { console.log("PASS " + cmd); passed++; }
function fail(cmd, detail) {
  let d = String(detail).replace(/[\r\n]+/g, " ");
  if (d.length > 120) d = d.slice(0, 120);
  console.log("FAIL " + cmd + " " + d);
  failed++;
}
function check(cmd, cond, detail) { if (cond) pass(cmd); else fail(cmd, detail); }
function eqStr(a, b) { return JSON.stringify(a) === JSON.stringify(b); }
async function expect(cmd, want, fn) {
  try {
    const got = await fn();
    if (eqStr(got, want)) pass(cmd);
    else fail(cmd, "got " + JSON.stringify(got) + " want " + JSON.stringify(want));
  } catch (e) {
    fail(cmd, e && e.message ? e.message : String(e));
  }
}
function expectTrue(cmd, fn) {
  return expect(cmd, true, async () => !!(await fn()));
}

(async () => {
  const r = new Redis({ host, port, lazyConnect: true, maxRetriesPerRequest: 1 });
  r.on("error", () => {});
  await r.connect();

  // ------------------------------------------------------------- connection
  await expect("PING", "PONG", () => r.ping());
  await expect("ECHO", "hi", () => r.echo("hi"));
  await expect("SELECT", "OK", () => r.select(0));
  await expectTrue("CLIENT", async () => (await r.client("ID")) > 0);
  await expectTrue("CONFIG", async () => (await r.config("GET", "maxmemory")).length === 2);
  await expectTrue("INFO", async () => (await r.info("server")).includes("redis_version"));
  await expectTrue("COMMAND", async () => (await r.call("COMMAND", "COUNT")) > 50);
  await expect("ACL", "default", () => r.call("ACL", "WHOAMI"));
  await expectTrue("TIME", async () => { const t = await r.time(); return t.length === 2 && parseInt(t[0], 10) > 0; });
  await expect("WAIT", 0, () => r.call("WAIT", 0, 0));

  // ---------------------------------------------------------------- strings
  await expect("SET", "OK", () => r.set(P + "k", "v"));
  await expect("GET", "v", () => r.get(P + "k"));
  await expect("SETEX", "OK", () => r.setex(P + "ex", 100, "v"));
  await expect("PSETEX", "OK", () => r.psetex(P + "pex", 100000, "v"));
  await expect("SETNX", 0, () => r.setnx(P + "k", "x"));
  await expect("GETSET", "one", async () => { await r.set(P + "gs", "one"); return r.call("GETSET", P + "gs", "two"); });
  await expect("GETDEL", "two", () => r.call("GETDEL", P + "gs"));
  await expect("GETEX", "v", async () => { await r.set(P + "ge", "v"); return r.call("GETEX", P + "ge", "PERSIST"); });
  await expect("APPEND", 2, () => r.append(P + "ap", "ab"));
  await expect("STRLEN", 2, () => r.strlen(P + "ap"));
  await expect("INCR", 1, () => r.incr(P + "n"));
  await expect("DECR", 0, () => r.decr(P + "n"));
  await expect("INCRBY", 5, () => r.incrby(P + "n", 5));
  await expect("DECRBY", 3, () => r.decrby(P + "n", 2));
  await expect("INCRBYFLOAT", "1.5", () => r.incrbyfloat(P + "f", 1.5));
  await expect("MSET", "OK", () => r.mset(P + "m1", "1", P + "m2", "2"));
  await expect("MGET", ["1", "2"], () => r.mget(P + "m1", P + "m2"));
  await expect("MSETNX", 0, () => r.msetnx(P + "m1", "x", P + "m3", "3"));

  // ------------------------------------------------------------------- keys
  await expect("EXISTS", 1, () => r.exists(P + "k", P + "nope"));
  await expect("TYPE", "string", () => r.type(P + "k"));
  await expect("EXPIRE", 1, () => r.expire(P + "k", 100));
  await expectTrue("TTL", async () => { const t = await r.ttl(P + "k"); return t >= 99 && t <= 100; });
  await expect("PEXPIRE", 1, () => r.pexpire(P + "k", 100000));
  await expectTrue("PTTL", async () => { const t = await r.pttl(P + "k"); return t > 0 && t <= 100000; });
  await expect("EXPIREAT", 1, () => r.expireat(P + "k", Math.floor(Date.now() / 1000) + 200));
  await expect("PEXPIREAT", 1, () => r.pexpireat(P + "k", Date.now() + 200000));
  await expectTrue("EXPIRETIME", async () => (await r.call("EXPIRETIME", P + "k")) > 0);
  await expectTrue("PEXPIRETIME", async () => (await r.call("PEXPIRETIME", P + "k")) > 0);
  await expect("PERSIST", 1, () => r.persist(P + "k"));
  await expectTrue("RANDOMKEY", async () => (await r.randomkey()).length > 0);
  await expectTrue("KEYS", async () => (await r.keys(P + "m*")).sort().join(",") === P + "m1," + P + "m2");
  await expectTrue("SCAN", async () => {
    let cursor = "0", found = [];
    do {
      const res = await r.scan(cursor, "MATCH", P + "m*", "COUNT", 100);
      cursor = res[0]; found = found.concat(res[1]);
    } while (cursor !== "0");
    return found.sort().join(",") === P + "m1," + P + "m2";
  });
  await expect("DEL", 2, () => r.del(P + "m1", P + "m2"));
  await expect("UNLINK", 1, () => r.unlink(P + "n"));

  // ----------------------------------------------------------------- hashes
  await expect("HSET", 2, () => r.hset(P + "h", "a", "1", "b", "2"));
  await expect("HGET", "1", () => r.hget(P + "h", "a"));
  await expect("HMSET", "OK", () => r.hmset(P + "h", "c", "3"));
  await expect("HMGET", ["1", "3", null], () => r.hmget(P + "h", "a", "c", "zz"));
  await expect("HDEL", 1, () => r.hdel(P + "h", "c"));
  await expect("HGETALL", ["a", "1", "b", "2"], () => r.hgetall(P + "h").then((o) => Object.entries(o).flat()));
  await expect("HINCRBY", 4, () => r.hincrby(P + "h", "cnt", 4));
  await expect("HINCRBYFLOAT", "1.5", () => r.hincrbyfloat(P + "h", "fl", 1.5));
  await expect("HLEN", 4, () => r.hlen(P + "h"));
  await expect("HEXISTS", 1, () => r.hexists(P + "h", "a"));
  await expect("HSETNX", 0, () => r.hsetnx(P + "h", "a", "x"));
  await expectTrue("HKEYS", async () => (await r.hkeys(P + "h")).length === 4);
  await expectTrue("HVALS", async () => (await r.hvals(P + "h")).length === 4);
  await expectTrue("HSCAN", async () => {
    const res = await r.hscan(P + "h", 0, "COUNT", 100);
    return res[1].length >= 8;
  });

  // ------------------------------------------------------------------ lists
  await expect("RPUSH", 3, () => r.rpush(P + "l", "a", "b", "c"));
  await expect("LPUSH", 4, () => r.lpush(P + "l", "z"));
  await expect("LRANGE", ["z", "a", "b", "c"], () => r.lrange(P + "l", 0, -1));
  await expect("LLEN", 4, () => r.llen(P + "l"));
  await expect("LINDEX", "a", () => r.lindex(P + "l", 1));
  await expect("LSET", "OK", () => r.lset(P + "l", 1, "A"));
  await expect("LPOP", "z", () => r.lpop(P + "l"));
  await expect("RPOP", "c", () => r.rpop(P + "l"));
  await expect("LTRIM", "OK", () => r.ltrim(P + "l", 0, 0));
  await expect("LREM", 1, () => r.lrem(P + "l", 0, "A"));

  // ------------------------------------------------------------------- sets
  await expect("SADD", 3, () => r.sadd(P + "s", "a", "b", "c"));
  await expect("SCARD", 3, () => r.scard(P + "s"));
  await expect("SISMEMBER", 1, () => r.sismember(P + "s", "a"));
  await expect("SMISMEMBER", [1, 0], () => r.smismember(P + "s", "a", "zz"));
  await expect("SMEMBERS", ["a", "b", "c"], async () => (await r.smembers(P + "s")).sort());
  await expect("SREM", 1, () => r.srem(P + "s", "a"));
  await r.sadd(P + "s2", "b", "d");
  await expect("SUNION", ["b", "c", "d"], async () => (await r.sunion(P + "s", P + "s2")).sort());
  await expect("SINTER", ["b"], async () => (await r.sinter(P + "s", P + "s2")).sort());
  await expect("SDIFF", ["d"], async () => (await r.sdiff(P + "s2", P + "s")).sort());
  await expectTrue("SPOP", async () => ["b", "d"].includes(await r.spop(P + "s2")));
  await expectTrue("SRANDMEMBER", async () => (await r.srandmember(P + "s")) !== null);
  await expectTrue("SSCAN", async () => (await r.sscan(P + "s", 0, "COUNT", 100))[1].length === 2);

  // ------------------------------------------------------------------ zsets
  await expect("ZADD", 2, () => r.zadd(P + "z", 1, "a", 2.5, "b"));
  await expect("ZSCORE", "2.5", () => r.zscore(P + "z", "b"));
  await expect("ZCARD", 2, () => r.zcard(P + "z"));
  await expect("ZRANGE", ["a", "b"], () => r.zrange(P + "z", 0, -1));
  await expect("ZREVRANGE", ["b", "a"], () => r.zrevrange(P + "z", 0, -1));
  await expect("ZRANGEBYSCORE", ["b"], () => r.zrangebyscore(P + "z", 2, "+inf"));
  await expect("ZINCRBY", "2.5", () => r.zincrby(P + "z", 1.5, "a"));
  await expect("ZCOUNT", 2, () => r.zcount(P + "z", 2, 3));
  await expect("ZRANK", 1, () => r.zrank(P + "z", "b"));
  await expect("ZREVRANK", 0, () => r.zrevrank(P + "z", "b"));
  await expect("ZMSCORE", ["2.5", null], () => r.zmscore(P + "z", "a", "zz"));
  await expect("ZREM", 1, () => r.zrem(P + "z", "b"));
  await expectTrue("ZSCAN", async () => (await r.zscan(P + "z", 0, "COUNT", 100))[1].length >= 2);

  // ---------------------------------------------------------------- streams
  await expect("XADD", "1-1", () => r.xadd(P + "st", "1-1", "f", "v"));
  await r.xadd(P + "st", "1-2", "f", "v2");
  await expect("XRANGE", 2, async () => (await r.xrange(P + "st", "-", "+")).length);
  {
    const res = await r.xread("COUNT", 10, "STREAMS", P + "st", "0-0");
    check("XREAD", res.length === 1 && res[0][0] === P + "st" && res[0][1].length === 2, JSON.stringify(res));
  }
  await expect("XLEN", 2, () => r.xlen(P + "st"));

  // -------------------------------------------------------------------- HLL
  await expect("PFADD", 1, () => r.pfadd(P + "hll", "a", "b", "c"));
  await expect("PFCOUNT", 3, () => r.pfcount(P + "hll"));
  await expect("PFMERGE", "OK", () => r.pfmerge(P + "hll2", P + "hll"));

  // -------------------------------------------------------------------- geo
  await expect("GEOADD", 2, () => r.geoadd(P + "geo", 13.361389, 38.115556, "Palermo", 15.087269, 37.502669, "Catania"));
  await expectTrue("GEOPOS", async () => (await r.geopos(P + "geo", "Palermo"))[0] !== null);
  await expectTrue("GEODIST", async () => { const d = parseFloat(await r.geodist(P + "geo", "Palermo", "Catania", "km")); return d > 160 && d < 170; });
  await expect("GEOSEARCH", ["Palermo", "Catania"], () => r.call("GEOSEARCH", P + "geo", "FROMMEMBER", "Palermo", "BYRADIUS", 200, "km", "ASC"));

  // ---------------------------------------------------------------- bitmaps
  await expect("SETBIT", 0, () => r.setbit(P + "bm", 7, 1));
  await expect("GETBIT", 1, () => r.getbit(P + "bm", 7));
  await expect("BITCOUNT", 1, () => r.bitcount(P + "bm", 0, 0));
  await expect("BITOP", 1, () => r.bitop("NOT", P + "bm2", P + "bm"));

  // ----------------------------------------------------------- transactions
  const tx = await r.multi().set(P + "tx", "1").incr(P + "tx").exec();
  await expectTrue("MULTI", async () => tx[0][1] === "OK" && tx[1][1] === 2);
  await expect("EXEC", "2", () => r.get(P + "tx"));
  await expectTrue("DISCARD", async () => {
    await r.call("MULTI");
    await r.call("SET", P + "txd", "x");
    const res = await r.call("DISCARD");
    const v = await r.get(P + "txd");
    return res === "OK" && v === null;
  });
  await expectTrue("WATCH", async () => {
    await r.watch(P + "w");
    const res = await r.multi().set(P + "w", "1").exec();
    return res !== null;
  });
  await expect("UNWATCH", "OK", () => r.unwatch());

  // --------------------------------------------------------------- pub/sub
  const sub = new Redis({ host, port });
  sub.on("error", () => {});
  await new Promise((resolve) => sub.subscribe(P + "ch", () => resolve()));
  pass("SUBSCRIBE");
  const msgP = new Promise((resolve, reject) => {
    sub.once("message", (ch, msg) => resolve(msg));
    setTimeout(() => reject(new Error("timeout")), 2000);
  });
  await expect("PUBLISH", 1, () => r.publish(P + "ch", "hello"));
  await expect("SUBSCRIBE", "hello", () => msgP);
  const psub = new Redis({ host, port });
  psub.on("error", () => {});
  await new Promise((resolve) => psub.psubscribe(P + "p*", () => resolve()));
  pass("PSUBSCRIBE");
  const pmP = new Promise((resolve, reject) => {
    psub.once("pmessage", (pat, ch, msg) => resolve(msg));
    setTimeout(() => reject(new Error("timeout")), 2000);
  });
  await r.publish(P + "pch", "pm");
  await expect("PSUBSCRIBE", "pm", () => pmP);
  await expect("PUBSUB", 1, () => r.pubsub("NUMPAT"));
  await sub.unsubscribe(P + "ch");
  await sub.quit();
  await psub.punsubscribe(P + "p*");
  await psub.quit();

  // ---------------------------------------------------------------- scripting
  await expect("EVAL", "ev", () => r.eval("SET KEYS[1] ARGV[1]; GET KEYS[1]", 1, P + "ek", "ev"));

  // ------------------------------------------------------------ misc server
  await expect("FLUSHDB", "OK", () => r.flushdb());
  await expect("FLUSHALL", "OK", () => r.flushall());
  await expect("DBSIZE", 0, () => r.dbsize());
  // RESET switches the connection back to RESP2 (same as Redis 7); run it last.
  await expect("RESET", "RESET", () => r.call("RESET"));
  await expect("QUIT", "OK", () => r.quit());

  console.log(`SUMMARY client=ioredis passed=${passed} failed=${failed}`);
  process.exit(failed > 0 ? 1 : 0);
})().catch((e) => {
  console.log("FAIL FATAL " + (e && e.message ? e.message : String(e)));
  console.log(`SUMMARY client=ioredis passed=${passed} failed=${failed + 1}`);
  process.exit(1);
});
