"""Testes unitarios de determinismo e idempotencia sem dependencia de banco ao vivo."""

from __future__ import annotations

import re
import sys
from pathlib import Path
from typing import Any

import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src import seed as seed_mod
from src.db import load_database_config, validate_schema_name
from src.run_analytics import (
    QUERIES_SQL_PATH,
    SCHEMA_SQL_PATH,
    apply_schema,
    parse_analytical_queries,
)


class _FakeCursor:
    """Cursor em memoria ligado ao snapshot transacional da conexao fake."""

    def __init__(self, conn: "_FakeRawConnection") -> None:
        self._conn = conn
        self._last_result: tuple[Any, ...] | None = None

    def __enter__(self) -> "_FakeCursor":
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        return None

    def execute(self, sql: str) -> None:
        if self._conn.engine.ddl_error and "CREATE SCHEMA" in sql:
            raise RuntimeError(self._conn.engine.ddl_error)

        match = re.match(r"^\s*SELECT\s+COUNT\(\*\)\s+FROM\s+([a-zA-Z0-9_.]+)\s*;\s*$", sql)
        if match:
            table_name = match.group(1)
            self._last_result = (len(self._conn.working_tables.setdefault(table_name, set())),)
            return

        if "CREATE SCHEMA" in sql or "CREATE TABLE" in sql:
            self._conn.pending_ddl.append(sql)
            return

        raise AssertionError(f"Query inesperada no fake cursor: {sql}")

    def fetchone(self) -> tuple[Any, ...] | None:
        return self._last_result


class _FakeRawConnection:
    """Simula semantica real de _ConnectionFairy do SQLAlchemy: fecha sem commit => rollback."""

    def __init__(self, engine: "_FakeEngine") -> None:
        self.engine = engine
        self.working_tables: dict[str, set[tuple[Any, ...]]] = {
            k: set(v) for k, v in engine.committed_tables.items()
        }
        self.pending_ddl: list[str] = []
        self.dirty = False
        self.closed = False

    def __enter__(self) -> "_FakeRawConnection":
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        # Replica SQLAlchemy _ConnectionFairy.__exit__: apenas fecha, sem comitar!
        self.close()
        return None

    def cursor(self) -> _FakeCursor:
        return _FakeCursor(self)

    def commit(self) -> None:
        self.engine.commit_calls += 1
        self.engine.committed_tables = {
            k: set(v) for k, v in self.working_tables.items()
        }
        self.engine.committed_ddl.extend(self.pending_ddl)
        self.pending_ddl.clear()
        self.dirty = False

    def rollback(self) -> None:
        self.engine.rollback_calls += 1
        self.working_tables = {
            k: set(v) for k, v in self.engine.committed_tables.items()
        }
        self.pending_ddl.clear()
        self.dirty = False

    def close(self) -> None:
        if self.dirty or self.pending_ddl:
            # Replica pool reset_on_return='rollback' caso feche sem commit
            self.rollback()
        self.closed = True


class _FakeEngine:
    """Engine em memoria que separa estado comitado (visivel ao psql) de transacoes pendentes."""

    def __init__(self) -> None:
        self.committed_tables: dict[str, set[tuple[Any, ...]]] = {}
        self.committed_ddl: list[str] = []
        self.commit_calls = 0
        self.rollback_calls = 0
        self.ddl_error: str | None = None

    def raw_connection(self) -> _FakeRawConnection:
        return _FakeRawConnection(self)


def test_seed_is_deterministic() -> None:
    ds1 = seed_mod.build_seed_dataset(seed=42, num_vendas=10_500)
    ds2 = seed_mod.build_seed_dataset(seed=42, num_vendas=10_500)

    assert ds1.dim_tempo == ds2.dim_tempo
    assert ds1.dim_cliente == ds2.dim_cliente
    assert ds1.dim_produto == ds2.dim_produto
    assert ds1.fato_vendas == ds2.fato_vendas


def test_different_seeds_change_generated_facts() -> None:
    ds_a = seed_mod.build_seed_dataset(seed=42, num_vendas=10_000)
    ds_b = seed_mod.build_seed_dataset(seed=99, num_vendas=10_000)

    assert ds_a.dim_tempo == ds_b.dim_tempo
    assert ds_a.fato_vendas != ds_b.fato_vendas


def test_dataset_meets_minimum_volume_and_referential_integrity() -> None:
    ds = seed_mod.build_seed_dataset()
    assert len(ds.fato_vendas) >= 10_000

    with pytest.raises(ValueError):
        seed_mod.build_seed_dataset(num_vendas=9_999)

    tempo_sks = {r["tempo_sk"] for r in ds.dim_tempo}
    cliente_sks = {r["cliente_sk"] for r in ds.dim_cliente}
    produto_sks = {r["produto_sk"] for r in ds.dim_produto}

    seen_grain: set[tuple[str, int]] = set()
    for row in ds.fato_vendas:
        assert row["tempo_sk"] in tempo_sks
        assert row["cliente_sk"] in cliente_sks
        assert row["produto_sk"] in produto_sks

        grain = (row["pedido_id"], row["item_sequencia"])
        assert grain not in seen_grain
        seen_grain.add(grain)

        assert row["quantidade"] > 0
        assert row["desconto_valor"] <= row["receita_bruta"]
        assert row["receita_liquida"] == row["receita_bruta"] - row["desconto_valor"]
        assert row["margem_bruta"] == row["receita_liquida"] - row["custo_total"]


def test_deduplicate_and_merge_idempotent_logic() -> None:
    rows = [
        {"pedido_id": "PED-1", "item_sequencia": 1, "valor": 10},
        {"pedido_id": "PED-1", "item_sequencia": 1, "valor": 99},
        {"pedido_id": "PED-1", "item_sequencia": 2, "valor": 20},
    ]

    unique, duplicates = seed_mod.deduplicate_by_key(
        rows, key_fn=lambda r: (r["pedido_id"], r["item_sequencia"])
    )
    assert duplicates == 1
    assert [r["valor"] for r in unique] == [10, 20]

    merged_1, ins_1, skip_1 = seed_mod.merge_idempotent(
        [], unique, key_fn=lambda r: (r["pedido_id"], r["item_sequencia"])
    )
    assert (ins_1, skip_1, len(merged_1)) == (2, 0, 2)

    merged_2, ins_2, skip_2 = seed_mod.merge_idempotent(
        merged_1, unique, key_fn=lambda r: (r["pedido_id"], r["item_sequencia"])
    )
    assert (ins_2, skip_2, len(merged_2)) == (0, 2, 2)


_INSERT_RE = re.compile(
    r"INSERT INTO\s+([a-zA-Z0-9_.]+)\s+\(([^)]+)\)\s+VALUES\s+%s\s+ON CONFLICT\s+\(([^)]+)\)\s+DO NOTHING;",
    re.IGNORECASE,
)


def _make_fake_execute_values(fail_on_table: str | None = None):
    def fake_execute_values(
        cursor: _FakeCursor,
        sql: str,
        argslist: list[tuple[Any, ...]],
        page_size: int = 1000,
    ) -> None:
        match = _INSERT_RE.match(sql.strip())
        assert match is not None, f"SQL invalido para idempotencia: {sql}"
        assert page_size > 0

        table_name = match.group(1)
        if fail_on_table and table_name.endswith(f".{fail_on_table}"):
            raise RuntimeError(f"Erro simulado ao inserir em {table_name}")

        columns = [c.strip() for c in match.group(2).split(",")]
        conflict_cols = [c.strip() for c in match.group(3).split(",")]
        conflict_indices = [columns.index(c) for c in conflict_cols]

        store = cursor._conn.working_tables.setdefault(table_name, set())
        for row_tuple in argslist:
            conflict_key = tuple(row_tuple[idx] for idx in conflict_indices)
            store.add(conflict_key)
        cursor._conn.dirty = True

    return fake_execute_values


def test_seed_database_commits_and_is_idempotent_across_reruns(monkeypatch: pytest.MonkeyPatch) -> None:
    fake_engine = _FakeEngine()
    dataset = seed_mod.build_seed_dataset(seed=7, num_vendas=10_000)

    monkeypatch.setattr(seed_mod, "execute_values", _make_fake_execute_values())

    first_run = seed_mod.seed_database(engine=fake_engine, dataset=dataset, schema="dw_star")
    assert fake_engine.commit_calls == 1
    assert fake_engine.rollback_calls == 0

    assert first_run["dim_tempo"]["inserted"] == len(dataset.dim_tempo)
    assert first_run["dim_cliente"]["inserted"] == len(dataset.dim_cliente)
    assert first_run["dim_produto"]["inserted"] == len(dataset.dim_produto)
    assert first_run["fato_vendas"]["inserted"] == len(dataset.fato_vendas)

    # Verifica que o estado comitado (visivel externamente via psql) contem todas as linhas
    assert len(fake_engine.committed_tables["dw_star.dim_tempo"]) == len(dataset.dim_tempo)
    assert len(fake_engine.committed_tables["dw_star.dim_cliente"]) == len(dataset.dim_cliente)
    assert len(fake_engine.committed_tables["dw_star.dim_produto"]) == len(dataset.dim_produto)
    assert len(fake_engine.committed_tables["dw_star.fato_vendas"]) == len(dataset.fato_vendas)

    second_run = seed_mod.seed_database(engine=fake_engine, dataset=dataset, schema="dw_star")
    assert fake_engine.commit_calls == 2
    assert fake_engine.rollback_calls == 0
    for table_name, stats in second_run.items():
        assert stats["inserted"] == 0, f"Tabela {table_name} inseriu linhas na reexecucao"
        assert stats["after"] == first_run[table_name]["after"]
        assert stats["skipped"] == stats["after"]


def test_seed_database_rolls_back_all_tables_on_error(monkeypatch: pytest.MonkeyPatch) -> None:
    fake_engine = _FakeEngine()
    dataset = seed_mod.build_seed_dataset(seed=7, num_vendas=10_000)

    monkeypatch.setattr(
        seed_mod,
        "execute_values",
        _make_fake_execute_values(fail_on_table="fato_vendas"),
    )

    with pytest.raises(RuntimeError, match="Erro simulado"):
        seed_mod.seed_database(engine=fake_engine, dataset=dataset, schema="dw_star")

    assert fake_engine.commit_calls == 0
    assert fake_engine.rollback_calls == 1
    assert fake_engine.committed_tables == {}


def test_insert_ignore_conflicts_commits_before_counting(monkeypatch: pytest.MonkeyPatch) -> None:
    fake_engine = _FakeEngine()
    monkeypatch.setattr(seed_mod, "execute_values", _make_fake_execute_values())

    rows = [
        {"produto_sk": 1, "sku": "SKU-0001"},
        {"produto_sk": 2, "sku": "SKU-0002"},
    ]
    conn = fake_engine.raw_connection()
    try:
        stats = seed_mod._insert_ignore_conflicts(
            conn=conn,
            schema="dw_star",
            table="dim_produto",
            columns=("produto_sk", "sku"),
            conflict_columns=("produto_sk",),
            rows=rows,
            key_fn=lambda r: r["produto_sk"],
            commit=True,
        )
    finally:
        conn.close()

    assert fake_engine.commit_calls == 1
    assert fake_engine.rollback_calls == 0
    assert stats == {"before": 0, "inserted": 2, "skipped": 0, "after": 2}
    assert len(fake_engine.committed_tables["dw_star.dim_produto"]) == 2


def test_apply_schema_commits_and_rolls_back_on_error() -> None:
    fake_engine = _FakeEngine()
    apply_schema(engine=fake_engine, schema_path=SCHEMA_SQL_PATH)
    assert fake_engine.commit_calls == 1
    assert fake_engine.rollback_calls == 0
    assert len(fake_engine.committed_ddl) == 1

    failing_engine = _FakeEngine()
    failing_engine.ddl_error = "Falha DDL simulada"
    with pytest.raises(RuntimeError, match="Falha DDL simulada"):
        apply_schema(engine=failing_engine, schema_path=SCHEMA_SQL_PATH)
    assert failing_engine.commit_calls == 0
    assert failing_engine.rollback_calls == 1
    assert failing_engine.committed_ddl == []


def test_env_config_and_sql_artifacts_structure(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text(
        "POSTGRES_HOST=localhost\n"
        "POSTGRES_PORT=5432\n"
        "POSTGRES_DB=portfolio_db\n"
        "POSTGRES_USER=tester\n"
        "POSTGRES_PASSWORD=secret_test\n"
        "DW_SCHEMA=dw_star\n",
        encoding="utf-8",
    )
    for var in ("POSTGRES_HOST", "POSTGRES_PORT", "POSTGRES_DB", "POSTGRES_USER", "POSTGRES_PASSWORD", "DW_SCHEMA", "DATABASE_URL"):
        monkeypatch.delenv(var, raising=False)

    cfg = load_database_config(env_path=env_file)
    assert cfg.host == "localhost"
    assert cfg.port == 5432
    assert cfg.database == "portfolio_db"
    assert cfg.schema == "dw_star"

    with pytest.raises(ValueError):
        validate_schema_name("dw_star; DROP TABLE x;")

    schema_sql = SCHEMA_SQL_PATH.read_text(encoding="utf-8")
    for token in ("CREATE SCHEMA IF NOT EXISTS dw_star", "dim_tempo", "dim_cliente", "dim_produto", "fato_vendas", "REFERENCES", "CREATE INDEX"):
        assert token in schema_sql

    queries = parse_analytical_queries(QUERIES_SQL_PATH)
    assert len(queries) == 4
    queries_sql = QUERIES_SQL_PATH.read_text(encoding="utf-8")
    for token in ("WITH", "SUM(", "OVER (", "DENSE_RANK()", "LAG(", "coorte_mes", "recompra"):
        assert token in queries_sql
