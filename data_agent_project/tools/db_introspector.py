from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional
from urllib.parse import urlparse

from sqlalchemy import create_engine, text

from core.logger import get_logger
from models.db_context import DatabaseContext

logger = get_logger(__name__)


# ---------------- internal schema models (never sent to LLM) ----------------

@dataclass
class ColumnInfo:
    name: str
    dtype: str
    nullable: bool
    is_pk: bool = False
    fk_ref: Optional[str] = None   # "users.id"


@dataclass
class TableInfo:
    name: str
    kind: str                      # "TABLE" | "VIEW"
    row_count: Optional[int]
    columns: list[ColumnInfo] = field(default_factory=list)


@dataclass
class DatabaseSchema:
    dialect: str
    tables: list[TableInfo] = field(default_factory=list)


# ---------------- introspection ----------------

_COLUMNS_SQL = """
SELECT
    c.table_name,
    c.column_name,
    c.data_type,
    c.is_nullable,
    tc.constraint_type,
    ccu.table_name  AS ref_table,
    ccu.column_name AS ref_column
FROM information_schema.columns c
LEFT JOIN information_schema.key_column_usage kcu
    ON c.table_name = kcu.table_name
   AND c.column_name = kcu.column_name
   AND c.table_schema = kcu.table_schema
LEFT JOIN information_schema.table_constraints tc
    ON kcu.constraint_name = tc.constraint_name
   AND kcu.table_schema = tc.table_schema
   AND tc.constraint_type IN ('PRIMARY KEY', 'FOREIGN KEY')
LEFT JOIN information_schema.constraint_column_usage ccu
    ON kcu.constraint_name = ccu.constraint_name
   AND kcu.table_schema = ccu.table_schema
WHERE c.table_schema = :schema
ORDER BY c.table_name, c.ordinal_position;
"""

_VIEWS_SQL = """
SELECT table_name
FROM information_schema.views
WHERE table_schema = :schema;
"""


def introspect_schema(dsn: str, schema: str = "public", include_row_counts: bool = True) -> DatabaseSchema:
    engine = create_engine(dsn)
    tables: dict[str, TableInfo] = {}

    with engine.connect() as conn:
        rows = conn.execute(text(_COLUMNS_SQL), {"schema": schema}).fetchall()
        view_names = {r[0] for r in conn.execute(text(_VIEWS_SQL), {"schema": schema}).fetchall()}

        for table_name, col_name, data_type, is_nullable, constraint_type, ref_table, ref_column in rows:
            t = tables.get(table_name)
            if t is None:
                t = TableInfo(
                    name=table_name,
                    kind="VIEW" if table_name in view_names else "TABLE",
                    row_count=None,
                )
                tables[table_name] = t

            fk_ref = f"{ref_table}.{ref_column}" if constraint_type == "FOREIGN KEY" and ref_table else None
            t.columns.append(ColumnInfo(
                name=col_name,
                dtype=data_type,
                nullable=(is_nullable == "YES"),
                is_pk=(constraint_type == "PRIMARY KEY"),
                fk_ref=fk_ref,
            ))

        if include_row_counts:
            for name, t in tables.items():
                if t.kind != "TABLE":
                    continue
                try:
                    t.row_count = int(conn.execute(text(f'SELECT COUNT(*) FROM "{schema}"."{name}"')).scalar() or 0)
                except Exception as e:
                    logger.warning(f"Row count failed for {name}: {e}")
                    t.row_count = None

    return DatabaseSchema(dialect="PostgreSQL", tables=list(tables.values()))


# ---------------- formatting (this is what goes into the prompt) ----------------

def format_schema(schema: DatabaseSchema) -> str:
    if not schema.tables:
        return "No tables or views found."

    lines: list[str] = []
    for t in schema.tables:
        header = f"{t.kind} {t.name}"
        if t.row_count is not None:
            header += f" ({t.row_count:,} rows)"
        lines.append(header)

        for c in t.columns:
            flags = []
            if c.is_pk:
                flags.append("PK")
            if c.fk_ref:
                flags.append(f"FK -> {c.fk_ref}")
            flag_str = ("  " + "  ".join(flags)) if flags else ""
            null_str = "NULL" if c.nullable else "NOT NULL"
            lines.append(f"  {c.name:<20} {c.dtype:<15} {null_str}{flag_str}")
        lines.append("")

    return "\n".join(lines).rstrip()


# ---------------- DatabaseContext (unchanged contract) ----------------

def get_database_context(dsn: str, schema: str = "public", max_rows: int = 500) -> DatabaseContext:
    parsed = urlparse(dsn)
    db_name = parsed.path.lstrip("/") or "unknown"

    engine = create_engine(dsn)
    with engine.connect() as conn:
        views = [r[0] for r in conn.execute(text(_VIEWS_SQL), {"schema": schema}).fetchall()]

    return DatabaseContext(
        dialect="PostgreSQL",
        database_name=db_name,
        views=views,
        max_rows=max_rows,
    )