// tests/drivers/driver_pgx.go
// CI driver test for Go `pgx` against a running `ysbased serve`.
package main

import (
	"context"
	"fmt"
	"os"

	"github.com/jackc/pgx/v5"
)

func main() {
	addr := "127.0.0.1:5432"
	if len(os.Args) > 1 {
		addr = os.Args[1]
	}
	ctx := context.Background()
	sslmode := os.Getenv("YSBASE_SSLMODE")
	if sslmode == "" {
		sslmode = "disable"
	}
	conn, err := pgx.Connect(ctx, fmt.Sprintf("postgres://ysbase:dev@%s/ysbase?sslmode=%s", addr, sslmode))
	if err != nil {
		panic(err)
	}
	defer conn.Close(ctx)
	if _, err := conn.Exec(ctx, "CREATE TABLE drv_pgx (id INT8 PRIMARY KEY, name TEXT) MODE CACHE"); err != nil {
		panic(err)
	}
	if _, err := conn.Exec(ctx, "INSERT INTO drv_pgx (id, name) VALUES ($1, $2)", 1, "pgx-ok"); err != nil {
		panic(err)
	}
	var name string
	if err := conn.QueryRow(ctx, "SELECT name FROM drv_pgx WHERE id = $1", 1).Scan(&name); err != nil {
		panic(err)
	}
	if name != "pgx-ok" {
		panic("unexpected value: " + name)
	}
	_, _ = conn.Exec(ctx, "DROP TABLE drv_pgx")
	fmt.Println("DRIVER_PGX_OK")
}
