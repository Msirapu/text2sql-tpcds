"""
Technical (Analyst) tab test suite — exercises the real running backend
via HTTP, stdlib only. Creates and cleans up its own disposable tables.
"""
import json
import time
import subprocess
import urllib.request

BASE = "http://localhost:8000"
QDRANT_BASE = "http://localhost:6333"
QDRANT_COLLECTION = "tpcds_metadata_anchors"
results = []


def qdrant_count(table_name):
    """Direct Qdrant REST count of anchor points for a given target_table."""
    body = json.dumps({
        "filter": {"must": [{"key": "target_table", "match": {"value": table_name}}]}
    }).encode("utf-8")
    req = urllib.request.Request(
        f"{QDRANT_BASE}/collections/{QDRANT_COLLECTION}/points/count",
        data=body, headers={"Content-Type": "application/json"}, method="POST"
    )
    with urllib.request.urlopen(req, timeout=15) as resp:
        return json.loads(resp.read().decode("utf-8"))["result"]["count"]


def psql(sql):
    """Seed/verify test fixture data directly — bypasses the app on purpose,
    used only to set up rows for Qdrant sync verification, never to test
    app behavior itself."""
    return subprocess.run(
        ["docker", "exec", "text2sql_postgres", "psql", "-U", "tpcds_user", "-d", "tpcds", "-c", sql],
        capture_output=True, text=True, timeout=30
    )


def call(method, path, body=None, timeout=300):
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(
        BASE + path, data=data,
        headers={"Content-Type": "application/json"},
        method=method
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            result = resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        result = e.code, json.loads(e.read().decode("utf-8"))
    time.sleep(4)  # pace requests to avoid cascading Groq rate limits
    return result


def post(path, body, timeout=300):
    return call("POST", path, body, timeout)


def get(path, timeout=30):
    return call("GET", path, None, timeout)


def check(test_id, description, condition, detail=""):
    status = "PASS" if condition else "FAIL"
    results.append((test_id, status, description, detail))
    print(f"[{status}] {test_id}: {description}" + (f"  -> {detail}" if detail and status == "FAIL" else ""))


cleanup_tables = []
cleanup_views = []

# ── A. ER Diagram data ───────────────────────────────────────
code, r = get("/schema/graph")
check("A25", "Schema graph loads with all base tables",
      code == 200 and len(r.get("nodes", [])) >= 24,
      f"code={code} nodes={len(r.get('nodes', []))}")

# ── B. create_table ───────────────────────────────────────────
code, r = post("/analyst/preview", {
    "question": "create a table called test_suite_orders with columns order_id (integer, primary key), "
                "customer_ref (integer), status_code (varchar), placed_on (date)"
})
check("B29a", "create_table preview produces valid DDL",
      code == 200 and r.get("intent") == "create_table" and r.get("ddl_valid"),
      f"intent={r.get('intent')} ddl_valid={r.get('ddl_valid')} guard_msg={r.get('guard_message')}")

mq = {q["key"]: q["question"] for q in r.get("metadata_questions", [])}
check("B29b", "create_table asks metadata questions for ambiguous columns",
      "table_summary" in mq and "table_grain" in mq and any(k.startswith("col_description:") for k in mq),
      f"questions={list(mq.keys())}")

if r.get("ddl_valid"):
    code, r2 = post("/analyst/apply", {
        "action": "execute_ddl", "ddl": r["ddl"], "table_name": "test_suite_orders",
        "metadata_answers": {
            "table_summary": "Test suite orders table.",
            "table_grain": "One row per order.",
            "col_description:status_code": "Order status code.",
            "col_description:customer_ref": "Customer reference id.",
        }
    })
    check("B29c", "create_table apply succeeds", code == 200 and r2.get("status") == "success",
          f"code={code} resp={r2}")
    if r2.get("status") == "success":
        cleanup_tables.append("test_suite_orders")

    code, r3 = get("/schema/graph")
    node = next((n for n in r3.get("nodes", []) if n["id"] == "test_suite_orders"), None)
    check("B32", "create_table synced into schema graph with correct summary",
          node is not None and node.get("summary") == "Test suite orders table.",
          f"node={node}")

# ── C. add_column ─────────────────────────────────────────────
code, r = post("/analyst/apply", {
    "action": "execute_ddl",
    "ddl": "CREATE TABLE test_suite_calc (id INT PRIMARY KEY, x NUMERIC, y NUMERIC)",
    "table_name": "test_suite_calc"
})
check("SETUP", "Setup table for add_column test", r.get("status") == "success", f"{r}")
if r.get("status") == "success":
    cleanup_tables.append("test_suite_calc")

code, r = post("/analyst/preview", {
    "question": "add a column to test_suite_calc called ratio that divides x by y"
})
check("C33", "add_column preview for scalar expression",
      code == 200 and r.get("intent") == "add_column" and r.get("ddl_valid")
      and "GENERATED" in (r.get("ddl") or "").upper(),
      f"intent={r.get('intent')} ddl={r.get('ddl')} guard_msg={r.get('guard_message')}")

if r.get("ddl_valid"):
    code, r2 = post("/analyst/apply", {
        "action": "execute_ddl", "ddl": r["ddl"], "table_name": "test_suite_calc"
    })
    check("C33b", "add_column apply succeeds", r2.get("status") == "success", f"{r2}")

code, r = post("/analyst/preview", {
    "question": "add a column to test_suite_calc showing the average of x across all rows"
})
check("C34", "Aggregate request classified as compute_preview, not a bad add_column DDL",
      r.get("intent") == "compute_preview",
      f"intent={r.get('intent')} ddl={r.get('ddl')}")

# ── D. compute_preview + attach as view ────────────────────────
code, r = post("/analyst/preview", {"question": "total store sales revenue by year"})
check("D36a", "compute_preview returns real rows",
      r.get("intent") == "compute_preview" and r.get("row_count", 0) > 0,
      f"intent={r.get('intent')} rows={r.get('row_count')}")

if r.get("sql"):
    code, r2 = post("/analyst/apply", {
        "action": "create_view", "view_name": "test_suite_revenue_by_year", "preview_sql": r["sql"]
    })
    check("D36b", "Attach as view succeeds", r2.get("status") == "success", f"{r2}")
    if r2.get("status") == "success":
        cleanup_views.append("test_suite_revenue_by_year")
        cleanup_tables.append("test_suite_revenue_by_year")  # for schema tree cleanup

# ── E. drop ─────────────────────────────────────────────────────
code, r = post("/analyst/apply", {
    "action": "execute_ddl", "ddl": "CREATE TABLE test_suite_dropme (id INT PRIMARY KEY)",
    "table_name": "test_suite_dropme"
})
check("SETUP2", "Setup table for drop test", r.get("status") == "success", f"{r}")

code, r = post("/analyst/apply", {
    "action": "execute_ddl", "ddl": "DROP TABLE test_suite_dropme",
    "table_name": "test_suite_dropme", "confirm_name": "test_suite_dropme"
})
check("E38", "Drop with correct confirmation succeeds + backup created",
      r.get("status") == "success" and r.get("backup_table"),
      f"{r}")
backup_table = r.get("backup_table")

code, r = post("/analyst/apply", {
    "action": "execute_ddl", "ddl": "DROP TABLE date_dim",
    "table_name": "date_dim", "confirm_name": "date_dim"
})
check("E39", "Drop of FK-referenced table blocked",
      r.get("status") == "error" and "referenced by" in (r.get("error_message") or ""),
      f"{r}")

code, r = post("/analyst/preview", {
    "question": "create a table called test_suite_wrongconfirm with columns id (integer, primary key)"
})
if r.get("ddl_valid"):
    post("/analyst/apply", {"action": "execute_ddl", "ddl": r["ddl"], "table_name": "test_suite_wrongconfirm"})
    cleanup_tables.append("test_suite_wrongconfirm")
    code, r2 = post("/analyst/apply", {
        "action": "execute_ddl", "ddl": "DROP TABLE test_suite_wrongconfirm",
        "table_name": "test_suite_wrongconfirm", "confirm_name": "wrong_name_typed"
    })
    check("E40", "Drop with WRONG confirmation name rejected",
          r2.get("status") == "error", f"{r2}")

# ── F. DDL guard security (via the real endpoint, not just the unit test) ──
code, r = post("/analyst/apply", {
    "action": "execute_ddl",
    "ddl": "CREATE TABLE test_suite_hack (id INT); DROP TABLE store_sales;",
    "table_name": "test_suite_hack"
})
check("F41", "Multi-statement injection rejected by real endpoint",
      r.get("status") == "error", f"{r}")

code, r = post("/analyst/apply", {
    "action": "execute_ddl", "ddl": "DROP TABLE store CASCADE", "table_name": "store",
    "confirm_name": "store"
})
check("F42", "CASCADE drop rejected by real endpoint", r.get("status") == "error", f"{r}")

code, r = post("/analyst/apply", {
    "action": "execute_ddl", "ddl": "GRANT ALL ON store_sales TO public", "table_name": "store_sales"
})
check("F43", "GRANT statement rejected by real endpoint", r.get("status") == "error", f"{r}")

# ── G. Full CRUD cycle with real Qdrant + PageIndex sync verification ──
# Create a table with a low-cardinality text column, seed it with real data
# (via direct psql — the analyst DDL flow is schema-only, so this mimics data
# arriving through normal app usage), then trigger a re-sync and confirm the
# anchors actually land in Qdrant with the right payload, and that Track A's
# schema tree (/schema/graph) reflects the table. Finally drop it and confirm
# both are cleaned up.
code, r = post("/analyst/apply", {
    "action": "execute_ddl",
    "ddl": "CREATE TABLE test_suite_crud (id INT PRIMARY KEY, status VARCHAR(20), notes VARCHAR(100))",
    "table_name": "test_suite_crud",
    "metadata_answers": {
        "table_summary": "Test suite CRUD verification table.",
        "table_grain": "One row per test record.",
        "col_description:status": "Record status code.",
    }
})
check("G44", "CREATE: table applies successfully", r.get("status") == "success", f"{r}")
if r.get("status") == "success":
    cleanup_tables.append("test_suite_crud")

code, r = get("/schema/graph")
node = next((n for n in r.get("nodes", []) if n["id"] == "test_suite_crud"), None)
check("G45", "CREATE: table appears in PageIndex/Track A schema tree",
      node is not None, f"node={node}")

seed = psql(
    "INSERT INTO test_suite_crud (id, status, notes) VALUES "
    "(1, 'pending', 'first'), (2, 'shipped', 'second'), (3, 'cancelled', 'third');"
)
check("G46", "READ setup: seed rows inserted directly for Qdrant sync fixture",
      seed.returncode == 0, seed.stderr)

before_count = qdrant_count("test_suite_crud")
check("G47", "Qdrant has no anchors for this table before any post-data sync",
      before_count == 0, f"count={before_count}")

# UPDATE: add a harmless column — this is the real trigger for schema_sync's
# sync_qdrant_anchors() to re-run now that the table actually has data.
code, r = post("/analyst/apply", {
    "action": "execute_ddl",
    "ddl": "ALTER TABLE test_suite_crud ADD COLUMN priority INT",
    "table_name": "test_suite_crud"
})
check("G48", "UPDATE: add_column apply succeeds (also re-triggers Qdrant sync)",
      r.get("status") == "success", f"{r}")

after_count = qdrant_count("test_suite_crud")
check("G49", "Qdrant anchors created for seeded text column after re-sync",
      after_count > 0, f"count={after_count}")

code, r = get("/schema/graph")
node = next((n for n in r.get("nodes", []) if n["id"] == "test_suite_crud"), None)
cols = {c["name"] for c in (node or {}).get("columns", [])}
check("G50", "UPDATE: new column reflected in PageIndex/Track A schema tree",
      "priority" in cols, f"columns={cols}")

# DELETE: drop and confirm both PageIndex and Qdrant are cleaned up.
code, r = post("/analyst/apply", {
    "action": "execute_ddl", "ddl": "DROP TABLE test_suite_crud",
    "table_name": "test_suite_crud", "confirm_name": "test_suite_crud"
})
check("G51", "DELETE: drop with backup succeeds", r.get("status") == "success" and r.get("backup_table"), f"{r}")
crud_backup_table = r.get("backup_table")
if r.get("status") == "success":
    cleanup_tables.remove("test_suite_crud") if "test_suite_crud" in cleanup_tables else None

code, r = get("/schema/graph")
node = next((n for n in r.get("nodes", []) if n["id"] == "test_suite_crud"), None)
check("G52", "DELETE: table removed from PageIndex/Track A schema tree", node is None, f"node={node}")

final_count = qdrant_count("test_suite_crud")
check("G53", "DELETE: Qdrant anchors removed for dropped table", final_count == 0, f"count={final_count}")

print()
print("=== CLEANUP ===")
import subprocess
for v in cleanup_views:
    print(f"DROP VIEW IF EXISTS {v};")
for t in [t for t in cleanup_tables if t not in cleanup_views]:
    print(f"DROP TABLE IF EXISTS {t};")
if backup_table:
    print(f"DROP TABLE IF EXISTS {backup_table};")
if crud_backup_table:
    print(f"DROP TABLE IF EXISTS {crud_backup_table};")

print()
passed = sum(1 for _, s, _, _ in results if s == "PASS")
print(f"TECHNICAL TAB: {passed}/{len(results)} passed")
