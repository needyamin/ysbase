// ORM matrix: Prisma 6 Client against live YSBASE.
// Schema is pushed with `prisma db push` by the runner (Prisma schema engine
// DDL); this script exercises CRUD, filtered/ordered findMany, aggregate,
// update, interactive-transaction rollback and delete.
const path = require("path");
const { PrismaClient } = require(path.join(__dirname, "..", "..", "build", "orm_cache", "prisma_client"));

function assert(cond, msg) {
  if (!cond) throw new Error(msg);
}

(async () => {
  const url = process.argv[2];
  const prisma = new PrismaClient({ datasources: { db: { url } }, log: process.env.ORM_DEBUG === "1" ? ["query", "error", "warn"] : ["error"] });
  try {
    await prisma.item.deleteMany({});
    await prisma.item.createMany({
      data: [
        { id: 1, name: "alpha", qty: 5, price: 9.5, active: true },
        { id: 2, name: "beta", qty: 2, price: 3.25, active: false },
        { id: 3, name: "gamma", qty: 7, price: 1.5, active: true },
      ],
    });
    const rows = await prisma.item.findMany({ where: { active: true }, orderBy: { id: "asc" } });
    const ids = rows.map((r) => r.id);
    assert(JSON.stringify(ids) === "[1,3]", `filter/order got ${JSON.stringify(ids)}`);
    const agg = await prisma.item.aggregate({ _sum: { qty: true } });
    assert(agg._sum.qty === 14, `sum(qty)=${agg._sum.qty}`);
    const one = await prisma.item.findUnique({ where: { id: 1 } });
    assert(one && one.name === "alpha", `findUnique got ${one && one.name}`);
    await prisma.item.update({ where: { id: 1 }, data: { qty: 6, price: 10.0 } });
    const upd = await prisma.item.findUnique({ where: { id: 1 } });
    assert(upd.qty === 6 && Math.abs(upd.price - 10.0) < 1e-9, `update got ${upd.qty}/${upd.price}`);
    // interactive transaction rollback
    let rolled = false;
    try {
      await prisma.$transaction(async (tx) => {
        await tx.item.create({ data: { id: 99, name: "temp", qty: 1, price: 0.0, active: true } });
        throw new Error("rollback");
      });
    } catch (e) {
      rolled = true;
    }
    assert(rolled, "transaction did not throw");
    const cnt = await prisma.item.count();
    assert(cnt === 3, `rollback count=${cnt}`);
    await prisma.item.delete({ where: { id: 2 } });
    const left = (await prisma.item.findMany({ orderBy: { id: "asc" } })).map((r) => r.id);
    assert(JSON.stringify(left) === "[1,3]", `after delete ids=${JSON.stringify(left)}`);
    console.log("ORM_PRISMA_OK steps=7 schema=db-push");
    await prisma.$disconnect();
    process.exit(0);
  } catch (e) {
    console.log(`ORM_PRISMA_FAIL: ${e && e.message ? e.message.slice(0, 400) : e}`);
    try { await prisma.$disconnect(); } catch (_) {}
    process.exit(1);
  }
})();
