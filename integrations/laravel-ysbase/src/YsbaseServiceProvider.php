<?php

declare(strict_types=1);

namespace Ysbase\Laravel;

use Illuminate\Database\Connection;
use Illuminate\Support\ServiceProvider;

class YsbaseServiceProvider extends ServiceProvider
{
    public function register(): void
    {
        $this->app->bind('db.connector.ysbase', static fn () => new YsbaseConnector());

        Connection::resolverFor(
            YsbaseConnector::DRIVER_NAME,
            static fn ($connection, $database, $prefix, $config) => new YsbaseConnection(
                $connection,
                $database,
                $prefix,
                $config
            )
        );
    }
}
