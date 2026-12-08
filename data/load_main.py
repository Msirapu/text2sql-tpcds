import duckdb, psycopg2, io, time, os

PG_HOST = 'postgres'
PG_PORT = 5432
PG_DB   = 'tpcds'
PG_USER = 'tpcds_user'
PG_PASS = os.environ["POSTGRES_PASSWORD"]

TABLES = [
    'date_dim', 'time_dim', 'income_band', 'reason',
    'ship_mode', 'warehouse', 'call_center', 'catalog_page',
    'web_page', 'customer_address', 'customer_demographics',
    'household_demographics', 'item', 'store', 'promotion',
    'web_site', 'customer', 'store_sales', 'store_returns',
    'catalog_sales', 'catalog_returns', 'web_sales', 'web_returns'
]

def load_table(cur, con, table):
    print(f'  Loading {table}...', flush=True)
    rows = con.execute(f'SELECT * FROM {table}').fetchall()
    if not rows:
        print(f'  {table}: 0 rows', flush=True)
        return 0
    cur.execute(f'TRUNCATE TABLE {table} CASCADE')
    buf = io.StringIO()
    for r in rows:
        buf.write('\t'.join('' if v is None else str(v) for v in r) + '\n')
    buf.seek(0)
    cur.copy_from(buf, table, sep='\t', null='')
    print(f'  {table}: {len(rows):,} rows done', flush=True)
    return len(rows)

print('Generating TPC-DS data...', flush=True)
con = duckdb.connect(':memory:')
con.execute('INSTALL tpcds; LOAD tpcds; CALL dsdgen(sf=1)')
print('Data ready.', flush=True)

conn = psycopg2.connect(host=PG_HOST, port=PG_PORT, dbname=PG_DB, user=PG_USER, password=PG_PASS)
cur = conn.cursor()
print('Connected to PostgreSQL.', flush=True)

total = 0
for table in TABLES:
    n = load_table(cur, con, table)
    conn.commit()
    total += n

print(f'Done. {total:,} rows loaded.', flush=True)
cur.close()
conn.close()
