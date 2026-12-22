"""Gerador de dados deterministico e idempotente para o schema dw_star."""

from __future__ import annotations

import os
import random
import sys
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
from typing import Any, TypeVar

from psycopg2.extras import execute_values
from sqlalchemy.engine import Engine

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.db import db_transaction, get_engine, load_database_config, validate_schema_name

T = TypeVar("T")
K = TypeVar("K")

DEFAULT_SEED = 42
DEFAULT_NUM_VENDAS = 12_000
MIN_VENDAS_PORTFOLIO = 10_000

_MESES_PT = {
    1: "Janeiro",
    2: "Fevereiro",
    3: "Marco",
    4: "Abril",
    5: "Maio",
    6: "Junho",
    7: "Julho",
    8: "Agosto",
    9: "Setembro",
    10: "Outubro",
    11: "Novembro",
    12: "Dezembro",
}

_DIAS_SEMANA_PT = {
    1: "Segunda-feira",
    2: "Terca-feira",
    3: "Quarta-feira",
    4: "Quinta-feira",
    5: "Sexta-feira",
    6: "Sabado",
    7: "Domingo",
}

_PRIMEIROS_NOMES = (
    "Ana", "Bruno", "Camila", "Daniel", "Eduardo", "Fernanda", "Gabriel", "Helena",
    "Igor", "Juliana", "Lucas", "Mariana", "Natalia", "Otavio", "Patricia", "Rafael",
    "Sofia", "Thiago", "Vanessa", "Wesley",
)

_SOBRENOMES = (
    "Almeida", "Barbosa", "Cardoso", "Dias", "Esteves", "Ferreira", "Gomes", "Henrique",
    "Lima", "Martins", "Nogueira", "Oliveira", "Pereira", "Queiroz", "Ribeiro", "Silva",
    "Souza", "Teixeira", "Vieira", "Xavier",
)

_CIDADES_POR_UF: tuple[tuple[str, str], ...] = (
    ("SP", "Sao Paulo"),
    ("SP", "Campinas"),
    ("RJ", "Rio de Janeiro"),
    ("MG", "Belo Horizonte"),
    ("PR", "Curitiba"),
    ("RS", "Porto Alegre"),
    ("SC", "Florianopolis"),
    ("BA", "Salvador"),
    ("PE", "Recife"),
    ("CE", "Fortaleza"),
    ("DF", "Brasilia"),
    ("GO", "Goiania"),
)

_SEGMENTOS = ("Varejo", "Corporativo", "VIP", "Marketplace")
_SEGMENTO_PESOS = (0.50, 0.20, 0.12, 0.18)
_CANAIS_AQUISICAO = ("Organico", "Pago", "Indicacao", "Parceiro")
_CANAIS_VENDA = ("E-commerce", "App", "Loja Fisica", "B2B")
_CANAL_PESOS = (0.44, 0.28, 0.16, 0.12)

_CATALOGO_BASE: tuple[tuple[str, str, str, float, float], ...] = (
    ("Eletronicos", "Monitores", "VisionTech", 1299.90, 820.00),
    ("Eletronicos", "Audio", "SoundCore", 449.90, 240.00),
    ("Eletronicos", "Tablets", "Lumina", 1899.00, 1280.00),
    ("Eletronicos", "Cameras", "OpticPro", 980.00, 610.00),
    ("Perifericos", "Teclados", "KeyCraft", 389.90, 195.00),
    ("Perifericos", "Mouses", "SwiftClick", 229.90, 110.00),
    ("Perifericos", "Headsets", "PulseAudio", 349.00, 175.00),
    ("Perifericos", "Webcams", "ClearCam", 299.90, 155.00),
    ("Casa & Escritorio", "Cadeiras", "ErgoSeat", 1490.00, 890.00),
    ("Casa & Escritorio", "Mesas", "WorkSpace", 1150.00, 690.00),
    ("Casa & Escritorio", "Iluminacao", "BrightLine", 189.90, 85.00),
    ("Casa & Escritorio", "Organizacao", "DeskBox", 119.90, 52.00),
    ("Redes & Armazenamento", "Roteadores", "NetWave", 499.90, 285.00),
    ("Redes & Armazenamento", "SSDs", "FlashCore", 549.00, 340.00),
    ("Redes & Armazenamento", "Hubs USB", "LinkHub", 179.90, 84.00),
    ("Redes & Armazenamento", "Nobreaks", "VoltSafe", 699.00, 445.00),
    ("Acessorios", "Mochilas", "UrbanPack", 269.90, 125.00),
    ("Acessorios", "Suportes", "FlexMount", 149.90, 64.00),
    ("Acessorios", "Cabos", "CopperPro", 79.90, 26.00),
    ("Acessorios", "Carregadores", "PowerMax", 159.90, 72.00),
)


@dataclass(frozen=True)
class SeedDataset:
    """Conjunto completo e ordenado de registros para carga no schema dw_star."""

    dim_tempo: tuple[dict[str, Any], ...]
    dim_cliente: tuple[dict[str, Any], ...]
    dim_produto: tuple[dict[str, Any], ...]
    fato_vendas: tuple[dict[str, Any], ...]


def _round_money(value: Decimal | float) -> Decimal:
    return Decimal(str(value)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def generate_dim_tempo(
    start_date: date = date(2024, 1, 1),
    end_date: date = date(2025, 12, 31),
) -> tuple[dict[str, Any], ...]:
    """Gera o calendario diario deterministico para dim_tempo."""
    rows: list[dict[str, Any]] = []
    current = start_date
    while current <= end_date:
        iso_weekday = current.isoweekday()
        rows.append(
            {
                "tempo_sk": int(current.strftime("%Y%m%d")),
                "data_completa": current,
                "ano": current.year,
                "trimestre": ((current.month - 1) // 3) + 1,
                "mes": current.month,
                "nome_mes": _MESES_PT[current.month],
                "ano_mes": current.strftime("%Y-%m"),
                "dia": current.day,
                "dia_semana": iso_weekday,
                "nome_dia_semana": _DIAS_SEMANA_PT[iso_weekday],
                "eh_fim_de_semana": iso_weekday >= 6,
            }
        )
        current += timedelta(days=1)
    return tuple(rows)


def generate_dim_cliente(
    rng: random.Random,
    num_clientes: int = 800,
    min_signup: date = date(2023, 1, 1),
    max_signup: date = date(2025, 11, 30),
) -> tuple[dict[str, Any], ...]:
    """Gera clientes deterministicos para dim_cliente."""
    span_days = (max_signup - min_signup).days
    rows: list[dict[str, Any]] = []

    for idx in range(1, num_clientes + 1):
        nome = f"{rng.choice(_PRIMEIROS_NOMES)} {rng.choice(_SOBRENOMES)}"
        segmento = rng.choices(_SEGMENTOS, weights=_SEGMENTO_PESOS, k=1)[0]
        estado, cidade = rng.choice(_CIDADES_POR_UF)
        canal_aquisicao = rng.choice(_CANAIS_AQUISICAO)
        data_cadastro = min_signup + timedelta(days=rng.randint(0, span_days))

        rows.append(
            {
                "cliente_sk": idx,
                "cliente_codigo": f"CLI-{idx:05d}",
                "nome": nome,
                "segmento": segmento,
                "estado": estado,
                "cidade": cidade,
                "canal_aquisicao": canal_aquisicao,
                "data_cadastro": data_cadastro,
            }
        )
    return tuple(rows)


def generate_dim_produto(
    rng: random.Random,
    num_produtos: int = 60,
) -> tuple[dict[str, Any], ...]:
    """Gera catalogo deterministico para dim_produto."""
    edicoes = ("Essential", "Plus", "Pro")
    rows: list[dict[str, Any]] = []

    for idx in range(1, num_produtos + 1):
        cat, subcat, marca, base_price, base_cost = _CATALOGO_BASE[(idx - 1) % len(_CATALOGO_BASE)]
        tier_idx = (idx - 1) // len(_CATALOGO_BASE)
        tier_name = edicoes[tier_idx % len(edicoes)]
        multiplier = Decimal(str(1.0 + 0.18 * tier_idx + rng.uniform(-0.04, 0.06)))

        preco_tabela = _round_money(Decimal(str(base_price)) * multiplier)
        custo_unitario = _round_money(Decimal(str(base_cost)) * multiplier)
        if custo_unitario > preco_tabela:
            custo_unitario = _round_money(preco_tabela * Decimal("0.75"))

        rows.append(
            {
                "produto_sk": idx,
                "sku": f"SKU-{idx:04d}",
                "nome_produto": f"{marca} {subcat[:-1] if subcat.endswith('s') else subcat} {tier_name} {idx:02d}",
                "categoria": cat,
                "subcategoria": subcat,
                "marca": marca,
                "preco_tabela": preco_tabela,
                "custo_unitario": custo_unitario,
            }
        )
    return tuple(rows)


def generate_fato_vendas(
    rng: random.Random,
    dim_tempo: Sequence[dict[str, Any]],
    dim_cliente: Sequence[dict[str, Any]],
    dim_produto: Sequence[dict[str, Any]],
    num_vendas: int = DEFAULT_NUM_VENDAS,
) -> tuple[dict[str, Any], ...]:
    """Gera itens de venda deterministicos com sazonalidade, recompra e margens consistentes."""
    if num_vendas <= 0:
        raise ValueError("num_vendas deve ser positivo.")

    # Pesos sazonais por mes (Q4 e novembro mais fortes)
    tempo_weights = [
        1.55 if row["mes"] == 11 else (1.35 if row["mes"] == 12 else (1.10 if row["mes"] in (5, 7, 10) else 0.90))
        for row in dim_tempo
    ]
    # Concentra recompra em clientes ativos/VIPs para curvas de coorte realistas
    cliente_weights = [
        2.6 if c["segmento"] == "VIP" else (1.8 if c["segmento"] == "Corporativo" else 1.0)
        for c in dim_cliente
    ]

    rows: list[dict[str, Any]] = []
    pedido_seq = 1

    while len(rows) < num_vendas:
        tempo = rng.choices(dim_tempo, weights=tempo_weights, k=1)[0]
        cliente = rng.choices(dim_cliente, weights=cliente_weights, k=1)[0]

        if cliente["segmento"] == "Corporativo":
            canal_venda = rng.choices(_CANAIS_VENDA, weights=(0.20, 0.10, 0.10, 0.60), k=1)[0]
        else:
            canal_venda = rng.choices(_CANAIS_VENDA, weights=_CANAL_PESOS, k=1)[0]

        status_pedido = rng.choices(
            ("Concluido", "Cancelado", "Devolvido"),
            weights=(0.88, 0.07, 0.05),
            k=1,
        )[0]

        pedido_id = f"PED-{tempo['ano']}-{pedido_seq:06d}"
        pedido_seq += 1

        max_itens = min(rng.choices((1, 2, 3), weights=(0.62, 0.27, 0.11), k=1)[0], num_vendas - len(rows))
        produtos_pedido = rng.sample(dim_produto, k=max_itens)

        for item_idx, produto in enumerate(produtos_pedido, start=1):
            qtd_max = 6 if cliente["segmento"] == "Corporativo" else 3
            quantidade = rng.randint(1, qtd_max)

            variacao_preco = Decimal(str(rng.uniform(0.96, 1.04)))
            preco_unitario = _round_money(produto["preco_tabela"] * variacao_preco)
            receita_bruta = _round_money(preco_unitario * quantidade)

            desconto_pct = Decimal(str(rng.choice((0.0, 0.0, 0.05, 0.08, 0.10, 0.15))))
            if cliente["segmento"] == "VIP" and desconto_pct == Decimal("0.0"):
                desconto_pct = Decimal("0.05")
            desconto_valor = _round_money(receita_bruta * desconto_pct)
            if desconto_valor > receita_bruta:
                desconto_valor = receita_bruta

            receita_liquida = _round_money(receita_bruta - desconto_valor)
            custo_total = _round_money(produto["custo_unitario"] * quantidade)
            margem_bruta = _round_money(receita_liquida - custo_total)

            rows.append(
                {
                    "tempo_sk": tempo["tempo_sk"],
                    "cliente_sk": cliente["cliente_sk"],
                    "produto_sk": produto["produto_sk"],
                    "pedido_id": pedido_id,
                    "item_sequencia": item_idx,
                    "canal_venda": canal_venda,
                    "status_pedido": status_pedido,
                    "quantidade": quantidade,
                    "preco_unitario": preco_unitario,
                    "desconto_valor": desconto_valor,
                    "receita_bruta": receita_bruta,
                    "receita_liquida": receita_liquida,
                    "custo_total": custo_total,
                    "margem_bruta": margem_bruta,
                }
            )

    return tuple(rows)


def build_seed_dataset(
    seed: int = DEFAULT_SEED,
    num_vendas: int = DEFAULT_NUM_VENDAS,
    enforce_min_vendas: bool = True,
) -> SeedDataset:
    """Constroi o dataset deterministico completo para o schema dw_star."""
    if enforce_min_vendas and num_vendas < MIN_VENDAS_PORTFOLIO:
        raise ValueError(
            f"num_vendas ({num_vendas}) deve ser >= {MIN_VENDAS_PORTFOLIO} para atender ao volume minimo do DW."
        )

    rng = random.Random(seed)
    dim_tempo = generate_dim_tempo()
    dim_cliente = generate_dim_cliente(rng=rng)
    dim_produto = generate_dim_produto(rng=rng)
    fato_vendas = generate_fato_vendas(
        rng=rng,
        dim_tempo=dim_tempo,
        dim_cliente=dim_cliente,
        dim_produto=dim_produto,
        num_vendas=num_vendas,
    )
    return SeedDataset(
        dim_tempo=dim_tempo,
        dim_cliente=dim_cliente,
        dim_produto=dim_produto,
        fato_vendas=fato_vendas,
    )


def deduplicate_by_key(
    rows: Iterable[T],
    key_fn: Callable[[T], K],
) -> tuple[list[T], int]:
    """Remove duplicatas mantendo a primeira ocorrencia por chave natural/composta."""
    seen: set[K] = set()
    unique: list[T] = []
    duplicates = 0

    for row in rows:
        key = key_fn(row)
        if key in seen:
            duplicates += 1
            continue
        seen.add(key)
        unique.append(row)

    return unique, duplicates


def merge_idempotent(
    existing_rows: Iterable[T],
    incoming_rows: Iterable[T],
    key_fn: Callable[[T], K],
) -> tuple[list[T], int, int]:
    """Simula/executa merge idempotente preservando registros ja existentes."""
    merged, _ = deduplicate_by_key(existing_rows, key_fn)
    existing_keys = {key_fn(r) for r in merged}
    inserted = 0
    skipped = 0

    for row in incoming_rows:
        key = key_fn(row)
        if key in existing_keys:
            skipped += 1
            continue
        existing_keys.add(key)
        merged.append(row)
        inserted += 1

    return merged, inserted, skipped


def _fetch_table_count(cursor: Any, qualified_table: str) -> int:
    """Consulta a contagem atual de registros de uma tabela."""
    cursor.execute(f"SELECT COUNT(*) FROM {qualified_table};")
    return int(cursor.fetchone()[0])


def _insert_ignore_conflicts(
    conn: Any,
    schema: str,
    table: str,
    columns: Sequence[str],
    conflict_columns: Sequence[str],
    rows: Sequence[dict[str, Any]],
    key_fn: Callable[[dict[str, Any]], Any],
    commit: bool = True,
) -> dict[str, int]:
    """Executa INSERT ... ON CONFLICT DO NOTHING e calcula contagens apos commit."""
    unique_rows, _ = deduplicate_by_key(rows, key_fn)
    qualified_table = f"{schema}.{table}"

    with conn.cursor() as cursor:
        before_count = _fetch_table_count(cursor, qualified_table)

        if not unique_rows:
            return {"before": before_count, "inserted": 0, "skipped": 0, "after": before_count}

        cols_sql = ", ".join(columns)
        conflict_sql = ", ".join(conflict_columns)
        sql = (
            f"INSERT INTO {qualified_table} ({cols_sql}) VALUES %s "
            f"ON CONFLICT ({conflict_sql}) DO NOTHING;"
        )
        values = [tuple(row[col] for col in columns) for row in unique_rows]
        execute_values(cursor, sql, values, page_size=1000)

    if commit:
        conn.commit()

    with conn.cursor() as cursor:
        after_count = _fetch_table_count(cursor, qualified_table)

    inserted = after_count - before_count
    skipped = len(unique_rows) - inserted

    return {
        "before": before_count,
        "inserted": inserted,
        "skipped": skipped,
        "after": after_count,
    }


def seed_database(
    engine: Engine,
    dataset: SeedDataset,
    schema: str = "dw_star",
) -> dict[str, dict[str, int]]:
    """Popula o Star Schema em transacao atomica com COMMIT explicito antes das contagens finais."""
    valid_schema = validate_schema_name(schema)

    table_specs: list[tuple[str, tuple[str, ...], tuple[str, ...], Sequence[dict[str, Any]], Callable[[dict[str, Any]], Any]]] = [
        (
            "dim_tempo",
            (
                "tempo_sk", "data_completa", "ano", "trimestre", "mes",
                "nome_mes", "ano_mes", "dia", "dia_semana", "nome_dia_semana", "eh_fim_de_semana",
            ),
            ("tempo_sk",),
            dataset.dim_tempo,
            lambda r: r["tempo_sk"],
        ),
        (
            "dim_cliente",
            (
                "cliente_sk", "cliente_codigo", "nome", "segmento",
                "estado", "cidade", "canal_aquisicao", "data_cadastro",
            ),
            ("cliente_sk",),
            dataset.dim_cliente,
            lambda r: r["cliente_sk"],
        ),
        (
            "dim_produto",
            (
                "produto_sk", "sku", "nome_produto", "categoria",
                "subcategoria", "marca", "preco_tabela", "custo_unitario",
            ),
            ("produto_sk",),
            dataset.dim_produto,
            lambda r: r["produto_sk"],
        ),
        (
            "fato_vendas",
            (
                "tempo_sk", "cliente_sk", "produto_sk", "pedido_id", "item_sequencia",
                "canal_venda", "status_pedido", "quantidade", "preco_unitario",
                "desconto_valor", "receita_bruta", "receita_liquida", "custo_total", "margem_bruta",
            ),
            ("pedido_id", "item_sequencia"),
            dataset.fato_vendas,
            lambda r: (r["pedido_id"], r["item_sequencia"]),
        ),
    ]

    before_counts: dict[str, int] = {}
    unique_lengths: dict[str, int] = {}

    with db_transaction(engine) as raw_conn:
        for table, cols, conflict_cols, rows, key_fn in table_specs:
            batch_stats = _insert_ignore_conflicts(
                conn=raw_conn,
                schema=valid_schema,
                table=table,
                columns=cols,
                conflict_columns=conflict_cols,
                rows=rows,
                key_fn=key_fn,
                commit=False,
            )
            before_counts[table] = batch_stats["before"]
            unique_lengths[table] = batch_stats["inserted"] + batch_stats["skipped"]

    # Leitura pos-commit em nova conexao para garantir que as contagens refletem dados persistidos
    summary: dict[str, dict[str, int]] = {}
    verify_conn = engine.raw_connection()
    try:
        with verify_conn.cursor() as cursor:
            for table, _, _, _, _ in table_specs:
                after_count = _fetch_table_count(cursor, f"{valid_schema}.{table}")
                before_count = before_counts[table]
                inserted = after_count - before_count
                skipped = unique_lengths[table] - inserted
                summary[table] = {
                    "before": before_count,
                    "inserted": inserted,
                    "skipped": skipped,
                    "after": after_count,
                }
    finally:
        verify_conn.close()

    return summary


def main() -> None:
    """Ponto de entrada CLI para popular o schema dw_star."""
    config = load_database_config()
    seed = int(os.getenv("SEED_RANDOM_STATE", str(DEFAULT_SEED)))
    num_vendas = int(os.getenv("SEED_NUM_VENDAS", str(DEFAULT_NUM_VENDAS)))

    dataset = build_seed_dataset(seed=seed, num_vendas=num_vendas)
    engine = get_engine(config=config)
    try:
        summary = seed_database(engine=engine, dataset=dataset, schema=config.schema)
    finally:
        engine.dispose()

    print(f"Seed concluido no schema '{config.schema}' (seed={seed}, num_vendas={num_vendas}):")
    for table, stats in summary.items():
        print(
            f"  - {table}: antes={stats['before']} | inseridos={stats['inserted']} "
            f"| ignorados={stats['skipped']} | total={stats['after']}"
        )


if __name__ == "__main__":
    main()
