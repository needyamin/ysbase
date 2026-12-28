#!/usr/bin/env python3
"""Official dbt adapter helpers for YSBASE (pgwire v3 / incremental MERGE macro)."""
from __future__ import annotations


def render_incremental_merge(target: str, source: str, unique_key: str, columns: list[str]) -> str:
    if unique_key not in columns:
        raise ValueError(f"unique_key {unique_key!r} must appear in columns")
    updates = ", ".join(f"{c} = src.{c}" for c in columns if c != unique_key)
    cols = ", ".join(columns)
    vals = ", ".join(f"src.{c}" for c in columns)
    return (
        f"MERGE INTO {target} AS tgt "
        f"USING {source} AS src "
        f"ON tgt.{unique_key} = src.{unique_key} "
        f"WHEN MATCHED THEN UPDATE SET {updates} "
        f"WHEN NOT MATCHED THEN INSERT ({cols}) VALUES ({vals});"
    )


def validate_profile(profile_text: str) -> dict[str, bool]:
    required = ("type:", "host:", "port:", "user:", "dbname:", "schema:")
    return {k: (k in profile_text) for k in required}
