"""Read-only SQL (PostgreSQL / SQLite) and REST JSON connectors for enterprise integration."""

from __future__ import annotations

import ipaddress
import re
import sqlite3
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import httpx

from app.domain.errors import OptiForgeError, SchemaImportError
from app.domain.models import ObjectiveWeights, ProblemDataset
from app.io.spreadsheets import (
    _default_machines_for_jobs,
    _detect_anchor_datetime,
    _normalize_header,
    _parse_jobs,
)

_FORBIDDEN_SQL = re.compile(
    r"\b(INSERT|UPDATE|DELETE|DROP|ALTER|TRUNCATE|CREATE|REPLACE|ATTACH|PRAGMA|GRANT|REVOKE|EXEC)\b",
    re.IGNORECASE,
)


def validate_readonly_sql(query: str) -> str:
    """Ensure SQL query is strictly a single read-only SELECT/WITH statement."""
    cleaned = query.strip().rstrip(";").strip()
    if not cleaned:
        raise SchemaImportError("SQL-запрос не может быть пустым")
    if ";" in cleaned:
        raise SchemaImportError("Запрещены множественные SQL-инструкции (;) в одном запросе")
    upper = cleaned.upper()
    if not (upper.startswith("SELECT") or upper.startswith("WITH")):
        raise SchemaImportError("Разрешены только SELECT / WITH запросы на чтение")
    if _FORBIDDEN_SQL.search(cleaned):
        raise SchemaImportError("Обнаружена недопустимая модифицирующая SQL-команда")
    return cleaned


async def fetch_sql_table(
    *,
    engine: str,
    dsn: str,
    query: str,
    limit: int = 2000,
) -> dict[str, Any]:
    """Execute a read-only SQL query against PostgreSQL or SQLite and return tabular rows."""
    safe_sql = validate_readonly_sql(query)
    eng = engine.strip().lower()

    if eng == "sqlite":
        db_path = Path(dsn.strip())
        if not db_path.exists():
            raise OptiForgeError(f"Файл SQLite не найден: {db_path}")
        conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=10.0)
        try:
            cur = conn.execute(safe_sql)
            cols = [d[0] for d in (cur.description or [])]
            raw_rows = cur.fetchmany(limit)
            rows = [dict(zip(cols, r, strict=False)) for r in raw_rows]
            return {"columns": cols, "rows": rows, "row_count": len(rows)}
        except sqlite3.Error as exc:
            raise SchemaImportError(f"Ошибка SQLite-запроса: {exc}") from exc
        finally:
            conn.close()

    if eng in ("postgres", "postgresql"):
        try:
            import asyncpg
        except ImportError as exc:
            raise OptiForgeError("Драйвер asyncpg не установлен") from exc
        try:
            conn = await asyncpg.connect(dsn.strip(), timeout=8.0)
        except Exception as exc:
            raise OptiForgeError(f"Не удалось подключиться к PostgreSQL: {exc}") from exc
        try:
            records = await conn.fetch(safe_sql, timeout=15.0)
            sliced = records[:limit]
            cols = list(sliced[0].keys()) if sliced else []
            rows = [{k: v for k, v in rec.items()} for rec in sliced]
            return {"columns": cols, "rows": rows, "row_count": len(rows)}
        except Exception as exc:
            raise SchemaImportError(f"Ошибка PostgreSQL-запроса: {exc}") from exc
        finally:
            await conn.close()

    raise SchemaImportError(f"Неподдерживаемый SQL-движок '{engine}'. Доступны: sqlite, postgresql")


def _validate_http_url(url: str) -> str:
    parsed = urlparse(url.strip())
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise SchemaImportError("Укажите корректный HTTP/HTTPS URL источника данных")
    host = (parsed.hostname or "").lower()
    if host in ("localhost", "127.0.0.1", "::1", "169.254.169.254"):
        raise SchemaImportError(
            "Обращение к локальным/служебным адресам из веб-коннектора запрещено"
        )
    try:
        ip = ipaddress.ip_address(host)
        if ip.is_private or ip.is_loopback or ip.is_link_local:
            raise SchemaImportError("Обращение к приватным IP-подсетям запрещено")
    except ValueError:
        pass  # domain name
    return url.strip()


async def fetch_http_json_table(
    *,
    url: str,
    limit: int = 2000,
) -> dict[str, Any]:
    """Fetch a JSON array (or {data/items: [...]}) from an external REST endpoint."""
    safe_url = _validate_http_url(url)
    try:
        async with httpx.AsyncClient(timeout=12.0, follow_redirects=False) as client:
            resp = await client.get(safe_url)
            resp.raise_for_status()
            payload = resp.json()
    except Exception as exc:
        raise OptiForgeError(f"Ошибка запроса к REST-источнику: {exc}") from exc

    if isinstance(payload, dict):
        for key in ("data", "items", "rows", "orders", "jobs", "results"):
            if isinstance(payload.get(key), list):
                payload = payload[key]
                break

    if not isinstance(payload, list) or not all(isinstance(r, dict) for r in payload):
        raise SchemaImportError("REST API должен возвращать массив JSON-объектов")

    rows = payload[:limit]
    cols = list(rows[0].keys()) if rows else []
    return {"columns": cols, "rows": rows, "row_count": len(rows)}


def rows_dicts_to_problem_dataset(
    *,
    raw_rows: list[dict[str, Any]],
    dataset_name: str,
    source_label: str,
    mapping: dict[str, str] | None = None,
) -> tuple[ProblemDataset, list[dict[str, Any]]]:
    """Convert raw SQL/HTTP record dicts into ProblemDataset while capturing row-level errors."""
    if not raw_rows:
        raise SchemaImportError("Источник вернул 0 строк")

    normalized: list[dict[str, Any]] = []
    for rec in raw_rows:
        out_rec: dict[str, Any] = {}
        for k, v in rec.items():
            target = mapping[k] if (mapping and k in mapping) else _normalize_header(k)
            if target and target != "__ignore__":
                out_rec[target] = v
        normalized.append(out_rec)

    anchor = _detect_anchor_datetime([normalized])
    valid_recs: list[dict[str, Any]] = []
    row_errors: list[dict[str, Any]] = []

    for idx, rec in enumerate(normalized, start=1):
        try:
            _parse_jobs([rec], anchor)
            valid_recs.append(rec)
        except SchemaImportError as exc:
            row_errors.append(
                {
                    "source_name": source_label,
                    "row_num": idx,
                    "column_name": "",
                    "raw_value": str(rec)[:180],
                    "message": exc.message,
                }
            )

    if not valid_recs:
        raise SchemaImportError(
            "Ни одна строка не прошла проверку схемы",
            details={"errors": row_errors[:10]},
        )

    jobs = _parse_jobs(valid_recs, anchor)
    machines = _default_machines_for_jobs(jobs)
    ds = ProblemDataset(
        name=dataset_name.strip() or source_label,
        description=f"Интеграция: {source_label} ({len(jobs)} заказов, ошибок отброшено: {len(row_errors)})",
        schedule_start_iso=anchor.isoformat() if anchor else None,
        machines=machines,
        jobs=jobs,
        weights=ObjectiveWeights(makespan_per_hour=0.0),
    )
    return ds, row_errors
