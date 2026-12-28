# ysbase/laravel-ysbase

Official Laravel database driver registering `DB_CONNECTION=ysbase` over
YSBASE's `pgwire v3` (`pdo_pgsql`) protocol.

## Configuration (`config/database.php`)

```php
'ysbase' => [
    'driver' => 'ysbase',
    'host' => env('DB_HOST', '127.0.0.1'),
    'port' => env('DB_PORT', '5432'),
    'database' => env('DB_DATABASE', 'ysbase'),
    'username' => env('DB_USERNAME', 'ysbase'),
    'password' => env('DB_PASSWORD', ''),
    'charset' => 'utf8',
    'prefix' => '',
    'search_path' => 'public',
    'sslmode' => env('DB_SSLMODE', 'prefer'),
],
```
