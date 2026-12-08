import duckdb, psycopg2, io, time, os

PG_HOST = 'postgres'
PG_PORT = 5432
PG_DB   = 'tpcds'
PG_USER = 'tpcds_user'
PG_PASS = os.environ["POSTGRES_PASSWORD"]
CHUNK = 200000

FACT_TABLES = [
    'store_sales', 'store_returns',
    'catalog_sales', 'catalog_returns',
    'web_sales', 'web_returns'
]

def load_chunked(cur, conn, con, table):
    total = con.execute(f'SELECT COUNT(*) FROM {table}').fetchone()[0]
    print(f'  {table}: {total:,} rows', flush=True)
    cur.execute(f'TRUNCATE TABLE {table} CASCADE')
    conn.commit()
    loaded = 0
    chunk = 0
    while loaded < total:
        chunk += 1
        rows = con.execute(f'SELECT * FROM {table} LIMIT {CHUNK} OFFSET {loaded}').fetchall()
        if not rows:
            break
        buf = io.StringIO()
        for r in rows:
            buf.write('\t'.join('' if v is None else str(v) for v in r) + '\n')
        buf.seek(0)
        cur.copy_from(buf, table, sep='\t', null='')
        conn.commit()
        loaded += len(rows)
        print(f'    chunk {chunk}: {loaded:,}/{total:,}', flush=True)
    print(f'  {table} done.', flush=True)

print('Generating TPC-DS data...', flush=True)
con = duckdb.connect(':memory:')
con.execute('INSTALL tpcds; LOAD tpcds; CALL dsdgen(sf=1)')
print('Data ready.', flush=True)

conn = psycopg2.connect(host=PG_HOST, port=PG_PORT, dbname=PG_DB, user=PG_USER, password=PG_PASS)
cur = conn.cursor()
print('Connected.', flush=True)

for table in FACT_TABLES:
    load_chunked(cur, conn, con, table)

print('All fact tables loaded.', flush=True)
cur.close()
conn.close()
