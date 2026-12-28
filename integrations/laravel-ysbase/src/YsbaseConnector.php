<?php

declare(strict_types=1);

namespace Ysbase\Laravel;

use Illuminate\Database\Connectors\PostgresConnector;

class YsbaseConnector extends PostgresConnector
{
    public const DRIVER_NAME = 'ysbase';

    /**
     * Build the pgwire v3 DSN for YSBASE using pdo_pgsql.
     *
     * @param  array<string, mixed>  $config
     */
    public function getDsn(array $config): string
    {
        return parent::getDsn($config);
    }
}
