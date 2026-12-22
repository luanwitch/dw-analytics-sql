"""Aplica o schema SQL, executa o seed idempotente e roda as queries analiticas."""

from __future__ import annotations

import os
import re
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from sqlalchemy.engine import Engine

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.db import PROJECT_ROOT, db_transaction, get_engine, load_database_config, validate_schema_name
from src.seed import DEFAULT_NUM_VENDAS, DEFAULT_SEED, build_seed_dataset, seed_database

SCHEMA_SQL_PATH = PROJECT_ROOT / "sql" / "schema.sql"
QUERIES_SQL_PATH = PROJECT_ROOT / "sql" / "queries_analiticas.sql"
_QUERY_HEADER_RE = re.compile(r"^--\s*\[QUERY\s+(\d+)\]\s*(.+)$", re.MULTILINE)


@dataclass(frozen=True)
class AnalyticalQuery:
    """Representa uma consulta nomeada extraida de queries_analiticas.sql."""

    index: int
    title: str
    sql: str


def parse_analytical_queries(sql_path: Path = QUERIES_SQL_PATH) -> list[AnalyticalQuery]:
    """Divide o arquivo queries_analiticas.sql em consultas individuais pelos marcadores."""
    content = sql_path.read_text(encoding="utf-8")
    matches = list(_QUERY_HEADER_RE.finditer(content))
    if not matches:
        stripped = content.strip()
        return [AnalyticalQuery(index=1, title="Consulta Analitica", sql=stripped)] if stripped else []

    queries: list[AnalyticalQuery] = []
    for i, match in enumerate(matches):
        start = match.end()
        end = matches[i + 1].start() if i + 1 < len(matches) else len(content)
        sql_body = content[start:end].strip()
        if sql_body:
            queries.append(
                AnalyticalQuery(
                    index=int(match.group(1)),
                    title=match.group(2).strip(),
                    sql=sql_body,
                )
            )
    return queries


def apply_schema(engine: Engine, schema_path: Path = SCHEMA_SQL_PATH) -> None:
    """Aplica o script DDL schema.sql no PostgreSQL com COMMIT explicito."""
    ddl_sql = schema_path.read_text(encoding="utf-8")
    with db_transaction(engine) as raw_conn:
        with raw_conn.cursor() as cursor:
            cursor.execute(ddl_sql)


def fetch_warehouse_summary(engine: Engine, schema: str = "dw_star") -> dict[str, Any]:
    """Coleta contagens das tabelas e KPIs gerais de fato_vendas."""
    valid_schema = validate_schema_name(schema)
    tables = ("dim_tempo", "dim_cliente", "dim_produto", "fato_vendas")
    counts: dict[str, int] = {}

    raw_conn = engine.raw_connection()
    try:
        with raw_conn.cursor() as cursor:
            for table in tables:
                cursor.execute(f"SELECT COUNT(*) FROM {valid_schema}.{table};")
                counts[table] = int(cursor.fetchone()[0])

            cursor.execute(
                f"""
                SELECT
                    COUNT(DISTINCT pedido_id) AS pedidos_concluidos,
                    COALESCE(ROUND(SUM(receita_liquida), 2), 0) AS receita_liquida_total,
                    COALESCE(ROUND(SUM(margem_bruta), 2), 0) AS margem_bruta_total,
                    MIN(t.data_completa) AS data_min,
                    MAX(t.data_completa) AS data_max
                FROM {valid_schema}.fato_vendas AS f
                INNER JOIN {valid_schema}.dim_tempo AS t
                    ON t.tempo_sk = f.tempo_sk
                WHERE f.status_pedido = 'Concluido';
                """
            )
            kpi_row = cursor.fetchone()
    finally:
        raw_conn.close()

    return {
        "counts": counts,
        "kpis": {
            "pedidos_concluidos": int(kpi_row[0]),
            "receita_liquida_total": kpi_row[1],
            "margem_bruta_total": kpi_row[2],
            "data_min": kpi_row[3],
            "data_max": kpi_row[4],
        },
    }


def execute_analytical_queries(
    engine: Engine,
    queries_path: Path = QUERIES_SQL_PATH,
    preview_limit: int = 5,
) -> list[dict[str, Any]]:
    """Executa cada query de queries_analiticas.sql e retorna metadados + amostra."""
    queries = parse_analytical_queries(queries_path)
    results: list[dict[str, Any]] = []

    raw_conn = engine.raw_connection()
    try:
        with raw_conn.cursor() as cursor:
            for query in queries:
                started = time.perf_counter()
                cursor.execute(query.sql)
                rows = cursor.fetchall()
                elapsed_ms = (time.perf_counter() - started) * 1000.0
                columns = [desc[0] for desc in (cursor.description or ())]
                results.append(
                    {
                        "index": query.index,
                        "title": query.title,
                        "columns": columns,
                        "row_count": len(rows),
                        "elapsed_ms": round(elapsed_ms, 2),
                        "preview": rows[:preview_limit],
                    }
                )
    finally:
        raw_conn.close()

    return results


def _format_table(columns: list[str], rows: list[tuple[Any, ...]]) -> str:
    """Formata uma amostra de resultados em tabela ASCII legivel."""
    if not rows:
        return "  (sem registros)"

    str_rows = [[str(v) if v is not None else "NULL" for v in row] for row in rows]
    widths = [
        max(len(col), *(len(r[i]) for r in str_rows))
        for i, col in enumerate(columns)
    ]

    header = "  " + " | ".join(col.ljust(widths[i]) for i, col in enumerate(columns))
    sep = "  " + "-+-".join("-" * widths[i] for i in range(len(columns)))
    body = [
        "  " + " | ".join(r[i].ljust(widths[i]) for i in range(len(columns)))
        for r in str_rows
    ]
    return "\n".join([header, sep, *body])


def run_pipeline() -> None:
    """Executa o fluxo completo: DDL -> Seed -> Resumo -> Queries Analiticas."""
    config = load_database_config()
    seed = int(os.getenv("SEED_RANDOM_STATE", str(DEFAULT_SEED)))
    num_vendas = int(os.getenv("SEED_NUM_VENDAS", str(DEFAULT_NUM_VENDAS)))

    engine = get_engine(config=config)
    try:
        print(f"[1/4] Aplicando schema '{config.schema}' a partir de {SCHEMA_SQL_PATH.name}...")
        apply_schema(engine=engine, schema_path=SCHEMA_SQL_PATH)

        print(f"[2/4] Executando seed deterministico (seed={seed}, linhas_alvo={num_vendas})...")
        dataset = build_seed_dataset(seed=seed, num_vendas=num_vendas)
        seed_stats = seed_database(engine=engine, dataset=dataset, schema=config.schema)
        for table, stats in seed_stats.items():
            print(
                f"      {table:<12} -> inseridos: {stats['inserted']:>6} | "
                f"ignorados: {stats['skipped']:>6} | total: {stats['after']:>6}"
            )

        print(f"[3/4] Coletando resumo do Data Warehouse ({config.schema})...")
        summary = fetch_warehouse_summary(engine=engine, schema=config.schema)
        kpis = summary["kpis"]
        print(f"      Contagens       : {summary['counts']}")
        print(
            f"      Periodo         : {kpis['data_min']} a {kpis['data_max']} | "
            f"Pedidos concluidos: {kpis['pedidos_concluidos']}"
        )
        print(
            f"      Receita liquida : R$ {kpis['receita_liquida_total']} | "
            f"Margem bruta: R$ {kpis['margem_bruta_total']}"
        )

        print(f"[4/4] Executando consultas analiticas de {QUERIES_SQL_PATH.name}...")
        query_results = execute_analytical_queries(engine=engine, queries_path=QUERIES_SQL_PATH)
        for res in query_results:
            print(
                f"\n  >> Query {res['index']}: {res['title']} "
                f"({res['row_count']} linhas, {res['elapsed_ms']} ms)"
            )
            print(_format_table(res["columns"], res["preview"]))
    finally:
        engine.dispose()


if __name__ == "__main__":
    run_pipeline()
