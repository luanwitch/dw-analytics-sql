# dw-analytics-sql

Projeto de **Engenharia e Análise de Dados** com foco em modelagem dimensional (**Star Schema**), SQL analítico avançado em **PostgreSQL 16** e carga determinística/idempotente via Python (`SQLAlchemy` + `psycopg2`).

Tudo é isolado no schema **`dw_star`**, reaproveitando a instância PostgreSQL 16 já em execução em `localhost:5432` (configurada via `.env`), sem subir um segundo container conflitante na mesma porta.

---

## Diagrama do Star Schema (`dw_star`)

**Grão da tabela fato (`dw_star.fato_vendas`):** 1 linha por item de pedido (`pedido_id`, `item_sequencia`).

```text
+-----------------------------------+          +------------------------------------+
|        dw_star.dim_tempo          |          |        dw_star.dim_cliente         |
+-----------------------------------+          +------------------------------------+
| PK  tempo_sk (YYYYMMDD)   INTEGER |          | PK  cliente_sk             INTEGER |
| UQ  data_completa         DATE    |          | UQ  cliente_codigo     VARCHAR(20) |
|     ano                   SMALLINT|          |     nome              VARCHAR(120) |
|     trimestre             SMALLINT|          |     segmento           VARCHAR(30) |
|     mes                   SMALLINT|          |     estado                 CHAR(2) |
|     nome_mes          VARCHAR(20) |          |     cidade             VARCHAR(80) |
|     ano_mes               CHAR(7) |          |     canal_aquisicao    VARCHAR(30) |
|     dia                   SMALLINT|          |     data_cadastro             DATE |
|     dia_semana            SMALLINT|          +-----------------+------------------+
|     nome_dia_semana   VARCHAR(20) |                            |
|     eh_fim_de_semana      BOOLEAN |                            | 1:N
+-----------------+-----------------+                            |
                  | 1:N                                          |
                  +--------------------+    +--------------------+
                                       |    |
                                       v    v
                 +-----------------------------------------------+
                 |             dw_star.fato_vendas               |
                 +-----------------------------------------------+
                 | PK  venda_sk                          BIGINT  |
                 | FK  tempo_sk   -> dim_tempo(tempo_sk) INTEGER |
                 | FK  cliente_sk -> dim_cliente(...)    INTEGER |
                 | FK  produto_sk -> dim_produto(...)    INTEGER |
                 | UQ  (pedido_id, item_sequencia)               |
                 |     canal_venda                   VARCHAR(30) |
                 |     status_pedido                 VARCHAR(20) |
                 |     quantidade                        INTEGER |
                 |     preco_unitario              NUMERIC(12,2) |
                 |     desconto_valor              NUMERIC(12,2) |
                 |     receita_bruta               NUMERIC(14,2) |
                 |     receita_liquida             NUMERIC(14,2) |
                 |     custo_total                 NUMERIC(14,2) |
                 |     margem_bruta                NUMERIC(14,2) |
                 |     criado_em                     TIMESTAMPTZ |
                 +-----------------------+-----------------------+
                                         ^
                                         | 1:N
                 +-----------------------+-----------------------+
                 |             dw_star.dim_produto               |
                 +-----------------------------------------------+
                 | PK  produto_sk                        INTEGER |
                 | UQ  sku                           VARCHAR(24) |
                 |     nome_produto                 VARCHAR(140) |
                 |     categoria                     VARCHAR(60) |
                 |     subcategoria                  VARCHAR(60) |
                 |     marca                         VARCHAR(60) |
                 |     preco_tabela                NUMERIC(12,2) |
                 |     custo_unitario              NUMERIC(12,2) |
                 +-----------------------------------------------+
```

---

## Estrutura do Repositório

```text
dw-analytics-sql/
├── sql/
│   ├── schema.sql                  # DDL do schema dw_star, tabelas, constraints e indices
│   └── queries_analiticas.sql      # CTEs encadeadas, YTD, DENSE_RANK(), LAG() e coortes
├── src/
│   ├── __init__.py
│   ├── db.py                       # Configuracao via pathlib + python-dotenv + SQLAlchemy
│   ├── seed.py                     # Seed deterministico (>= 10.000 linhas) e idempotente
│   └── run_analytics.py            # Aplica schema, roda seed e executa queries analiticas
├── tests/
│   └── test_seed_idempotency.py    # Testes offline de determinismo e idempotencia
├── .env.example
├── .gitignore
├── requirements.txt
└── README.md
```

---

## Configuração Rápida

### 1. Ambiente virtual e dependências

```powershell
cd C:\projetos\dw-analytics-sql
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

### 2. Variáveis de ambiente

Copie `.env.example` para `.env` e ajuste com as credenciais do PostgreSQL 16 já rodando em `localhost:5432`:

```powershell
Copy-Item .env.example .env
```

> Nunca versione `.env` nem arquivos de dados gerados. O `.gitignore` já bloqueia `.env`, `.venv/` e artefatos locais.

---

## Execução

### Pipeline completo em Python (DDL + Seed + Queries Analíticas)

```powershell
python -m src.run_analytics
```

Para executar apenas o seed (após o schema criado) e validar a idempotência na prática (na 2ª execução `inseridos=0`):

```powershell
python -m src.seed
python -m src.seed
```

### Testes unitários (sem banco ao vivo)

```powershell
pytest -v
```

### Uso direto com `psql`

Se quiser aplicar o schema e executar as consultas diretamente via `psql` (local ou via `docker exec` no container PostgreSQL já existente):

```bash
# Aplicar DDL idempotente no banco configurado
psql -h localhost -p 5432 -U <POSTGRES_USER> -d <POSTGRES_DB> -f sql/schema.sql

# Executar todas as consultas analiticas
psql -h localhost -p 5432 -U <POSTGRES_USER> -d <POSTGRES_DB> -f sql/queries_analiticas.sql
```

Caso o `psql` esteja apenas dentro do container PostgreSQL já ativo (ex.: usando `docker exec`):

```bash
docker exec -i <nome_container_postgres> psql -U <POSTGRES_USER> -d <POSTGRES_DB> < sql/schema.sql
docker exec -i <nome_container_postgres> psql -U <POSTGRES_USER> -d <POSTGRES_DB> < sql/queries_analiticas.sql
```

---

## Análise de Performance com `EXPLAIN ANALYZE`

Após popular o schema `dw_star`, atualize as estatísticas do otimizador e inspecione os planos reais de execução:

```sql
ANALYZE dw_star.dim_tempo;
ANALYZE dw_star.dim_cliente;
ANALYZE dw_star.dim_produto;
ANALYZE dw_star.fato_vendas;

-- Exemplo 1: agregacao de vendas concluidas por mes e canal (verifica uso de idx_fato_vendas_status_tempo_cover)
EXPLAIN (ANALYZE, BUFFERS)
SELECT
    t.ano_mes,
    f.canal_venda,
    SUM(f.receita_liquida) AS receita_liquida,
    SUM(f.margem_bruta)    AS margem_bruta
FROM dw_star.fato_vendas AS f
JOIN dw_star.dim_tempo   AS t ON t.tempo_sk = f.tempo_sk
WHERE f.status_pedido = 'Concluido'
  AND t.ano = 2025
GROUP BY t.ano_mes, f.canal_venda;

-- Exemplo 2: consulta de coorte/recompra filtrada por cliente (verifica uso do indice parcial)
EXPLAIN (ANALYZE, BUFFERS)
SELECT
    f.cliente_sk,
    COUNT(DISTINCT DATE_TRUNC('month', t.data_completa)) AS meses_ativos
FROM dw_star.fato_vendas AS f
JOIN dw_star.dim_tempo   AS t ON t.tempo_sk = f.tempo_sk
WHERE f.status_pedido = 'Concluido'
GROUP BY f.cliente_sk;
```

**O que observar no plano:**
- `Index Only Scan` / `Index Scan` em `idx_fato_vendas_status_tempo_cover` quando a seletividade de `status_pedido` + `tempo_sk` ou a leitura apenas de colunas incluídas (`INCLUDE`) evita acesso ao heap (`Heap Fetches: 0` após `VACUUM ANALYZE`).
- `Hash Join` vs `Nested Loop`: para leituras analíticas sobre ~88% da tabela (`status_pedido = 'Concluido'`), o planejador do PostgreSQL frequentemente prefere `Seq Scan` + `Hash Join` em tabelas pequenas/médias (~12k linhas), passando a usar os índices com mais vantagem quando há filtro seletivo de período/cliente ou crescimento para milhões de linhas.
- `WindowAgg` + `Sort`: avalie `Buffers: shared hit` vs `temp read/written` para confirmar que ordenações de `SUM() OVER`, `DENSE_RANK()` e `LAG()` ocorrem em memória (`work_mem`).

---

## Trade-offs de Modelagem e Engenharia

1. **Star Schema vs. 3NF / Snowflake:**
   - As dimensões `dim_cliente` e `dim_produto` mantêm atributos descritivos desnormalizados (`categoria`/`subcategoria`/`marca`, `estado`/`cidade`), reduzindo o número de `JOIN`s em consultas de BI e simplificando `GROUP BY` e `PARTITION BY`. O custo é pequena redundância de texto nas dimensões, irrelevante frente ao ganho de legibilidade e performance analítica.
2. **Surrogate Keys inteiras (`tempo_sk` em `YYYYMMDD`, `cliente_sk`, `produto_sk`):**
   - Joins e índices B-Tree em `INTEGER` ocupam menos memória e cache que chaves `VARCHAR` compostas. O formato `YYYYMMDD` em `tempo_sk` ainda permite leitura humana direta e particionamento por intervalo sem obrigar join com `dim_tempo` em filtros simples de data.
3. **Medidas pré-calculadas na fato (`receita_bruta`, `receita_liquida`, `custo_total`, `margem_bruta`):**
   - Armazenar valores já consolidados evita divergência de regra de arredondamento entre analistas/ferramentas e acelera agregações. Em contrapartida, alterações retrospectivas de custo unitário na dimensão não alteram automaticamente o histórico faturado (o que, em finanças/vendas, costuma ser desejável por preservar o custo histórico do momento da venda).
4. **Idempotência com `INSERT ... ON CONFLICT DO NOTHING` vs. `COPY` + Staging + `MERGE`:**
   - Para lotes médios (~10k–100k linhas) com `execute_values` (`page_size=1000`), `ON CONFLICT (pedido_id, item_sequencia) DO NOTHING` garante reexecução segura em uma única transação com código enxuto. Para cargas de milhões de linhas por execução, o padrão recomendado seria `COPY` para tabela `staging` não-logada seguido de `MERGE` (disponível no PostgreSQL 15+).
5. **Índices de cobertura (`INCLUDE`) e parcial (`WHERE status_pedido = 'Concluido'`):**
   - Aceleram consultas de receita e coorte de pedidos válidos reduzindo o tamanho do índice em disco. O trade-off é maior custo de escrita em `INSERT`/`UPDATE` e necessidade de manutenção de `VACUUM`/`ANALYZE`.
