"""Configuracao de ambiente e conexao PostgreSQL via SQLAlchemy e python-dotenv."""

from __future__ import annotations

import os
import re
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from dotenv import load_dotenv
from sqlalchemy import create_engine
from sqlalchemy.engine import Engine, URL

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_ENV_PATH = PROJECT_ROOT / ".env"
_SCHEMA_NAME_RE = re.compile(r"^[a-zA-Z_][a-zA-Z0-9_]*$")


@dataclass(frozen=True)
class DatabaseConfig:
    """Parametros de conexao com o PostgreSQL 16."""

    host: str
    port: int
    database: str
    user: str
    password: str
    schema: str = "dw_star"
    database_url: str | None = None

    def to_sqlalchemy_url(self) -> str | URL:
        """Retorna a URL de conexao SQLAlchemy usando o driver psycopg2."""
        if self.database_url:
            return self.database_url
        return URL.create(
            drivername="postgresql+psycopg2",
            username=self.user,
            password=self.password,
            host=self.host,
            port=self.port,
            database=self.database,
        )


def validate_schema_name(schema: str) -> str:
    """Valida o nome do schema para evitar identificadores invalidos."""
    if not _SCHEMA_NAME_RE.match(schema):
        raise ValueError(f"Nome de schema invalido: {schema!r}")
    return schema


def load_database_config(env_path: Path | None = None) -> DatabaseConfig:
    """Carrega variaveis do arquivo .env sem sobrescrever variaveis ja definidas."""
    target_env = env_path or DEFAULT_ENV_PATH
    if target_env.exists():
        load_dotenv(dotenv_path=target_env, override=False)

    schema = validate_schema_name(os.getenv("DW_SCHEMA", "dw_star").strip() or "dw_star")
    database_url = os.getenv("DATABASE_URL", "").strip() or None

    return DatabaseConfig(
        host=os.getenv("POSTGRES_HOST", "localhost").strip(),
        port=int(os.getenv("POSTGRES_PORT", "5432").strip()),
        database=os.getenv("POSTGRES_DB", "postgres").strip(),
        user=os.getenv("POSTGRES_USER", "postgres").strip(),
        password=os.getenv("POSTGRES_PASSWORD", "").strip(),
        schema=schema,
        database_url=database_url,
    )


def get_engine(config: DatabaseConfig | None = None, env_path: Path | None = None) -> Engine:
    """Cria uma instancia SQLAlchemy Engine conectada ao PostgreSQL."""
    cfg = config or load_database_config(env_path=env_path)
    return create_engine(cfg.to_sqlalchemy_url(), future=True, pool_pre_ping=True)


@contextmanager
def db_transaction(engine: Engine) -> Iterator[Any]:
    """Gerencia transacao DBAPI com COMMIT explicito no sucesso e ROLLBACK em erro."""
    raw_conn = engine.raw_connection()
    try:
        yield raw_conn
        raw_conn.commit()
    except Exception:
        raw_conn.rollback()
        raise
    finally:
        raw_conn.close()
