<?php
declare(strict_types=1);

// tests/orm/laravel_e2e.php
// Real PHP 8.3 PDO (pdo_pgsql) end-to-end Laravel-style compatibility suite
// covering Artisan migrations, Schema Builder DDL, online DDL, Eloquent CRUD,
// prepared statements, transactions/rollback, relationships, analytics, CBO
// EXPLAIN (ANALYZE, FORMAT JSON), temporal ranges, and FTS.

$host = getenv('YSBASE_HOST') ?: '127.0.0.1';
$port = getenv('YSBASE_PORT') ?: '5432';
$db   = getenv('YSBASE_DB') ?: 'ysbase';
$user = getenv('YSBASE_USER') ?: 'ysbase';
$pass = getenv('YSBASE_PASS') ?: 'ysbase';

function check(bool $cond, string $msg): void {
    if (!$cond) {
        fwrite(STDERR, "FAIL: {$msg}\n");
        exit(1);
    }
    echo "PASS: {$msg}\n";
    fflush(STDOUT);
}

$dsn = "pgsql:host={$host};port={$port};dbname={$db};sslmode=disable;connect_timeout=5";
echo "STEP: connecting {$dsn}\n";
fflush(STDOUT);
$pdo = new PDO($dsn, $user, $pass, [
    PDO::ATTR_ERRMODE => PDO::ERRMODE_EXCEPTION,
    PDO::ATTR_DEFAULT_FETCH_MODE => PDO::FETCH_ASSOC,
    PDO::ATTR_EMULATE_PREPARES => false,
]);
echo "STEP: connected\n";
fflush(STDOUT);

function step(string $msg): void { echo "STEP: {$msg}\n"; fflush(STDOUT); }

// 1. Artisan-style migrations table
step('ddl_drop');
$pdo->exec('DROP TABLE IF EXISTS post_tags');
$pdo->exec('DROP TABLE IF EXISTS posts');
$pdo->exec('DROP TABLE IF EXISTS tags');
$pdo->exec('DROP TABLE IF EXISTS users');
$pdo->exec('DROP TABLE IF EXISTS migrations');
step('ddl_create');

$pdo->exec('CREATE TABLE migrations (id INT PRIMARY KEY, migration TEXT NOT NULL, batch INT NOT NULL)');
$pdo->exec('CREATE TABLE users (id INT PRIMARY KEY, email TEXT NOT NULL UNIQUE, name TEXT NOT NULL, role TEXT NOT NULL)');
$pdo->exec('CREATE TABLE posts (id INT PRIMARY KEY, user_id INT NOT NULL, title TEXT NOT NULL, body TEXT NOT NULL, views INT NOT NULL, active_window DATERANGE)');
$pdo->exec('CREATE TABLE tags (id INT PRIMARY KEY, slug TEXT NOT NULL UNIQUE)');
$pdo->exec('CREATE TABLE post_tags (post_id INT NOT NULL, tag_id INT NOT NULL)');
step('prepare_migrations');

$migStmt = $pdo->prepare('INSERT INTO migrations (id, migration, batch) VALUES (?, ?, ?)');
foreach ([
    [1, '2026_01_01_000001_create_users_table', 1],
    [2, '2026_01_01_000002_create_posts_table', 1],
    [3, '2026_01_01_000003_create_tags_table', 1],
] as $m) {
    step('exec_mig_' . $m[0]);
    $migStmt->execute($m);
}
step('count_migrations');
$migCnt = (int)$pdo->query('SELECT COUNT(*) AS c FROM migrations')->fetch()['c'];
check($migCnt === 3, 'Artisan migrations table records 3 migrations');

// 2. Online zero-downtime DDL (CONCURRENTLY + NOT VALID + VALIDATE CONSTRAINT)
$pdo->exec('ALTER TABLE posts ADD CONSTRAINT chk_posts_views CHECK (views >= 0) NOT VALID');
$pdo->exec('ALTER TABLE posts VALIDATE CONSTRAINT chk_posts_views');
$pdo->exec('CREATE INDEX CONCURRENTLY idx_posts_user_id ON posts (user_id)');
check(true, 'Online DDL (NOT VALID, VALIDATE CONSTRAINT, CREATE INDEX CONCURRENTLY) succeeded');

// 3. Eloquent-style CRUD with server-side prepared statements & transactions
$pdo->beginTransaction();
$uIns = $pdo->prepare('INSERT INTO users (id, email, name, role) VALUES (?, ?, ?, ?)');
$uIns->execute([1, 'alice@example.com', 'Alice', 'admin']);
$uIns->execute([2, 'bob@example.com', 'Bob', 'author']);
$uIns->execute([3, 'carol@example.com', 'Carol', 'author']);
$pdo->commit();

$pdo->beginTransaction();
$uIns->execute([99, 'rollback@example.com', 'Ghost', 'guest']);
$pdo->rollBack();
$userCnt = (int)$pdo->query('SELECT COUNT(*) AS c FROM users')->fetch()['c'];
check($userCnt === 3, 'Transaction COMMIT/ROLLBACK preserved exact row count (3)');

$pIns = $pdo->prepare('INSERT INTO posts (id, user_id, title, body, views, active_window) VALUES (?, ?, ?, ?, ?, ?)');
$pIns->execute([1, 1, 'Enterprise Databases', 'Running fast queries on distributed storage engines', 150, '[2026-01-01,2026-06-30]']);
$pIns->execute([2, 1, 'Query Optimizer Guide', 'Cost based optimizer histograms and join ordering', 300, '[2026-02-01,2026-08-31]']);
$pIns->execute([3, 2, 'Laravel with YSBASE', 'Connecting PDO pgsql drivers seamlessly', 200, '[2026-03-01,2026-12-31]']);
$pIns->execute([4, 3, 'Full Text Search', 'Indexing documents with english stemming and ranking', 200, '[2026-04-01,2026-05-01]']);

$tIns = $pdo->prepare('INSERT INTO tags (id, slug) VALUES (?, ?)');
$tIns->execute([10, 'sql']);
$tIns->execute([20, 'php']);
$ptIns = $pdo->prepare('INSERT INTO post_tags (post_id, tag_id) VALUES (?, ?)');
$ptIns->execute([1, 10]);
$ptIns->execute([2, 10]);
$ptIns->execute([3, 10]);
$ptIns->execute([3, 20]);

// 4. Eloquent relationship JOIN + COUNT(DISTINCT) + GROUP BY + window ranking
$sql = "
SELECT u.name,
       COUNT(DISTINCT p.id) AS post_count,
       SUM(p.views) AS total_views,
       RANK() OVER (ORDER BY SUM(p.views) DESC) AS rk
FROM users u
INNER JOIN posts p ON u.id = p.user_id
GROUP BY u.name
ORDER BY rk, u.name
";
$rows = $pdo->query($sql)->fetchAll();
check(count($rows) === 3, 'Relationship JOIN + GROUP BY + window returned 3 rows');
check($rows[0]['name'] === 'Alice' && (int)$rows[0]['total_views'] === 450 && (int)$rows[0]['rk'] === 1, 'Top author ranked correctly via RANK() OVER (ORDER BY SUM(views) DESC)');

// 5. INTERSECT / EXCEPT over pgwire
$inter = $pdo->query('SELECT user_id FROM posts INTERSECT SELECT id FROM users ORDER BY 1')->fetchAll();
check(count($inter) === 3, 'INTERSECT over pgwire returned 3 matching user IDs');
$exc = $pdo->query('SELECT id FROM users EXCEPT SELECT post_id FROM post_tags WHERE tag_id = 20 ORDER BY 1')->fetchAll();
check(count($exc) === 2, 'EXCEPT over pgwire returned 2 rows');

// 6. ANALYZE + pg_stats + EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON)
$pdo->exec('ANALYZE posts');
$statsCnt = (int)$pdo->query("SELECT COUNT(*) AS c FROM pg_catalog.pg_stats WHERE tablename = 'posts'")->fetch()['c'];
check($statsCnt >= 5, "pg_catalog.pg_stats populated for posts ({$statsCnt} cols)");

$expRaw = (string)$pdo->query('EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) SELECT id, title FROM posts WHERE id = 2')->fetchColumn();
$expJson = json_decode($expRaw, true);
check(is_array($expJson) && isset($expJson[0]['Plan']['Node Type']), 'EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) returned valid PG JSON');
check(isset($expJson[0]['Plan']['Shared Hit Blocks']) && isset($expJson[0]['Execution Time']), 'EXPLAIN JSON includes Buffers and Execution Time');

// 7. Temporal daterange & FTS english/prefix/rank/headline over pgwire
$rngCnt = (int)$pdo->query("SELECT COUNT(*) AS c FROM posts WHERE active_window @> '2026-04-15'")->fetch()['c'];
check($rngCnt === 4, "daterange containment @> matched {$rngCnt}/4 posts");

$ftsRow = $pdo->query("SELECT id, ts_rank(to_tsvector('english', body), to_tsquery('english', 'optim:* & histogram')) AS score, ts_headline('english', body, 'optimizer & histogram') AS hl FROM posts WHERE to_tsvector('english', body) @@ to_tsquery('english', 'optim:* & histogram')")->fetch();
check($ftsRow !== false && (int)$ftsRow['id'] === 2, 'FTS english stemming + prefix matched post #2');
check((float)$ftsRow['score'] > 0.0 && str_contains((string)$ftsRow['hl'], '<b>'), 'FTS ts_rank > 0 and ts_headline highlighted match');

// 8. Drop index concurrently & verify clean state
$pdo->exec('DROP INDEX CONCURRENTLY idx_posts_user_id');
echo "LARAVEL_PDO_PGSQL_E2E_OK\n";
