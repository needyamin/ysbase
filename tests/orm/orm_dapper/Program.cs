// ORM matrix: Dapper 2.x + Npgsql against live YSBASE.
// Dapper is a micro-ORM: DDL is explicit SQL; parameterised INSERT, Query<T>
// mapping, ExecuteScalar aggregate, UPDATE, transaction rollback and DELETE.
using Dapper;
using Npgsql;

const string Table = "orm_items_dapper";
string connStr = args[0];

static void Check(bool cond, string msg)
{
    if (!cond)
    {
        Console.WriteLine("ORM_DAPPER_FAIL: " + msg);
        Environment.Exit(1);
    }
}

try
{
    await using var conn = new NpgsqlConnection(connStr);
    await conn.OpenAsync();
    await conn.ExecuteAsync($"DROP TABLE IF EXISTS {Table}");
    await conn.ExecuteAsync(
        $"CREATE TABLE {Table} (id BIGINT PRIMARY KEY, name TEXT NOT NULL, qty INTEGER NOT NULL, " +
        "price DOUBLE PRECISION NULL, active BOOLEAN NOT NULL)");

    var items = new[]
    {
        new Item { Id = 1, Name = "alpha", Qty = 5, Price = 9.5, Active = true },
        new Item { Id = 2, Name = "beta", Qty = 2, Price = 3.25, Active = false },
        new Item { Id = 3, Name = "gamma", Qty = 7, Price = 1.5, Active = true },
    };
    await conn.ExecuteAsync(
        $"INSERT INTO {Table} (id, name, qty, price, active) VALUES (@Id, @Name, @Qty, @Price, @Active)", items);

    var rows = (await conn.QueryAsync<Item>(
        $"SELECT id, name, qty, price, active FROM {Table} WHERE active = @active ORDER BY id",
        new { active = true })).ToList();
    Check(rows.Count == 2 && rows[0].Id == 1 && rows[1].Id == 3,
        $"filter/order mismatch: [{string.Join(",", rows.Select(r => r.Id))}]");

    long total = await conn.ExecuteScalarAsync<long>($"SELECT COALESCE(SUM(qty), 0) FROM {Table}");
    Check(total == 14, $"sum(qty)={total}");

    var one = await conn.QueryFirstAsync<Item>($"SELECT id, name, qty, price, active FROM {Table} WHERE id = @id", new { id = 1 });
    Check(one.Name == "alpha", $"query first got {one.Name}");

    await conn.ExecuteAsync($"UPDATE {Table} SET qty = @qty, price = @price WHERE id = @id",
        new { qty = 6, price = 10.0, id = 1 });
    var upd = await conn.QueryFirstAsync<Item>($"SELECT id, name, qty, price, active FROM {Table} WHERE id = @id", new { id = 1 });
    Check(upd.Qty == 6 && Math.Abs(upd.Price.Value - 10.0) < 1e-9, $"update got {upd.Qty}/{upd.Price}");

    await using (var tx = await conn.BeginTransactionAsync())
    {
        await conn.ExecuteAsync(
            $"INSERT INTO {Table} (id, name, qty, price, active) VALUES (@Id, @Name, @Qty, @Price, @Active)",
            new Item { Id = 99, Name = "temp", Qty = 1, Price = 0.0, Active = true }, tx);
        await tx.RollbackAsync();
    }
    long cnt = await conn.ExecuteScalarAsync<long>($"SELECT COUNT(*) FROM {Table}");
    Check(cnt == 3, $"rollback count={cnt}");

    await conn.ExecuteAsync($"DELETE FROM {Table} WHERE id = @id", new { id = 2 });
    var left = (await conn.QueryAsync<long>($"SELECT id FROM {Table} ORDER BY id")).ToList();
    Check(left.Count == 2 && left[0] == 1 && left[1] == 3, $"after delete ids=[{string.Join(",", left)}]");

    Console.WriteLine("ORM_DAPPER_OK steps=7 schema=explicit-ddl");
}
catch (Exception e)
{
    Console.WriteLine("ORM_DAPPER_FAIL: " + e.GetType().Name + ": " + e.Message);
    Environment.Exit(1);
}

class Item
{
    public long Id { get; set; }
    public string Name { get; set; }
    public int Qty { get; set; }
    public double? Price { get; set; }
    public bool Active { get; set; }
}
