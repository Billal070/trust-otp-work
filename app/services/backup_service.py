"""Full-database .json.gz backup/restore (no external binaries)."""

from __future__ import annotations

import base64
import gzip
import hashlib
import json
import logging
import uuid
import zlib
from dataclasses import dataclass
from datetime import date, datetime, timezone
from decimal import Decimal
from enum import Enum

from sqlalchemy import DateTime, LargeBinary, Numeric, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Base
from app.db.transaction import atomic
from app.security.crypto import decrypt_secret

logger = logging.getLogger(__name__)

FORMAT_VERSION = 1
MAX_UNCOMPRESSED_BYTES = 50 * 1024 * 1024
INSERT_BATCH_SIZE = 500


@dataclass(frozen=True, slots=True)
class BackupPreview:
    exported_at: str
    row_counts: dict[str, int]
    total_rows: int
    encryption_key_warning: bool


def _serialize(value):
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, uuid.UUID):
        return str(value)
    if isinstance(value, bytes):
        return {"__bytes__": base64.b64encode(value).decode()}
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, (dict, list)):
        return value
    return str(value)


def _deserialize(value, column_type):
    if value is None:
        return None
    if isinstance(column_type, DateTime):
        return datetime.fromisoformat(value) if isinstance(value, str) else value
    if isinstance(column_type, Numeric):
        return Decimal(str(value))
    if isinstance(column_type, LargeBinary) and isinstance(value, dict):
        return base64.b64decode(value.get("__bytes__", ""))
    if isinstance(column_type, DateTime) and isinstance(value, str):
        return datetime.fromisoformat(value)
    return value


def _canonical_tables(tables: dict) -> str:
    return json.dumps(
        tables, sort_keys=True, separators=(",", ":"), ensure_ascii=False
    )


def _decompress_limited(gz_bytes: bytes) -> bytes:
    decompressor = zlib.decompressobj(16 + zlib.MAX_WBITS)
    raw = decompressor.decompress(gz_bytes, MAX_UNCOMPRESSED_BYTES + 1)
    if len(raw) > MAX_UNCOMPRESSED_BYTES or decompressor.unconsumed_tail:
        raise ValueError("Backup exceeds the safe uncompressed size limit")
    raw += decompressor.flush()
    if len(raw) > MAX_UNCOMPRESSED_BYTES:
        raise ValueError("Backup exceeds the safe uncompressed size limit")
    return raw


def _validate_payload(gz_bytes: bytes) -> dict:
    try:
        payload = json.loads(_decompress_limited(gz_bytes).decode("utf-8"))
    except (OSError, EOFError, zlib.error, json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise ValueError(f"Invalid backup file: {type(exc).__name__}") from exc
    if not isinstance(payload, dict) or payload.get("format_version") != FORMAT_VERSION:
        raise ValueError("Unsupported backup format version")
    tables = payload.get("tables")
    if not isinstance(tables, dict):
        raise ValueError("Backup is missing tables")
    known = {table.name for table in Base.metadata.sorted_tables}
    unknown = set(tables) - known
    if unknown:
        raise ValueError(f"Backup contains unknown tables: {sorted(unknown)}")
    expected = hashlib.sha256(
        _canonical_tables(tables).encode("utf-8")
    ).hexdigest()
    if payload.get("sha256") != expected:
        raise ValueError("Backup checksum mismatch (corrupted file)")
    return payload


async def create_backup_bytes(
    session: AsyncSession,
) -> tuple[bytes, dict]:
    tables: dict[str, list[dict]] = {}
    row_counts: dict[str, int] = {}
    for table in Base.metadata.sorted_tables:
        rows = (await session.execute(select(table))).mappings().all()
        serialized = [
            {key: _serialize(value) for key, value in row.items()}
            for row in rows
        ]
        tables[table.name] = serialized
        row_counts[table.name] = len(serialized)

    exported_at = datetime.now(timezone.utc).isoformat()
    payload = {
        "format_version": FORMAT_VERSION,
        "exported_at": exported_at,
        "tables": tables,
        "row_counts": row_counts,
        "sha256": hashlib.sha256(
            _canonical_tables(tables).encode("utf-8")
        ).hexdigest(),
    }
    data = json.dumps(
        payload, ensure_ascii=False, separators=(",", ":")
    ).encode("utf-8")
    gz_bytes = gzip.compress(data, compresslevel=6)
    filename = (
        "trust_otp_backup_"
        + datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
        + "_UTC.json.gz"
    )
    summary = {
        "exported_at": exported_at,
        "row_counts": row_counts,
        "total_rows": sum(row_counts.values()),
        "filename": filename,
        "compressed_bytes": len(gz_bytes),
    }
    return gz_bytes, summary


async def inspect_backup_bytes(gz_bytes: bytes) -> BackupPreview:
    payload = _validate_payload(gz_bytes)
    row_counts = {
        str(key): int(value)
        for key, value in (payload.get("row_counts") or {}).items()
    }
    encryption_warning = False
    for row in payload.get("tables", {}).get("panels", []):
        encrypted = (row.get("api_key_encrypted") or "").strip()
        if not encrypted:
            continue
        try:
            decrypt_secret(encrypted)
        except ValueError:
            encryption_warning = True
            break
    return BackupPreview(
        exported_at=str(payload.get("exported_at") or ""),
        row_counts=row_counts,
        total_rows=sum(row_counts.values()),
        encryption_key_warning=encryption_warning,
    )


async def _reset_postgres_sequences(session: AsyncSession) -> list[str]:
    reset: list[str] = []
    for table in Base.metadata.sorted_tables:
        for column in table.primary_key.columns:
            if not str(column.type).upper().startswith(("INTEGER", "BIGINT")):
                continue
            sequence = await session.scalar(
                text("SELECT pg_get_serial_sequence(:tbl, :col)"),
                {"tbl": table.name, "col": column.name},
            )
            if not sequence:
                continue
            await session.execute(
                text(
                    f'SELECT setval(:seq, '
                    f'COALESCE((SELECT MAX("{column.name}") FROM "{table.name}"), 1), '
                    f'(SELECT MAX("{column.name}") IS NOT NULL FROM "{table.name}"))'
                ),
                {"seq": sequence},
            )
            reset.append(f"{table.name}.{column.name}")
    return reset


async def restore_backup_bytes(
    gz_bytes: bytes, session: AsyncSession
) -> dict:
    payload = _validate_payload(gz_bytes)
    tables = payload["tables"]
    inserted: dict[str, int] = {}
    async with atomic(session):
        for table in reversed(Base.metadata.sorted_tables):
            await session.execute(table.delete())
        for table in Base.metadata.sorted_tables:
            rows = tables.get(table.name, [])
            inserted[table.name] = len(rows)
            batch: list[dict] = []
            for row in rows:
                deserialized = {}
                for key, value in row.items():
                    if key in table.c:
                        deserialized[key] = _deserialize(
                            value, table.c[key].type
                        )
                batch.append(deserialized)
                if len(batch) >= INSERT_BATCH_SIZE:
                    await session.execute(table.insert(), batch)
                    batch = []
            if batch:
                await session.execute(table.insert(), batch)
        sequences: list[str] = []
        if session.get_bind().dialect.name == "postgresql":
            sequences = await _reset_postgres_sequences(session)
    logger.info(
        "Restore complete tables=%s rows=%s sequences=%s",
        len(inserted),
        sum(inserted.values()),
        sequences,
    )
    return {
        "tables": inserted,
        "total_rows": sum(inserted.values()),
        "sequences": sequences,
    }
