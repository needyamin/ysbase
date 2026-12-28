<?php

declare(strict_types=1);

namespace Ysbase\Laravel;

use Illuminate\Database\PostgresConnection;

class YsbaseConnection extends PostgresConnection
{
    public function getDriverName(): string
    {
        return YsbaseConnector::DRIVER_NAME;
    }

    public function getDriverTitle(): string
    {
        return 'YSBASE';
    }
}
