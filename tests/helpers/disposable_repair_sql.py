"""Open only explicitly named, empty disposable certification databases."""

import json
import os
import re
from pathlib import Path

import pytest

from fpdb_3_legacy.Database import Database
from tests.helpers.analytics_golden import build_config

SERVER_ENGINES = ("postgresql", "mysql84", "mariadb")


def validate_server(server):
    if not isinstance(server, dict):
        raise ValueError("invalid server entry")
    if server.get("host") != "127.0.0.1" or not re.fullmatch(r"fpdb_w2_repair_[a-z0-9_]+", str(server.get("database", ""))):
        raise ValueError("refusing a non-disposable repair database")
    port = server.get("port")
    if not isinstance(port, int) or isinstance(port, bool) or not 1 <= port <= 65535:
        raise ValueError("invalid disposable server port")
    if not all(isinstance(server.get(k), str) and server[k] for k in ("user", "password")):
        raise ValueError("missing disposable server credentials")


def validate_version(backend, version):
    text = str(version)
    if backend == "postgresql":
        valid = text.startswith("PostgreSQL ")
    elif backend == "mysql84":
        valid = bool(re.match(r"^8\.4\.\d+", text)) and "mariadb" not in text.lower()
    elif backend == "mariadb":
        valid = "mariadb" in text.lower()
    else:
        valid = False
    if not valid:
        raise ValueError(f"wrong server engine for {backend}")


def require_schema_select(grants, database):
    """Require a direct, unrestricted SELECT grant covering the whole schema."""
    grants = tuple(grants)
    if any(str(row[0]).lstrip().upper().startswith("REVOKE ") for row in grants):
        raise ValueError("partial revocations make schema visibility uncertain")
    for (grant,) in grants:
        match = re.match(r"^GRANT (.+?) ON (\*|`[^`]+`)\.(\*) TO ", str(grant), re.IGNORECASE)
        if not match:
            continue
        privileges = {part.strip().upper() for part in match[1].split(",")}
        scope = match[2]
        if scope != "*":
            scope = scope[1:-1].replace(r"\_", "_")
        if (scope == "*" or scope == database) and privileges & {"SELECT", "ALL PRIVILEGES"}:
            return
    raise ValueError("schema-wide SELECT privilege is required")



def enable_card_caches(config):
    options = config.get_import_parameters()
    options["cacheSessions"] = True
    config.get_import_parameters = lambda: options

def _server_entry(backend, purpose):
    strict = os.environ.get("FPDB_REQUIRE_REPAIR_SQL") == "1"
    filename = os.environ.get("FPDB_W2_SQL_CONFIG")
    if not filename:
        if strict:
            pytest.fail("required disposable SQL configuration not supplied")
        pytest.skip("dedicated disposable SQL configuration not supplied")
    try:
        servers = json.loads(Path(filename).read_text(encoding="utf-8"))
        if not isinstance(servers, dict):
            raise ValueError("invalid SQL configuration")
        if backend not in servers:
            if strict:
                pytest.fail(f"required disposable {backend} server not supplied")
            pytest.skip(f"dedicated disposable {backend} server not supplied")
        server = dict(servers[backend])
        if purpose in {"readonly", "reference"}:
            if server.get("readonly_database") == server.get("database"):
                raise ValueError("reference database must be separate from repair database")
            server["database"] = server.get("readonly_database")
        elif purpose != "repair":
            raise ValueError("unknown certification purpose")
        validate_server(server)
    except (OSError, ValueError, TypeError) as exc:
        pytest.fail(f"invalid disposable SQL configuration: {type(exc).__name__}")
    return server


def open_disposable_server(tmp_path, backend, root, purpose="repair"):
    server = _server_entry(backend, purpose)
    config = build_config(tmp_path, config_file=root / "HUD_config.xml.example")
    if purpose in {"repair", "reference"}:
        enable_card_caches(config)
    pg = backend == "postgresql"
    params = config.get_db_parameters()
    params.update({
        "db-server": "postgresql" if pg else "mysql",
        "db-backend": Database.PGSQL if pg else Database.MYSQL_INNODB,
        "db-host": server["host"], "db-port": server["port"], "db-user": server["user"],
        "db-password": server["password"], "db-databaseName": server["database"], "db-path": "",
    })
    db = Database(config, autoconnect=False)
    try:
        db.connect(backend=params["db-backend"], host=server["host"], port=server["port"],
                   database=server["database"], user=server["user"], password=server["password"], create=False)
        db.rollback()
        cursor = db.get_cursor()
        cursor.execute("SELECT version()")
        validate_version(backend, cursor.fetchone()[0])
        cursor.execute("SELECT current_database()" if pg else "SELECT DATABASE()")
        if cursor.fetchone()[0] != server["database"]:
            raise ValueError("unexpected database identity")
        if pg:
            cursor.execute("SELECT current_schema()")
            if cursor.fetchone()[0] != "public":
                raise ValueError("unexpected PostgreSQL cleanup schema")
        else:
            cursor.execute("SHOW GRANTS FOR CURRENT_USER()")
            require_schema_select(cursor.fetchall(), server["database"])
        # Inspect the catalog directly so objects hidden from information_schema
        # by role permissions cannot make a populated database appear empty.
        cursor.execute(
            "SELECT COUNT(*) FROM pg_catalog.pg_class c JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace "
            "WHERE n.nspname !~ '^pg_' AND n.nspname <> 'information_schema' "
            "AND c.relkind IN ('r', 'p', 'v', 'm', 'f', 'S')"
            if pg else "SELECT COUNT(*) FROM information_schema.tables WHERE table_schema = DATABASE()"
        )
        if cursor.fetchone()[0]:
            raise ValueError("refusing a nonempty repair database")
        db.rollback()
    except Exception as exc:
        db.disconnect()
        pytest.fail(f"disposable {backend} preflight failed: {type(exc).__name__}")
    db.disconnect()
    return config, Database(config)
