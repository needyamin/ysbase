// ORM matrix: TypeORM + pg against live YSBASE.
// EntitySchema (no decorators) with synchronize:true (TypeORM-generated DDL),
// repository CRUD, QueryBuilder aggregate, transaction rollback and delete.
const { DataSource, EntitySchema } = require("typeorm");

const TABLE = "orm_items_typeorm";

const Item = new EntitySchema({
  name: "Item",
  tableName: TABLE,
  columns: {
    id: { primary: true, type: "bigint" },
    name: { type: "text", nullable: false },
    qty: { type: "integer", nullable: false },
    price: { type: "double precision", nullable: true },
    active: { type: "boolean", nullable: false },
  },
});

function assert(cond, msg) {
  if (!cond) throw new Error(msg);
}

(async () => {
  const url = process.argv[2];
  const ds = new DataSource({
    type: "postgres",
    url,
    entities: [Item],
    synchronize: true,
    logging: process.env.ORM_DEBUG === "1" ? ["query", "error"] : false,
  });
  try {
    await ds.initialize();
    const repo = ds.getRepository("Item");
    await repo.clear();
    await repo.save([
      { id: 1, name: "alpha", qty: 5, price: 9.5, active: true },
      { id: 2, name: "beta", qty: 2, price: 3.25, active: false },
      { id: 3, name: "gamma", qty: 7, price: 1.5, active: true },
    ]);
    const rows = await repo.find({ where: { active: true }, order: { id: "ASC" } });
    const ids = rows.map((r) => Number(r.id));
    assert(JSON.stringify(ids) === "[1,3]", `filter/order got ${JSON.stringify(ids)}`);
    const raw = await repo.createQueryBuilder("i").select("SUM(i.qty)", "total").getRawOne();
    assert(Number(raw.total) === 14, `sum(qty)=${raw.total}`);
    const one = await repo.findOneBy({ id: 1 });
    assert(one && one.name === "alpha", `findOne got ${one && one.name}`);
    await repo.update({ id: 1 }, { qty: 6, price: 10.0 });
    const upd = await repo.findOneBy({ id: 1 });
    assert(Number(upd.qty) === 6 && Math.abs(Number(upd.price) - 10.0) < 1e-9, `update got ${upd.qty}/${upd.price}`);
    // transaction rollback
    let rolled = false;
    try {
      await ds.transaction(async (m) => {
        await m.insert("Item", { id: 99, name: "temp", qty: 1, price: 0.0, active: true });
        throw new Error("rollback");
      });
    } catch (e) {
      rolled = true;
    }
    assert(rolled, "transaction did not throw");
    const cnt = await repo.count();
    assert(cnt === 3, `rollback count=${cnt}`);
    await repo.delete({ id: 2 });
    const left = (await repo.find({ order: { id: "ASC" } })).map((r) => Number(r.id));
    assert(JSON.stringify(left) === "[1,3]", `after delete ids=${JSON.stringify(left)}`);
    await ds.destroy();
    console.log("ORM_TYPEORM_OK steps=7 schema=synchronize");
    process.exit(0);
  } catch (e) {
    console.log(`ORM_TYPEORM_FAIL: ${e && e.message ? e.message.slice(0, 400) : e}`);
    try { if (ds.isInitialized) await ds.destroy(); } catch (_) {}
    process.exit(1);
  }
})();
