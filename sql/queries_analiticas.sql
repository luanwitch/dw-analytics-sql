-- =============================================================================
-- Queries Analiticas - Schema: dw_star
-- PostgreSQL 16+
-- Cada consulta e autossuficiente e utiliza CTEs encadeadas e Window Functions.
-- =============================================================================

-- [QUERY 1] Receita mensal, acumulado anual (YTD) e variacao MoM por canal de venda
WITH vendas_concluidas AS (
    SELECT
        t.ano,
        t.mes,
        t.ano_mes,
        f.canal_venda,
        f.pedido_id,
        f.receita_liquida,
        f.margem_bruta
    FROM dw_star.fato_vendas AS f
    INNER JOIN dw_star.dim_tempo AS t
        ON t.tempo_sk = f.tempo_sk
    WHERE f.status_pedido = 'Concluido'
),
receita_mensal_canal AS (
    SELECT
        ano,
        mes,
        ano_mes,
        canal_venda,
        COUNT(DISTINCT pedido_id) AS total_pedidos,
        ROUND(SUM(receita_liquida), 2) AS receita_liquida_mes,
        ROUND(SUM(margem_bruta), 2) AS margem_bruta_mes
    FROM vendas_concluidas
    GROUP BY ano, mes, ano_mes, canal_venda
),
metricas_temporais AS (
    SELECT
        ano,
        mes,
        ano_mes,
        canal_venda,
        total_pedidos,
        receita_liquida_mes,
        margem_bruta_mes,
        ROUND(
            SUM(receita_liquida_mes) OVER (
                PARTITION BY ano, canal_venda
                ORDER BY mes
                ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW
            ),
            2
        ) AS receita_acumulada_ytd,
        LAG(receita_liquida_mes) OVER (
            PARTITION BY canal_venda
            ORDER BY ano, mes
        ) AS receita_mes_anterior
    FROM receita_mensal_canal
)
SELECT
    ano_mes,
    canal_venda,
    total_pedidos,
    receita_liquida_mes,
    margem_bruta_mes,
    receita_acumulada_ytd,
    receita_mes_anterior,
    ROUND(receita_liquida_mes - receita_mes_anterior, 2) AS variacao_mom_abs,
    ROUND(
        ((receita_liquida_mes - receita_mes_anterior) / NULLIF(receita_mes_anterior, 0)) * 100.0,
        2
    ) AS variacao_mom_pct
FROM metricas_temporais
ORDER BY ano_mes DESC, receita_liquida_mes DESC;


-- [QUERY 2] Ranking mensal de produtos por categoria (DENSE_RANK) e participacao na categoria
WITH vendas_produto_mes AS (
    SELECT
        t.ano_mes,
        p.categoria,
        p.sku,
        p.nome_produto,
        SUM(f.quantidade) AS unidades_vendidas,
        ROUND(SUM(f.receita_liquida), 2) AS receita_liquida,
        ROUND(SUM(f.margem_bruta), 2) AS margem_bruta
    FROM dw_star.fato_vendas AS f
    INNER JOIN dw_star.dim_tempo AS t
        ON t.tempo_sk = f.tempo_sk
    INNER JOIN dw_star.dim_produto AS p
        ON p.produto_sk = f.produto_sk
    WHERE f.status_pedido = 'Concluido'
    GROUP BY t.ano_mes, p.categoria, p.sku, p.nome_produto
),
ranking_categoria AS (
    SELECT
        ano_mes,
        categoria,
        sku,
        nome_produto,
        unidades_vendidas,
        receita_liquida,
        margem_bruta,
        DENSE_RANK() OVER (
            PARTITION BY ano_mes, categoria
            ORDER BY receita_liquida DESC, unidades_vendidas DESC
        ) AS rank_categoria_mes,
        SUM(receita_liquida) OVER (
            PARTITION BY ano_mes, categoria
        ) AS receita_total_categoria_mes
    FROM vendas_produto_mes
)
SELECT
    ano_mes,
    categoria,
    rank_categoria_mes,
    sku,
    nome_produto,
    unidades_vendidas,
    receita_liquida,
    margem_bruta,
    ROUND(
        (receita_liquida / NULLIF(receita_total_categoria_mes, 0)) * 100.0,
        2
    ) AS participacao_categoria_pct
FROM ranking_categoria
WHERE rank_categoria_mes <= 3
ORDER BY ano_mes DESC, categoria, rank_categoria_mes;


-- [QUERY 3] Analise de retencao por coorte mensal e taxa de recompra
WITH compras_cliente_mes AS (
    SELECT DISTINCT
        f.cliente_sk,
        DATE_TRUNC('month', t.data_completa)::DATE AS mes_compra
    FROM dw_star.fato_vendas AS f
    INNER JOIN dw_star.dim_tempo AS t
        ON t.tempo_sk = f.tempo_sk
    WHERE f.status_pedido = 'Concluido'
),
primeira_compra AS (
    SELECT
        cliente_sk,
        MIN(mes_compra) AS coorte_mes
    FROM compras_cliente_mes
    GROUP BY cliente_sk
),
atividade_coorte AS (
    SELECT
        p.coorte_mes,
        c.mes_compra,
        (
            (EXTRACT(YEAR FROM c.mes_compra)::INT - EXTRACT(YEAR FROM p.coorte_mes)::INT) * 12
            + (EXTRACT(MONTH FROM c.mes_compra)::INT - EXTRACT(MONTH FROM p.coorte_mes)::INT)
        ) AS mes_indice,
        c.cliente_sk
    FROM compras_cliente_mes AS c
    INNER JOIN primeira_compra AS p
        ON p.cliente_sk = c.cliente_sk
),
retencao_agregada AS (
    SELECT
        coorte_mes,
        mes_indice,
        COUNT(DISTINCT cliente_sk) AS clientes_ativos
    FROM atividade_coorte
    WHERE mes_indice BETWEEN 0 AND 6
    GROUP BY coorte_mes, mes_indice
),
coorte_com_base AS (
    SELECT
        TO_CHAR(coorte_mes, 'YYYY-MM') AS coorte_mes,
        mes_indice,
        clientes_ativos,
        MAX(CASE WHEN mes_indice = 0 THEN clientes_ativos END) OVER (
            PARTITION BY coorte_mes
        ) AS tamanho_coorte_m0
    FROM retencao_agregada
)
SELECT
    coorte_mes,
    mes_indice,
    tamanho_coorte_m0,
    clientes_ativos,
    ROUND(
        (clientes_ativos::NUMERIC / NULLIF(tamanho_coorte_m0, 0)) * 100.0,
        2
    ) AS taxa_retencao_pct
FROM coorte_com_base
ORDER BY coorte_mes, mes_indice;


-- [QUERY 4] Taxa de recompra por segmento e receita acumulada (Curva ABC de clientes)
WITH pedidos_por_cliente AS (
    SELECT
        c.cliente_sk,
        c.cliente_codigo,
        c.segmento,
        COUNT(DISTINCT f.pedido_id) AS qtd_pedidos,
        MIN(t.data_completa) AS primeira_compra,
        MAX(t.data_completa) AS ultima_compra,
        ROUND(SUM(f.receita_liquida), 2) AS receita_total_cliente
    FROM dw_star.fato_vendas AS f
    INNER JOIN dw_star.dim_cliente AS c
        ON c.cliente_sk = f.cliente_sk
    INNER JOIN dw_star.dim_tempo AS t
        ON t.tempo_sk = f.tempo_sk
    WHERE f.status_pedido = 'Concluido'
    GROUP BY c.cliente_sk, c.cliente_codigo, c.segmento
),
curva_abc_clientes AS (
    SELECT
        cliente_sk,
        cliente_codigo,
        segmento,
        qtd_pedidos,
        (qtd_pedidos >= 2) AS eh_recomprador,
        receita_total_cliente,
        SUM(receita_total_cliente) OVER (
            ORDER BY receita_total_cliente DESC, cliente_sk
            ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW
        ) AS receita_acumulada_global,
        SUM(receita_total_cliente) OVER () AS receita_total_global
    FROM pedidos_por_cliente
),
clientes_classificados AS (
    SELECT
        segmento,
        qtd_pedidos,
        eh_recomprador,
        receita_total_cliente,
        CASE
            WHEN (receita_acumulada_global / NULLIF(receita_total_global, 0)) <= 0.80 THEN 'A'
            WHEN (receita_acumulada_global / NULLIF(receita_total_global, 0)) <= 0.95 THEN 'B'
            ELSE 'C'
        END AS classe_abc
    FROM curva_abc_clientes
)
SELECT
    segmento,
    COUNT(*) AS total_clientes,
    SUM(CASE WHEN eh_recomprador THEN 1 ELSE 0 END) AS clientes_recompra,
    ROUND(
        (SUM(CASE WHEN eh_recomprador THEN 1 ELSE 0 END)::NUMERIC / NULLIF(COUNT(*), 0)) * 100.0,
        2
    ) AS taxa_recompra_pct,
    ROUND(AVG(qtd_pedidos), 2) AS media_pedidos_por_cliente,
    ROUND(SUM(receita_total_cliente), 2) AS receita_segmento,
    SUM(CASE WHEN classe_abc = 'A' THEN 1 ELSE 0 END) AS clientes_classe_a
FROM clientes_classificados
GROUP BY segmento
ORDER BY receita_segmento DESC;
