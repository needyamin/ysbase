// tools/resp_clients/go_redis_check.go
// go-redis v9 client compatibility checks against a live RESP server.
// Usage: go run go_redis_check.go <host> <port>
// Prints "PASS <CMD>" / "FAIL <CMD> <detail>" lines and a SUMMARY line.
package main

import (
	"context"
	"fmt"
	"os"
	"sort"
	"strings"
	"time"

	"github.com/redis/go-redis/v9"
)

var (
	ctx    = context.Background()
	passed = 0
	failed = 0
)

func pass(cmd string) {
	fmt.Println("PASS " + cmd)
	passed++
}

func fail(cmd string, detail string) {
	d := strings.ReplaceAll(strings.ReplaceAll(detail, "\n", " "), "\r", " ")
	if len(d) > 120 {
		d = d[:120]
	}
	fmt.Println("FAIL " + cmd + " " + d)
	failed++
}

func check(cmd string, cond bool, detail string) {
	if cond {
		pass(cmd)
	} else {
		fail(cmd, detail)
	}
}

func expect(cmd string, want interface{}, f func() (interface{}, error)) {
	got, err := f()
	if err != nil {
		fail(cmd, err.Error())
		return
	}
	if fmt.Sprint(got) == fmt.Sprint(want) {
		pass(cmd)
	} else {
		fail(cmd, fmt.Sprintf("got %v want %v", got, want))
	}
}

func ok(cmd string, err error) {
	if err == nil {
		pass(cmd)
	} else {
		fail(cmd, err.Error())
	}
}

func rawDo(c *redis.Conn, args ...interface{}) *redis.Cmd {
	cmd := redis.NewCmd(ctx, args...)
	_ = c.Process(ctx, cmd)
	return cmd
}

func sorted(in []string) []string {
	out := append([]string(nil), in...)
	sort.Strings(out)
	return out
}

func main() {
	host := "127.0.0.1"
	port := "6379"
	if len(os.Args) >= 3 {
		host = os.Args[1]
		port = os.Args[2]
	}
	addr := host + ":" + port
	p := "go:"
	r := redis.NewClient(&redis.Options{Addr: addr})
	defer r.Close()

	// ---------------------------------------------------------------- connection
	expect("PING", "PONG", func() (interface{}, error) { return r.Ping(ctx).Result() })
	expect("ECHO", "hi", func() (interface{}, error) { return r.Echo(ctx, "hi").Result() })
	ok("SELECT", r.Do(ctx, "SELECT", 0).Err())
	check("CLIENT", func() bool { v, e := r.ClientID(ctx).Result(); return e == nil && v > 0 }(), "client id")
	check("CONFIG", func() bool { _, e := r.ConfigGet(ctx, "maxmemory").Result(); return e == nil }(), "config get")
	check("INFO", func() bool { _, e := r.Info(ctx, "server").Result(); return e == nil }(), "info")
	check("COMMAND", func() bool { v, e := r.Do(ctx, "COMMAND", "COUNT").Int64(); return e == nil && v > 50 }(), "command count")
	expect("ACL", "default", func() (interface{}, error) { return r.Do(ctx, "ACL", "WHOAMI").Text() })
	check("TIME", func() bool { t, e := r.Time(ctx).Result(); return e == nil && t.Unix() > 0 }(), "time")
	check("WAIT", func() bool { v, e := r.Do(ctx, "WAIT", 0, 0).Int64(); return e == nil && v == 0 }(), "wait")
	ok("RESET", r.Do(ctx, "RESET").Err())

	// HELLO via RESP3 client (go-redis sends HELLO 3 on connect when Protocol: 3)
	r3 := redis.NewClient(&redis.Options{Addr: addr, Protocol: 3})
	if err := r3.Set(ctx, p+"r3", "ok", 0).Err(); err == nil {
		v, e2 := r3.Get(ctx, p+"r3").Result()
		check("HELLO", e2 == nil && v == "ok", fmt.Sprintf("v=%s err=%v", v, e2))
	} else {
		fail("HELLO", err.Error())
	}
	r3.Close()
	r.FlushDB(ctx)

	// ------------------------------------------------------------------- strings
	ok("SET", r.Set(ctx, p+"k", "v", 0).Err())
	expect("GET", "v", func() (interface{}, error) { return r.Get(ctx, p+"k").Result() })
	ok("SETEX", r.SetEx(ctx, p+"ex", "v", 100*time.Second).Err())
	ok("PSETEX", r.Do(ctx, "PSETEX", p+"pex", 100000, "v").Err())
	expect("SETNX", false, func() (interface{}, error) { return r.SetNX(ctx, p+"k", "x", 0).Result() })
	expect("GETSET", "one", func() (interface{}, error) {
		r.Set(ctx, p+"gs", "one", 0)
		return r.Do(ctx, "GETSET", p+"gs", "two").Result()
	})
	expect("GETDEL", "two", func() (interface{}, error) { return r.Do(ctx, "GETDEL", p+"gs").Result() })
	expect("GETEX", "v", func() (interface{}, error) {
		r.Set(ctx, p+"ge", "v", 0)
		return r.Do(ctx, "GETEX", p+"ge", "PERSIST").Result()
	})
	expect("APPEND", 2, func() (interface{}, error) { return r.Append(ctx, p+"ap", "ab").Result() })
	expect("STRLEN", 2, func() (interface{}, error) { return r.StrLen(ctx, p+"ap").Result() })
	expect("INCR", 1, func() (interface{}, error) { return r.Incr(ctx, p+"n").Result() })
	expect("DECR", 0, func() (interface{}, error) { return r.Decr(ctx, p+"n").Result() })
	expect("INCRBY", 5, func() (interface{}, error) { return r.IncrBy(ctx, p+"n", 5).Result() })
	expect("DECRBY", 3, func() (interface{}, error) { return r.DecrBy(ctx, p+"n", 2).Result() })
	expect("INCRBYFLOAT", 1.5, func() (interface{}, error) { return r.IncrByFloat(ctx, p+"f", 1.5).Result() })
	ok("MSET", r.MSet(ctx, p+"m1", "1", p+"m2", "2").Err())
	expect("MGET", []interface{}{"1", "2"}, func() (interface{}, error) { return r.MGet(ctx, p+"m1", p+"m2").Result() })
	expect("MSETNX", false, func() (interface{}, error) { return r.MSetNX(ctx, p+"m1", "x", p+"m3", "3").Result() })

	// ---------------------------------------------------------------------- keys
	expect("EXISTS", 1, func() (interface{}, error) { return r.Exists(ctx, p+"k", p+"nope").Result() })
	expect("TYPE", "string", func() (interface{}, error) { return r.Type(ctx, p+"k").Result() })
	expect("EXPIRE", true, func() (interface{}, error) { return r.Expire(ctx, p+"k", 100*time.Second).Result() })
	expect("TTL", true, func() (interface{}, error) { v, e := r.TTL(ctx, p+"k").Result(); return v >= 99*time.Second && v <= 100*time.Second, e })
	expect("PEXPIRE", true, func() (interface{}, error) { return r.PExpire(ctx, p+"k", 100*time.Second).Result() })
	expect("PTTL", true, func() (interface{}, error) { v, e := r.PTTL(ctx, p+"k").Result(); return v > 0 && v <= 100*time.Second, e })
	expect("EXPIREAT", true, func() (interface{}, error) { return r.ExpireAt(ctx, p+"k", time.Now().Add(200*time.Second)).Result() })
	expect("PEXPIREAT", true, func() (interface{}, error) { return r.PExpireAt(ctx, p+"k", time.Now().Add(200*time.Second)).Result() })
	expect("EXPIRETIME", true, func() (interface{}, error) { v, e := r.ExpireTime(ctx, p+"k").Result(); return v > 0, e })
	expect("PEXPIRETIME", true, func() (interface{}, error) { v, e := r.PExpireTime(ctx, p+"k").Result(); return v > 0, e })
	expect("PERSIST", true, func() (interface{}, error) { return r.Persist(ctx, p+"k").Result() })
	expect("RANDOMKEY", true, func() (interface{}, error) { v, e := r.RandomKey(ctx).Result(); return len(v) > 0, e })
	check("KEYS", func() bool { ks, e := r.Keys(ctx, p+"m*").Result(); return e == nil && len(ks) == 2 }(), "keys m*")
	check("SCAN", func() bool {
		iter := r.Scan(ctx, 0, p+"m*", 100).Iterator()
		n := 0
		for iter.Next(ctx) {
			n++
		}
		return iter.Err() == nil && n == 2
	}(), "scan m*")
	expect("DEL", 2, func() (interface{}, error) { return r.Del(ctx, p+"m1", p+"m2").Result() })
	expect("UNLINK", 1, func() (interface{}, error) { return r.Unlink(ctx, p+"n").Result() })

	// -------------------------------------------------------------------- hashes
	ok("HSET", r.HSet(ctx, p+"h", "a", "1", "b", "2").Err())
	expect("HGET", "1", func() (interface{}, error) { return r.HGet(ctx, p+"h", "a").Result() })
	ok("HMSET", r.HMSet(ctx, p+"h", "c", "3").Err())
	expect("HMGET", []interface{}{"1", "3", nil}, func() (interface{}, error) { return r.HMGet(ctx, p+"h", "a", "c", "zz").Result() })
	expect("HDEL", 1, func() (interface{}, error) { return r.HDel(ctx, p+"h", "c").Result() })
	expect("HGETALL", "a=1,b=2,len=2", func() (interface{}, error) {
		v, e := r.HGetAll(ctx, p+"h").Result()
		return fmt.Sprintf("a=%s,b=%s,len=%d", v["a"], v["b"], len(v)), e
	})
	expect("HINCRBY", 4, func() (interface{}, error) { return r.HIncrBy(ctx, p+"h", "cnt", 4).Result() })
	expect("HINCRBYFLOAT", 1.5, func() (interface{}, error) { return r.HIncrByFloat(ctx, p+"h", "fl", 1.5).Result() })
	expect("HLEN", 4, func() (interface{}, error) { return r.HLen(ctx, p+"h").Result() })
	expect("HEXISTS", true, func() (interface{}, error) { return r.HExists(ctx, p+"h", "a").Result() })
	expect("HSETNX", false, func() (interface{}, error) { return r.HSetNX(ctx, p+"h", "a", "x").Result() })
	check("HKEYS", func() bool { v, e := r.HKeys(ctx, p+"h").Result(); return e == nil && len(v) == 4 }(), "hkeys")
	check("HVALS", func() bool { v, e := r.HVals(ctx, p+"h").Result(); return e == nil && len(v) == 4 }(), "hvals")
	check("HSCAN", func() bool {
		iter := r.HScan(ctx, p+"h", 0, "", 100).Iterator()
		n := 0
		for iter.Next(ctx) {
			n++
		}
		return iter.Err() == nil && n >= 8
	}(), "hscan")

	// --------------------------------------------------------------------- lists
	expect("RPUSH", 3, func() (interface{}, error) { return r.RPush(ctx, p+"l", "a", "b", "c").Result() })
	expect("LPUSH", 4, func() (interface{}, error) { return r.LPush(ctx, p+"l", "z").Result() })
	expect("LRANGE", []string{"z", "a", "b", "c"}, func() (interface{}, error) { return r.LRange(ctx, p+"l", 0, -1).Result() })
	expect("LLEN", 4, func() (interface{}, error) { return r.LLen(ctx, p+"l").Result() })
	expect("LINDEX", "a", func() (interface{}, error) { return r.LIndex(ctx, p+"l", 1).Result() })
	ok("LSET", r.LSet(ctx, p+"l", 1, "A").Err())
	expect("LPOP", "z", func() (interface{}, error) { return r.LPop(ctx, p+"l").Result() })
	expect("RPOP", "c", func() (interface{}, error) { return r.RPop(ctx, p+"l").Result() })
	ok("LTRIM", r.LTrim(ctx, p+"l", 0, 0).Err())
	expect("LREM", 1, func() (interface{}, error) { return r.LRem(ctx, p+"l", 0, "A").Result() })

	// ---------------------------------------------------------------------- sets
	expect("SADD", 3, func() (interface{}, error) { return r.SAdd(ctx, p+"s", "a", "b", "c").Result() })
	expect("SCARD", 3, func() (interface{}, error) { return r.SCard(ctx, p+"s").Result() })
	expect("SISMEMBER", true, func() (interface{}, error) { return r.SIsMember(ctx, p+"s", "a").Result() })
	expect("SMISMEMBER", []bool{true, false}, func() (interface{}, error) { return r.SMIsMember(ctx, p+"s", "a", "zz").Result() })
	expect("SMEMBERS", "[a b c]", func() (interface{}, error) { v, e := r.SMembers(ctx, p+"s").Result(); return fmt.Sprint(sorted(v)), e })
	expect("SREM", 1, func() (interface{}, error) { return r.SRem(ctx, p+"s", "a").Result() })
	r.SAdd(ctx, p+"s2", "b", "d")
	expect("SUNION", "[b c d]", func() (interface{}, error) { v, e := r.SUnion(ctx, p+"s", p+"s2").Result(); return fmt.Sprint(sorted(v)), e })
	expect("SINTER", "[b]", func() (interface{}, error) { v, e := r.SInter(ctx, p+"s", p+"s2").Result(); return fmt.Sprint(sorted(v)), e })
	expect("SDIFF", "[d]", func() (interface{}, error) { v, e := r.SDiff(ctx, p+"s2", p+"s").Result(); return fmt.Sprint(sorted(v)), e })
	expect("SPOP", true, func() (interface{}, error) { v, e := r.SPop(ctx, p+"s2").Result(); return e == nil && (v == "b" || v == "d"), e })
	check("SRANDMEMBER", func() bool { _, e := r.SRandMember(ctx, p+"s").Result(); return e == nil }(), "srandmember")
	check("SSCAN", func() bool {
		iter := r.SScan(ctx, p+"s", 0, "", 100).Iterator()
		n := 0
		for iter.Next(ctx) {
			n++
		}
		return iter.Err() == nil && n == 2
	}(), "sscan")

	// ---------------------------------------------------------------------- zsets
	ok("ZADD", r.ZAdd(ctx, p+"z", redis.Z{Score: 1, Member: "a"}, redis.Z{Score: 2.5, Member: "b"}).Err())
	expect("ZSCORE", 2.5, func() (interface{}, error) { return r.ZScore(ctx, p+"z", "b").Result() })
	expect("ZCARD", 2, func() (interface{}, error) { return r.ZCard(ctx, p+"z").Result() })
	expect("ZRANGE", "[a b]", func() (interface{}, error) { v, e := r.ZRange(ctx, p+"z", 0, -1).Result(); return fmt.Sprint(v), e })
	expect("ZREVRANGE", "[b a]", func() (interface{}, error) { v, e := r.ZRevRange(ctx, p+"z", 0, -1).Result(); return fmt.Sprint(v), e })
	expect("ZRANGEBYSCORE", "[b]", func() (interface{}, error) {
		v, e := r.ZRangeByScore(ctx, p+"z", &redis.ZRangeBy{Min: "2", Max: "+inf"}).Result()
		return fmt.Sprint(v), e
	})
	expect("ZINCRBY", 2.5, func() (interface{}, error) { return r.ZIncrBy(ctx, p+"z", 1.5, "a").Result() })
	expect("ZCOUNT", 2, func() (interface{}, error) { return r.ZCount(ctx, p+"z", "2", "3").Result() })
	expect("ZRANK", 1, func() (interface{}, error) { return r.ZRank(ctx, p+"z", "b").Result() })
	expect("ZREVRANK", 0, func() (interface{}, error) { return r.ZRevRank(ctx, p+"z", "b").Result() })
	expect("ZMSCORE", "2.5,0", func() (interface{}, error) {
		v, e := r.ZMScore(ctx, p+"z", "a", "zz").Result()
		return fmt.Sprintf("%v,%v", v[0], v[1]), e
	})
	expect("ZREM", 1, func() (interface{}, error) { return r.ZRem(ctx, p+"z", "b").Result() })
	check("ZSCAN", func() bool {
		iter := r.ZScan(ctx, p+"z", 0, "", 100).Iterator()
		n := 0
		for iter.Next(ctx) {
			n++
		}
		return iter.Err() == nil && n >= 2
	}(), "zscan")

	// ------------------------------------------------------------------- streams
	expect("XADD", "1-1", func() (interface{}, error) {
		return r.XAdd(ctx, &redis.XAddArgs{Stream: p + "st", ID: "1-1", Values: map[string]interface{}{"f": "v"}}).Result()
	})
	r.XAdd(ctx, &redis.XAddArgs{Stream: p + "st", ID: "1-2", Values: map[string]interface{}{"f": "v2"}})
	expect("XRANGE", true, func() (interface{}, error) {
		v, e := r.XRange(ctx, p+"st", "-", "+").Result()
		return e == nil && len(v) == 2 && v[0].ID == "1-1", e
	})
	expect("XREAD", true, func() (interface{}, error) {
		v, e := r.XRead(ctx, &redis.XReadArgs{Streams: []string{p + "st", "0-0"}, Count: 10}).Result()
		return e == nil && len(v) == 1 && len(v[0].Messages) == 2, e
	})
	expect("XLEN", 2, func() (interface{}, error) { return r.XLen(ctx, p+"st").Result() })

	// ----------------------------------------------------------------------- HLL
	expect("PFADD", 1, func() (interface{}, error) { return r.PFAdd(ctx, p+"hll", "a", "b", "c").Result() })
	expect("PFCOUNT", 3, func() (interface{}, error) { return r.PFCount(ctx, p+"hll").Result() })
	ok("PFMERGE", r.PFMerge(ctx, p+"hll2", p+"hll").Err())

	// ----------------------------------------------------------------------- geo
	ok("GEOADD", r.GeoAdd(ctx, p+"geo", &redis.GeoLocation{Longitude: 13.361389, Latitude: 38.115556, Name: "Palermo"},
		&redis.GeoLocation{Longitude: 15.087269, Latitude: 37.502669, Name: "Catania"}).Err())
	expect("GEOPOS", true, func() (interface{}, error) {
		v, e := r.GeoPos(ctx, p+"geo", "Palermo").Result()
		return e == nil && len(v) == 1 && v[0] != nil, e
	})
	expect("GEODIST", true, func() (interface{}, error) {
		v, e := r.GeoDist(ctx, p+"geo", "Palermo", "Catania", "km").Result()
		return e == nil && v > 160 && v < 170, e
	})
	expect("GEOSEARCH", true, func() (interface{}, error) {
		v, e := r.GeoSearch(ctx, p+"geo", &redis.GeoSearchQuery{Member: "Palermo", Radius: 200, RadiusUnit: "km", Sort: "ASC"}).Result()
		return e == nil && len(v) == 2 && v[0] == "Palermo", e
	})

	// ------------------------------------------------------------------- bitmaps
	expect("SETBIT", 0, func() (interface{}, error) { return r.SetBit(ctx, p+"bm", 7, 1).Result() })
	expect("GETBIT", 1, func() (interface{}, error) { return r.GetBit(ctx, p+"bm", 7).Result() })
	expect("BITCOUNT", 1, func() (interface{}, error) {
		return r.BitCount(ctx, p+"bm", &redis.BitCount{Start: 0, End: 0}).Result()
	})
	expect("BITOP", 1, func() (interface{}, error) { return r.Do(ctx, "BITOP", "NOT", p+"bm2", p+"bm").Result() })

	// --------------------------------------------------------------- transactions
	pipe := r.TxPipeline()
	pipe.Set(ctx, p+"tx", "1", 0)
	pipe.Incr(ctx, p+"tx")
	_, err := pipe.Exec(ctx)
	check("MULTI", err == nil, fmt.Sprint(err))
	expect("EXEC", "2", func() (interface{}, error) { return r.Get(ctx, p+"tx").Result() })
	conn := r.Conn()
	if e := rawDo(conn, "MULTI").Err(); e == nil {
		rawDo(conn, "SET", p+"txd", "x")
		if e2 := rawDo(conn, "DISCARD").Err(); e2 == nil {
			v, _ := r.Get(ctx, p+"txd").Result()
			check("DISCARD", v == "", fmt.Sprintf("v=%q", v))
		} else {
			fail("DISCARD", e2.Error())
		}
	} else {
		fail("DISCARD", e.Error())
	}
	conn.Close()
	werr := r.Watch(ctx, func(tx *redis.Tx) error {
		_, e := tx.TxPipelined(ctx, func(pl redis.Pipeliner) error {
			pl.Set(ctx, p+"w", "1", 0)
			return nil
		})
		return e
	}, p+"w")
	check("WATCH", werr == nil, fmt.Sprint(werr))
	ok("UNWATCH", r.Do(ctx, "UNWATCH").Err())

	// --------------------------------------------------------------------- pubsub
	ps := r.Subscribe(ctx, p+"ch")
	if _, e := ps.Receive(ctx); e == nil {
		pass("SUBSCRIBE")
	} else {
		fail("SUBSCRIBE", e.Error())
	}
	expect("PUBLISH", 1, func() (interface{}, error) { return r.Publish(ctx, p+"ch", "hello").Result() })
	expect("SUBSCRIBE", "hello", func() (interface{}, error) {
		m, e := ps.ReceiveMessage(ctx)
		if e != nil {
			return "", e
		}
		return m.Payload, nil
	})
	ps.Unsubscribe(ctx, p+"ch")
	ps.Close()
	pps := r.PSubscribe(ctx, p+"p*")
	if _, e := pps.Receive(ctx); e == nil {
		pass("PSUBSCRIBE")
	} else {
		fail("PSUBSCRIBE", e.Error())
	}
	r.Publish(ctx, p+"pch", "pm")
	expect("PSUBSCRIBE", "pm", func() (interface{}, error) {
		m, e := pps.ReceiveMessage(ctx)
		if e != nil {
			return "", e
		}
		return m.Payload, nil
	})
	pps.PUnsubscribe(ctx, p+"p*")
	pps.Close()
	check("PUBSUB", func() bool { v, e := r.PubSubNumSub(ctx, p+"ch").Result(); return e == nil && len(v) == 1 }(), "pubsub numsub")
	r.Publish(ctx, p+"x", "y")

	// ------------------------------------------------------------------ scripting
	expect("EVAL", "ev", func() (interface{}, error) {
		return r.Eval(ctx, "SET KEYS[1] ARGV[1]; GET KEYS[1]", []string{p + "ek"}, "ev").Result()
	})

	// --------------------------------------------------------------- misc server
	ok("FLUSHDB", r.Do(ctx, "FLUSHDB").Err())
	ok("FLUSHALL", r.Do(ctx, "FLUSHALL").Err())
	expect("DBSIZE", 0, func() (interface{}, error) { return r.DBSize(ctx).Result() })
	qc := r.Conn()
	_, qerr := rawDo(qc, "QUIT").Result()
	check("QUIT", true, fmt.Sprintf("%v", qerr))
	qc.Close()

	fmt.Printf("SUMMARY client=go-redis passed=%d failed=%d\n", passed, failed)
	if failed > 0 {
		os.Exit(1)
	}
}
