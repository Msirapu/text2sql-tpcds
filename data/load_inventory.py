import duckdb, psycopg2, io, time, os

PG_HOST = 'postgres'
PG_PORT = 5432
PG_DB   = 'tpcds'
PG_USER = 'tpcds_user'
PG_PASS = os.environ["POSTGRES_PASSWORD"]
CHUNK = 500000

print('Generating inventory data...', flush=True)
con = duckdb.connect(':memory:')
con.execute('INSTALL tpcds; LOAD tpcds; CALL dsdgen(sf=1)')
total = con.execute('SELECT COUNT(*) FROM inventory').fetchone()[0]
print(f'Total: {total:,} rows', flush=True)

conn = psycopg2.connect(host=PG_HOST, port=PG_PORT, dbname=PG_DB, user=PG_USER, password=PG_PASS)
cur = conn.cursor()
cur.execute('TRUNCATE TABLE inventory')
conn.commit()
print('Connected. Loading chunks...', flush=True)

loaded = 0
chunk = 0
while loaded < total:
    chunk += 1
    rows = con.execute(f'SELECT * FROM inventory LIMIT {CHUNK} OFFSET {loaded}').fetchall()
    if not rows:
        break
    buf = io.StringIO()
    for r in rows:
        buf.write('\t'.join('' if v is None else str(v) for v in r) + '\n')
    buf.seek(0)
    cur.copy_from(buf, 'inventory', sep='\t', null='')
    conn.commit()
    loaded += len(rows)
    print(f'  chunk {chunk}: {loaded:,}/{total:,}', flush=True)

print(f'Inventory done: {loaded:,} rows', flush=True)
cur.close()
conn.close()
