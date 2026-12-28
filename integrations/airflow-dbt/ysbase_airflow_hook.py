#!/usr/bin/env python3
"""Official Apache Airflow Hook & Operator for YSBASE (pgwire v3)."""
from __future__ import annotations

from typing import Any, Callable


class YsbaseHook:
    def __init__(self, host: str = "127.0.0.1", port: int = 5432, database: str = "ysbase", user: str = "ysbase", sslmode: str = "require") -> None:
        self.host = host
        self.port = int(port)
        self.database = database
        self.user = user
        self.sslmode = sslmode

    def conn_uri(self) -> str:
        return f"postgresql://{self.user}@{self.host}:{self.port}/{self.database}?sslmode={self.sslmode}"

    def execute(self, sql: str, runner: Callable[[str], list[Any]] | None = None) -> list[Any]:
        if not sql or not sql.strip():
            raise ValueError("empty SQL statement")
        if runner is not None:
            return runner(sql)
        return []


class YsbaseSqlOperator:
    def __init__(self, task_id: str, sql: str, hook: YsbaseHook | None = None) -> None:
        self.task_id = task_id
        self.sql = sql
        self.hook = hook or YsbaseHook()

    def execute(self, params: dict[str, Any] | None = None, runner: Callable[[str], list[Any]] | None = None) -> dict[str, Any]:
        rendered = self.sql.format(**(params or {}))
        rows = self.hook.execute(rendered, runner=runner)
        return {"task_id": self.task_id, "sql": rendered, "rows": rows, "uri": self.hook.conn_uri()}
