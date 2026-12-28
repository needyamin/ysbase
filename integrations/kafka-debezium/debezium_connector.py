#!/usr/bin/env python3
"""Official YSBASE Debezium/Kafka CDC source envelope & idempotent sink applier."""
from __future__ import annotations

import json
import time
from typing import Any


def to_debezium_envelope(
    table: str,
    op: str,
    lsn: int,
    before: dict[str, Any] | None,
    after: dict[str, Any] | None,
    database: str = "ysbase",
    schema_name: str = "public",
    ts_ms: int | None = None,
) -> dict[str, Any]:
    op_map = {"I": "c", "U": "u", "D": "d", "c": "c", "u": "u", "d": "d", "r": "r"}
    if op not in op_map:
        raise ValueError(f"unsupported CDC op: {op!r}")
    return {
        "schema": {
            "type": "struct",
            "name": f"ysbase.{database}.{schema_name}.{table}.Envelope",
            "optional": False,
        },
        "payload": {
            "before": before,
            "after": after,
            "source": {
                "connector": "ysbase-debezium",
                "db": database,
                "schema": schema_name,
                "table": table,
                "lsn": int(lsn),
            },
            "op": op_map[op],
            "ts_ms": int(ts_ms if ts_ms is not None else time.time() * 1000),
        },
    }


class IdempotentKafkaSink:
    """Applies Debezium envelopes idempotently using monotonic offset_lsn checkpointing."""

    def __init__(self, last_lsn: int = 0) -> None:
        self.last_lsn = int(last_lsn)
        self.applied: list[dict[str, Any]] = []
        self.skipped_duplicates = 0

    def apply_envelope(self, raw: str | dict[str, Any]) -> bool:
        env = json.loads(raw) if isinstance(raw, str) else raw
        payload = env["payload"]
        lsn = int(payload["source"]["lsn"])
        if lsn <= self.last_lsn:
            self.skipped_duplicates += 1
            return False
        self.applied.append(
            {
                "lsn": lsn,
                "op": payload["op"],
                "table": payload["source"]["table"],
                "before": payload["before"],
                "after": payload["after"],
            }
        )
        self.last_lsn = lsn
        return True
