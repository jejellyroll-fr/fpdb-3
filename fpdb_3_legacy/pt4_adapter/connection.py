"""PT4 PostgreSQL connection utilities."""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    import psycopg


@dataclass
class Pt4Config:
    """Configuration for PT4 database connection."""

    host: str = "localhost"
    port: int = 5432
    user: str = "postgres"
    password: str = "dbpass"
    database: str = "PT4 DB"  # PT4 default name with space

    @classmethod
    def from_env(cls) -> Pt4Config:
        """Load configuration from environment variables."""
        return cls(
            host=os.environ.get("PT4_HOST", "localhost"),
            port=int(os.environ.get("PT4_PORT", "5432")),
            user=os.environ.get("PT4_USER", "postgres"),
            password=os.environ.get("PT4_PASSWORD", "dbpass"),
            database=os.environ.get("PT4_DATABASE", "PT4 DB"),
        )


def connect_pt4(
    config: Pt4Config,
    *,
    connect_timeout: int | None = None,
    statement_timeout: str | None = None,
) -> psycopg.Connection:
    """Connect to PT4 and verify both session and transaction read-only gates."""
    import psycopg  # deferred: only needed to actually connect, not to import the adapter

    options = ["-c default_transaction_read_only=on"]
    if statement_timeout is not None:
        options.append(f"-c statement_timeout={statement_timeout}")
    conn = psycopg.connect(
        host=config.host,
        port=config.port,
        user=config.user,
        password=config.password,
        dbname=config.database,
        autocommit=True,
        options=" ".join(options),
        **({"connect_timeout": connect_timeout} if connect_timeout is not None else {}),
    )
    try:
        with conn.cursor() as cur:
            cur.execute("SHOW transaction_read_only;")
            transaction_read_only = cur.fetchone()
            if not transaction_read_only or str(transaction_read_only[0]).lower() != "on":
                raise RuntimeError("PT4 connection rejected: transaction_read_only is not on")

            cur.execute("SHOW default_transaction_read_only;")
            default_transaction_read_only = cur.fetchone()
            if not default_transaction_read_only or str(default_transaction_read_only[0]).lower() != "on":
                raise RuntimeError("PT4 connection rejected: default_transaction_read_only is not on")
    except Exception:
        conn.close()
        raise
    return conn
