#!/usr/bin/env python3
"""Phase 9 (p9-t4): Automated verification suite for all 4 official integrations."""
from __future__ import annotations

import importlib.util
import json
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent


def load_mod(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, str(path))
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_kafka_debezium() -> None:
    mod = load_mod("debezium_connector", ROOT / "integrations/kafka-debezium/debezium_connector.py")
    cfg = json.loads((ROOT / "integrations/kafka-debezium/ysbase-connector-config.json").read_text(encoding="utf-8"))
    assert cfg["config"]["database.port"] == "5432"
    e1 = mod.to_debezium_envelope("citizens", "I", 10, None, {"id": 1, "name": "Amina"}, ts_ms=1700000000000)
    e2 = mod.to_debezium_envelope("citizens", "U", 11, {"id": 1, "name": "Amina"}, {"id": 1, "name": "Amina R."}, ts_ms=1700000001000)
    assert e1["payload"]["op"] == "c" and e2["payload"]["op"] == "u"
    sink = mod.IdempotentKafkaSink(last_lsn=0)
    assert sink.apply_envelope(json.dumps(e1)) is True
    assert sink.apply_envelope(e1) is False  # duplicate LSN skipped!
    assert sink.apply_envelope(e2) is True
    assert sink.last_lsn == 11 and sink.skipped_duplicates == 1 and len(sink.applied) == 2
    print("PASS: kafka-debezium CDC source & idempotent sink")


def test_bi_connectors() -> None:
    mod = load_mod("spark_trino_duckdb", ROOT / "integrations/bi-connectors/spark_trino_duckdb.py")
    opts = mod.spark_jdbc_options("ysbase-prod", 5432, "ysbase", "public.citizens", "ys_ro")
    assert opts["driver"] == "org.postgresql.Driver" and opts["pushDownPredicate"] == "true"
    props = mod.parse_properties((ROOT / "integrations/bi-connectors/trino_ysbase.properties").read_text(encoding="utf-8"))
    assert props["connector.name"] == "postgresql" and props["pushdown-enabled"] == "true"
    sql = mod.duckdb_attach_sql("ysbase", "ysbase-prod", 5432, "ysbase", "ys_ro")
    assert "TYPE POSTGRES" in sql and "READ_ONLY" in sql
    jl = mod.export_batch_jsonl(["id", "v"], [[1, "a"], [2, "b"]])
    assert len(jl.strip().splitlines()) == 2
    cv = mod.export_batch_csv(["id", "v"], [[1, "a"], [2, "b"]])
    assert cv.splitlines()[0] == "id,v" and len(cv.splitlines()) == 3
    print("PASS: bi-connectors (Spark JDBC, Trino, DuckDB, JSONL/CSV)")


def test_airflow_dbt() -> None:
    af = load_mod("ysbase_airflow_hook", ROOT / "integrations/airflow-dbt/ysbase_airflow_hook.py")
    hook = af.YsbaseHook(host="ysbase-prod", port=5432, database="ysbase", user="ys_etl")
    op = af.YsbaseSqlOperator(task_id="count_rows", sql="SELECT count(*) FROM {tbl}", hook=hook)
    res = op.execute(params={"tbl": "public.citizens"}, runner=lambda q: [(100,)])
    assert res["sql"] == "SELECT count(*) FROM public.citizens" and res["rows"] == [(100,)]
    assert res["uri"].startswith("postgresql://ys_etl@ysbase-prod:5432/ysbase")

    dbt = load_mod("dbt_ysbase_adapter", ROOT / "integrations/airflow-dbt/dbt_ysbase_adapter.py")
    prof_txt = (ROOT / "integrations/airflow-dbt/dbt_ysbase_profile.yml").read_text(encoding="utf-8")
    pv = dbt.validate_profile(prof_txt)
    assert all(pv.values()), f"missing dbt profile keys: {pv}"
    merge_sql = dbt.render_incremental_merge("tgt_tbl", "src_tbl", "id", ["id", "name", "updated_at"])
    assert "MERGE INTO tgt_tbl" in merge_sql and "WHEN NOT MATCHED THEN INSERT" in merge_sql
    print("PASS: airflow-dbt Hook, Operator, profile & MERGE macro")


def test_laravel_ysbase() -> None:
    pkg = ROOT / "integrations/laravel-ysbase"
    comp = json.loads((pkg / "composer.json").read_text(encoding="utf-8"))
    assert comp["name"] == "ysbase/laravel-ysbase"
    php_files = sorted((pkg / "src").glob("*.php"))
    assert len(php_files) == 3
    php = shutil.which("php")
    assert php is not None, "php not found on PATH"
    for pf in php_files:
        r = subprocess.run([php, "-l", str(pf)], capture_output=True, text=True, timeout=15)
        assert r.returncode == 0, f"php -l failed on {pf.name}: {r.stdout} {r.stderr}"
    # Smoke-test class loading with minimal Illuminate stubs
    stub = r"""
    namespace Illuminate\Database\Connectors {
        class PostgresConnector { public function getDsn(array $c): string { return "pgsql:host={$c['host']};port={$c['port']};dbname={$c['database']}"; } }
    }
    namespace Illuminate\Database {
        class PostgresConnection { public function __construct(public $pdo, public $db, public $prefix, public $cfg) {} }
        class Connection { public static array $resolvers = []; public static function resolverFor(string $d, callable $cb): void { self::$resolvers[$d] = $cb; } }
    }
    namespace Illuminate\Support {
        class ServiceProvider { public function __construct(public $app) {} }
    }
    namespace {
        require $argv[1];
        require $argv[2];
        require $argv[3];
        $app = new class { public array $b = []; public function bind($k, $fn) { $this->b[$k] = $fn; } };
        $sp = new \Ysbase\Laravel\YsbaseServiceProvider($app);
        $sp->register();
        $conn = ($app->b['db.connector.ysbase'])();
        $dsn = $conn->getDsn(['host' => '127.0.0.1', 'port' => 5432, 'database' => 'ysbase']);
        $c = (\Illuminate\Database\Connection::$resolvers['ysbase'])(null, 'ysbase', '', []);
        if ($dsn !== 'pgsql:host=127.0.0.1;port=5432;dbname=ysbase') { exit(2); }
        if ($c->getDriverName() !== 'ysbase' || $c->getDriverTitle() !== 'YSBASE') { exit(3); }
        echo "LARAVEL_YSBASE_DRIVER_OK\n";
    }
    """
    r2 = subprocess.run([php, "-r", stub, str(pkg / "src/YsbaseConnector.php"), str(pkg / "src/YsbaseConnection.php"), str(pkg / "src/YsbaseServiceProvider.php")], capture_output=True, text=True, timeout=15)
    assert r2.returncode == 0 and "LARAVEL_YSBASE_DRIVER_OK" in r2.stdout, f"php runtime check failed: {r2.stdout} {r2.stderr}"
    print("PASS: laravel-ysbase composer, php -l (3/3), and driver registration")


def main() -> int:
    test_kafka_debezium()
    test_bi_connectors()
    test_airflow_dbt()
    test_laravel_ysbase()
    print("INTEGRATIONS_TEST_OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
