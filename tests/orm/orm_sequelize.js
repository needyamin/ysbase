// ORM matrix: Sequelize + pg against live YSBASE.
// Model.init + sync({force:true}) (Sequelize-generated DDL), model CRUD,
// aggregate, transaction rollback and destroy.
const { Sequelize, DataTypes, Model } = require("sequelize");

const TABLE = "orm_items_sequelize";

function assert(cond, msg) {
  if (!cond) throw new Error(msg);
}

(async () => {
  const url = process.argv[2];
  const sequelize = new Sequelize(url, { logging: process.env.ORM_DEBUG === "1" ? console.log : false });
  try {
    class Item extends Model {}
    Item.init(
      {
        id: { type: DataTypes.BIGINT, primaryKey: true, autoIncrement: false },
        name: { type: DataTypes.TEXT, allowNull: false },
        qty: { type: DataTypes.INTEGER, allowNull: false },
        price: { type: DataTypes.DOUBLE, allowNull: true },
        active: { type: DataTypes.BOOLEAN, allowNull: false },
      },
      { sequelize, tableName: TABLE, timestamps: false }
    );
    await sequelize.authenticate();
    await Item.sync({ force: true });
    await Item.bulkCreate([
      { id: 1, name: "alpha", qty: 5, price: 9.5, active: true },
      { id: 2, name: "beta", qty: 2, price: 3.25, active: false },
      { id: 3, name: "gamma", qty: 7, price: 1.5, active: true },
    ]);
    const rows = await Item.findAll({ where: { active: true }, order: [["id", "ASC"]] });
    const ids = rows.map((r) => Number(r.get("id")));
    assert(JSON.stringify(ids) === "[1,3]", `filter/order got ${JSON.stringify(ids)}`);
    const total = await Item.sum("qty");
    assert(Number(total) === 14, `sum(qty)=${total}`);
    const one = await Item.findByPk(1);
    assert(one && one.get("name") === "alpha", `findByPk got ${one && one.get("name")}`);
    await Item.update({ qty: 6, price: 10.0 }, { where: { id: 1 } });
    const upd = await Item.findByPk(1);
    assert(Number(upd.get("qty")) === 6 && Math.abs(Number(upd.get("price")) - 10.0) < 1e-9,
      `update got ${upd.get("qty")}/${upd.get("price")}`);
    // transaction rollback
    let rolled = false;
    try {
      await sequelize.transaction(async (t) => {
        await Item.create({ id: 99, name: "temp", qty: 1, price: 0.0, active: true }, { transaction: t });
        throw new Error("rollback");
      });
    } catch (e) {
      rolled = true;
    }
    assert(rolled, "transaction did not throw");
    const cnt = await Item.count();
    assert(cnt === 3, `rollback count=${cnt}`);
    await Item.destroy({ where: { id: 2 } });
    const left = (await Item.findAll({ order: [["id", "ASC"]] })).map((r) => Number(r.get("id")));
    assert(JSON.stringify(left) === "[1,3]", `after delete ids=${JSON.stringify(left)}`);
    await sequelize.close();
    console.log("ORM_SEQUELIZE_OK steps=7 schema=sync");
    process.exit(0);
  } catch (e) {
    console.log(`ORM_SEQUELIZE_FAIL: ${e && e.message ? e.message.slice(0, 400) : e}`);
    try { await sequelize.close(); } catch (_) {}
    process.exit(1);
  }
})();
