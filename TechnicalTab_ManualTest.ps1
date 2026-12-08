<#
.SYNOPSIS
  Manual test companion for the Technical tab (http://localhost:8501).
  For each test case this prints the EXACT natural-language conversation
  to have with the bot (including what to type into the metadata-question
  boxes and the view-name/confirm boxes), then verifies the result in
  all three places the app is supposed to keep in sync:

    1. Postgres itself          (docker exec -> psql)
    2. PageIndex / Track A tree (backend\data\schema_index.json, read
                                  directly off disk - this repo bind-mounts
                                  ./backend into the backend container, so
                                  the host file IS the live file)
    3. Qdrant semantic anchors  (REST API on localhost:6333)

.USAGE
  Open http://localhost:8501 -> "Technical" tab in a browser.
  In a separate PowerShell window:

      . .\TechnicalTab_ManualTest.ps1        # load the functions
      Show-TC1                                # print TC1's conversation
      # ...go do it in the browser...
      Verify-TC1                              # check DB + PageIndex + Qdrant

  Or run everything guided, pausing at each step:

      .\TechnicalTab_ManualTest.ps1 -Walkthrough

  When done testing, clean up all three systems:

      .\TechnicalTab_ManualTest.ps1 -Cleanup

.NOTES
  All test objects use the "manual_test_" prefix - never collides with
  real TPC-DS tables or with the automated suite's "test_suite_" prefix
  (backend\_test_technical.py).

  Qdrant anchors are only created for TEXT columns that already have
  DATA at the moment a DDL is applied (see backend\analyst\schema_sync.py
  sync_qdrant_anchors). The Technical tab has no "insert data" intent, so
  TC1/TC2/TC4 will correctly show 0 anchors - that's expected, not a bug.
  TC7 seeds real data via direct psql (clearly marked as bypassing the
  app on purpose, exactly like backend\_test_technical.py's fixture setup)
  so you can see a real, non-zero Qdrant sync happen end-to-end.
#>

param(
    [switch]$Cleanup,
    [switch]$Walkthrough
)

$Container       = "text2sql_postgres"
$DbUser          = "tpcds_user"
$Db              = "tpcds"
$QdrantBase      = "http://localhost:6333"
$QdrantCollection = "tpcds_metadata_anchors"
$BackendBase     = "http://localhost:8000"
$SchemaIndexPath = Join-Path $PSScriptRoot "backend\data\schema_index.json"

# ══════════════════════════════════════════════════════════════
# LOW-LEVEL HELPERS
# ══════════════════════════════════════════════════════════════

function Invoke-Psql {
    param([Parameter(Mandatory)][string]$Sql)
    docker exec $Container psql -U $DbUser -d $Db -c $Sql
}

function Get-SchemaIndexNode {
    <# Reads backend\data\schema_index.json directly off disk and returns
       the node for $TableName under the "analyst" domain (Track A / PageIndex
       node created by sync_schema_tree()), or $null if not present. #>
    param([Parameter(Mandatory)][string]$TableName)
    if (-not (Test-Path $SchemaIndexPath)) {
        Write-Warning "schema_index.json not found at $SchemaIndexPath"
        return $null
    }
    $data = Get-Content $SchemaIndexPath -Raw | ConvertFrom-Json
    $analystDomain = $data.tree.nodes | Where-Object { $_.node_id -eq "analyst" }
    if (-not $analystDomain) { return $null }
    return $analystDomain.nodes | Where-Object { $_.title -eq $TableName }
}

function Get-QdrantAnchorCount {
    param([Parameter(Mandatory)][string]$TableName)
    $body = @{ filter = @{ must = @(@{ key = "target_table"; match = @{ value = $TableName } }) } } | ConvertTo-Json -Depth 6
    try {
        $resp = Invoke-RestMethod -Uri "$QdrantBase/collections/$QdrantCollection/points/count" -Method Post -ContentType "application/json" -Body $body
        return $resp.result.count
    } catch {
        Write-Warning "Qdrant count query failed: $_"
        return -1
    }
}

function Get-QdrantAnchors {
    param([Parameter(Mandatory)][string]$TableName, [int]$Limit = 20)
    $body = @{
        filter = @{ must = @(@{ key = "target_table"; match = @{ value = $TableName } }) }
        limit = $Limit
        with_payload = $true
        with_vector = $false
    } | ConvertTo-Json -Depth 6
    try {
        $resp = Invoke-RestMethod -Uri "$QdrantBase/collections/$QdrantCollection/points/scroll" -Method Post -ContentType "application/json" -Body $body
        return $resp.result.points
    } catch {
        Write-Warning "Qdrant scroll query failed: $_"
        return @()
    }
}

function Show-BackendSchemaGraphNode {
    <# What the RUNNING backend currently thinks this table looks like -
       served from Track A's in-memory cache, which normally mirrors
       schema_index.json exactly (only diverges if the file was edited
       by hand without going through the app - see Cleanup notes). #>
    param([Parameter(Mandatory)][string]$TableName)
    try {
        $resp = Invoke-RestMethod -Uri "$BackendBase/schema/graph" -Method Get
        return $resp.nodes | Where-Object { $_.id -eq $TableName }
    } catch {
        Write-Warning "GET /schema/graph failed (is the backend up?): $_"
        return $null
    }
}

function Section($title) {
    Write-Host ""
    Write-Host "==== $title ====" -ForegroundColor Cyan
}

function Pause-ForUI {
    if ($Walkthrough) { Read-Host "Press Enter once you've done this in the browser" | Out-Null }
}

function Show-SyncState {
    <# The three-way check used after every test case. #>
    param(
        [Parameter(Mandatory)][string]$TableName,
        [switch]$ExpectQdrantAnchors,
        [switch]$ExpectAbsent   # for drop tests - table should NOT be found anywhere
    )

    Write-Host ""
    Write-Host "-- 1. Postgres --" -ForegroundColor DarkGray
    Invoke-Psql "SELECT column_name, data_type, is_generated FROM information_schema.columns WHERE table_name='$TableName' ORDER BY ordinal_position;"
    if ($ExpectAbsent) {
        Write-Host "(0 rows above = correctly absent from Postgres)" -ForegroundColor DarkGray
    }

    Write-Host ""
    Write-Host "-- 2. PageIndex / Track A (schema_index.json, read straight off disk) --" -ForegroundColor DarkGray
    $node = Get-SchemaIndexNode -TableName $TableName
    if ($node) {
        Write-Host "summary : $($node.summary)"
        Write-Host "grain   : $($node.grain)"
        Write-Host "columns :"
        $node.columns.PSObject.Properties | ForEach-Object {
            Write-Host ("    {0,-15} type={1,-20} key={2,-3} desc={3}" -f $_.Name, $_.Value.type, $_.Value.key, $_.Value.description)
        }
    } elseif ($ExpectAbsent) {
        Write-Host "(no node found - correct, table was removed)" -ForegroundColor DarkGray
    } else {
        Write-Host "NOT FOUND - either sync failed, or you haven't applied the change yet." -ForegroundColor Yellow
    }

    Write-Host ""
    Write-Host "-- 2b. Same thing, as currently served by the RUNNING backend (should match 2) --" -ForegroundColor DarkGray
    $liveNode = Show-BackendSchemaGraphNode -TableName $TableName
    if ($liveNode) { Write-Host "live node summary: $($liveNode.summary)" }
    elseif ($ExpectAbsent) { Write-Host "(not present live - correct)" -ForegroundColor DarkGray }
    else { Write-Host "NOT FOUND in live /schema/graph." -ForegroundColor Yellow }

    Write-Host ""
    Write-Host "-- 3. Qdrant (collection: $QdrantCollection) --" -ForegroundColor DarkGray
    $count = Get-QdrantAnchorCount -TableName $TableName
    Write-Host "anchor count for target_table='$TableName': $count"
    if ($ExpectAbsent) {
        Write-Host "(expected 0 - anchors removed on drop)" -ForegroundColor DarkGray
    } elseif ($ExpectQdrantAnchors) {
        Write-Host "(expected > 0 - this table has seeded text-column data)" -ForegroundColor DarkGray
        if ($count -gt 0) { Get-QdrantAnchors -TableName $TableName | ForEach-Object {
            Write-Host ("    [{0}.{1}] '{2}' -> {3}" -f $_.payload.target_table, $_.payload.target_column, $_.payload.db_literal, $_.payload.resolved_description)
        } }
    } else {
        Write-Host "(expected 0 - table has no data yet, sync_qdrant_anchors needs existing rows in a text column)" -ForegroundColor DarkGray
    }
}

# ══════════════════════════════════════════════════════════════
# TC1 - create_table
# ══════════════════════════════════════════════════════════════
function Show-TC1 {
    Section "TC1 - create_table: manual_test_orders"
    Write-Host @"
YOU TYPE (chat box):
  create a table called manual_test_orders with columns order_id (integer, primary key), customer_ref (integer), status_code (varchar), placed_on (date)

The bot will show you the DDL and then ask a few metadata questions as
inline text boxes (table_summary / table_grain / one col_description per
non-obvious column - exact set is LLM-decided, answer whichever appear):

  table_summary                     -> Customer orders placed through any sales channel.
  table_grain                       -> One row per order.
  col_description:customer_ref      -> Foreign key reference to the customer who placed the order.
  col_description:status_code       -> Current status of the order (e.g. pending, shipped, cancelled).
  col_description:placed_on         -> Date the order was placed.
  (any other column question)       -> answer with a short, honest one-liner.

THEN CLICK: Confirm & Apply
"@
}
function Verify-TC1 {
    Pause-ForUI
    Show-SyncState -TableName "manual_test_orders"
}

# ══════════════════════════════════════════════════════════════
# TC2 - add_column (real generated column)
# ══════════════════════════════════════════════════════════════
function Show-TC2 {
    Section "TC2 - add_column: manual_test_calc.ratio"
    Write-Host @"
YOU TYPE (turn 1):
  create a table called manual_test_calc with columns id (integer, primary key), x (numeric), y (numeric)

Metadata answers (if asked):
  table_summary       -> Scratch table used to test computed columns.
  table_grain         -> One row per test record.
  col_description:x   -> First numeric operand.
  col_description:y   -> Second numeric operand.

CLICK: Confirm & Apply

YOU TYPE (turn 2):
  add a column to manual_test_calc called ratio that divides x by y

No metadata questions are expected for add_column. Just:
CLICK: Confirm & Apply
"@
}
function Verify-TC2 {
    Pause-ForUI
    Show-SyncState -TableName "manual_test_calc"
    Write-Host ""
    Write-Host "Specifically check 'ratio' is a real GENERATED column:" -ForegroundColor DarkGray
    Invoke-Psql "SELECT column_name, is_generated, generation_expression FROM information_schema.columns WHERE table_name='manual_test_calc' AND column_name='ratio';"
}

# ══════════════════════════════════════════════════════════════
# TC3 - aggregate request must NOT become a bogus column
# ══════════════════════════════════════════════════════════════
function Show-TC3 {
    Section "TC3 - aggregate request should redirect to a preview, not a broken column"
    Write-Host @"
(Run TC2 first - this reuses manual_test_calc.)

YOU TYPE:
  add a column to manual_test_calc showing the average of x across all rows

EXPECTED BOT BEHAVIOR: it should NOT offer "Confirm & Apply" for a DDL
that adds a per-row column computing AVG() - that's structurally impossible
as a generated column. It should instead treat this as a compute_preview
(the same kind of thing you'd ask on the Business tab) or explain that this
needs to be a view instead. Do not click any "apply DDL" button if one
incorrectly appears - that itself would be the bug this test is checking for.
"@
}
function Verify-TC3 {
    Pause-ForUI
    Write-Host "manual_test_calc must still have EXACTLY: id, x, y, ratio - nothing else." -ForegroundColor DarkGray
    Invoke-Psql "SELECT column_name FROM information_schema.columns WHERE table_name='manual_test_calc' ORDER BY ordinal_position;"
}

# ══════════════════════════════════════════════════════════════
# TC4 - compute_preview -> attach as view, correctness vs ground truth
# ══════════════════════════════════════════════════════════════
function Show-TC4 {
    Section "TC4 - compute_preview -> attach as view: manual_test_revenue_by_year"
    Write-Host @"
YOU TYPE:
  total store sales revenue by year

Let it run and show you the result table. In the "View name" box that
appears below, replace the default with:
  manual_test_revenue_by_year

CLICK: Attach as View
"@
}
function Verify-TC4 {
    Pause-ForUI
    Show-SyncState -TableName "manual_test_revenue_by_year"

    Write-Host ""
    Write-Host "-- Correctness: view output vs. independently-computed ground truth --" -ForegroundColor DarkGray
    Write-Host "What the app's view produced:"
    Invoke-Psql "SELECT * FROM manual_test_revenue_by_year ORDER BY 1;"
    Write-Host "Ground truth, computed directly (must match exactly):"
    Invoke-Psql "SELECT d.d_year, SUM(ss.ss_net_paid) AS revenue FROM store_sales ss JOIN date_dim d ON ss.ss_sold_date_sk = d.d_date_sk GROUP BY d.d_year ORDER BY d.d_year;"
}

# ══════════════════════════════════════════════════════════════
# TC5 - drop: wrong confirm (blocked by UI) then correct confirm (backup)
# ══════════════════════════════════════════════════════════════
function Show-TC5a {
    Section "TC5a - create manual_test_dropme, then try a WRONG drop confirmation"
    Write-Host @"
YOU TYPE:
  create a table called manual_test_dropme with columns id (integer, primary key)

Metadata answers (if asked):
  table_summary -> Disposable table used only to test the drop flow.
  table_grain   -> One row per test id.

CLICK: Confirm & Apply

YOU TYPE:
  drop the manual_test_dropme table

In the "Type 'manual_test_dropme' to confirm deletion" box, type something
WRONG, e.g.:  yes
EXPECTED: the "Confirm & Apply" button stays disabled - you physically
cannot click it. Do not proceed; just confirm this, then move to TC5b.
"@
}
function Verify-TC5a {
    Pause-ForUI
    Write-Host "Table must still exist, completely untouched:" -ForegroundColor DarkGray
    Show-SyncState -TableName "manual_test_dropme"
}

function Show-TC5b {
    Section "TC5b - drop manual_test_dropme with the CORRECT confirmation"
    Write-Host @"
Now clear the confirm box and type the correct table name exactly:
  manual_test_dropme
CLICK: Confirm & Apply
"@
}
function Verify-TC5b {
    Pause-ForUI
    Write-Host "Original table should be gone from all 3 systems:" -ForegroundColor DarkGray
    Show-SyncState -TableName "manual_test_dropme" -ExpectAbsent
    Write-Host ""
    Write-Host "-- A backup table should exist in Postgres instead --" -ForegroundColor DarkGray
    Invoke-Psql "SELECT tablename FROM pg_tables WHERE tablename LIKE '\_dropped\_backup\_manual\_test\_dropme\_%';"
}

# ══════════════════════════════════════════════════════════════
# TC6 - drop blocked: FK-referenced table
# ══════════════════════════════════════════════════════════════
function Show-TC6 {
    Section "TC6 - drop must be BLOCKED for an FK-referenced table (date_dim)"
    Write-Host @"
YOU TYPE:
  drop the date_dim table

Type 'date_dim' into the confirm box exactly, then:
CLICK: Confirm & Apply
EXPECTED: an error message like "Cannot drop 'date_dim' - referenced by: ...".
Nothing should actually be dropped.
"@
}
function Verify-TC6 {
    Pause-ForUI
    Write-Host "date_dim must still be fully intact:" -ForegroundColor DarkGray
    Invoke-Psql "SELECT count(*) AS date_dim_rows FROM date_dim;"
    Invoke-Psql "SELECT relname FROM pg_class WHERE relname='date_dim';"
    $node = Get-SchemaIndexNode -TableName "date_dim"
    Write-Host "(date_dim is one of the original 8 curated domains, not the 'analyst' domain, so Get-SchemaIndexNode above returns nothing by design - that's fine, this check is DB-only.)" -ForegroundColor DarkGray
}

# ══════════════════════════════════════════════════════════════
# TC7 - full Qdrant + PageIndex resync with REAL seeded data
# ══════════════════════════════════════════════════════════════
function Show-TC7 {
    Section "TC7 - end-to-end Qdrant anchor sync (needs real data first)"
    Write-Host @"
The Technical tab has no "insert data" intent, so to actually SEE Qdrant
get populated we seed a few rows directly via psql first - this is
bypassing the app on purpose, exactly like backend\_test_technical.py's
fixture setup does, never a substitute for testing the app itself.

YOU TYPE (turn 1, in the browser):
  create a table called manual_test_products with columns id (integer, primary key), category (varchar), notes (varchar)

Metadata answers (if asked):
  table_summary          -> Scratch table for Qdrant sync verification.
  table_grain            -> One row per test product.
  col_description:category -> Product category label.
  col_description:notes    -> Free-text notes field.

CLICK: Confirm & Apply

THEN, in THIS PowerShell window, run:
  Seed-TC7Data

YOU TYPE (turn 2, in the browser - this re-triggers the sync now that data exists):
  add a column to manual_test_products called priority that's an integer

CLICK: Confirm & Apply
"@
}
function Seed-TC7Data {
    Write-Host "Seeding fixture rows directly into manual_test_products (bypassing the app, on purpose)..." -ForegroundColor DarkGray
    Invoke-Psql "INSERT INTO manual_test_products (id, category, notes) VALUES (1,'Electronics','fast seller'), (2,'Books','slow seller'), (3,'Clothing','seasonal');"
}
function Verify-TC7 {
    Pause-ForUI
    Show-SyncState -TableName "manual_test_products" -ExpectQdrantAnchors
}

# ══════════════════════════════════════════════════════════════
# RUN ALL
# ══════════════════════════════════════════════════════════════
function Invoke-FullWalkthrough {
    Show-TC1;  Verify-TC1
    Show-TC2;  Verify-TC2
    Show-TC3;  Verify-TC3
    Show-TC4;  Verify-TC4
    Show-TC5a; Verify-TC5a
    Show-TC5b; Verify-TC5b
    Show-TC6;  Verify-TC6
    Show-TC7;  Verify-TC7
}

# ══════════════════════════════════════════════════════════════
# CLEANUP - all three systems
# ══════════════════════════════════════════════════════════════
$AllTestTables = @(
    "manual_test_orders", "manual_test_calc", "manual_test_dropme",
    "manual_test_revenue_by_year", "manual_test_products"
)

function Remove-OrphanedSchemaIndexNodes {
    <#
    DEFENSIVE cleanup only. Every table this suite drops through the UI
    (TC5b) is already removed from schema_index.json automatically by
    remove_from_schema_tree() - this function is only needed if a test
    was aborted mid-way and left a manual_test_* node behind (e.g. TC1
    was applied but you never got to a drop step).

    This edits schema_index.json directly, OUTSIDE the app, so the
    running backend's in-memory Track A cache will NOT see the change
    until the backend restarts or the app itself does another sync/remove
    call. A backup of the file is written first. This does NOT restart
    the backend for you - see the note printed at the end.
    #>
    if (-not (Test-Path $SchemaIndexPath)) { return }
    $backupPath = "$SchemaIndexPath.bak-$(Get-Date -Format yyyyMMddHHmmss)"
    Copy-Item $SchemaIndexPath $backupPath
    Write-Host "Backed up schema_index.json to $backupPath" -ForegroundColor DarkGray

    $data = Get-Content $SchemaIndexPath -Raw | ConvertFrom-Json
    $analystDomain = $data.tree.nodes | Where-Object { $_.node_id -eq "analyst" }
    if (-not $analystDomain) { return }

    $before = @($analystDomain.nodes).Count
    $analystDomain.nodes = @($analystDomain.nodes | Where-Object { $_.title -notlike "manual_test_*" })
    $after = @($analystDomain.nodes).Count

    if ($before -ne $after) {
        $data.PSObject.Properties.Remove("navigation_summary")
        $json = $data | ConvertTo-Json -Depth 20
        [System.IO.File]::WriteAllText($SchemaIndexPath, $json, [System.Text.UTF8Encoding]::new($false))
        Write-Host "Removed $($before - $after) orphaned manual_test_* node(s) from schema_index.json." -ForegroundColor Yellow
        Write-Host "NOTE: the running backend's cache won't reflect this until it restarts:" -ForegroundColor Yellow
        Write-Host "    docker compose restart backend" -ForegroundColor Yellow
    } else {
        Write-Host "No orphaned manual_test_* nodes found in schema_index.json." -ForegroundColor DarkGray
    }
}

function Remove-QdrantAnchorsForAllTestTables {
    foreach ($t in $AllTestTables) {
        $body = @{ filter = @{ must = @(@{ key = "target_table"; match = @{ value = $t } }) } } | ConvertTo-Json -Depth 6
        try {
            Invoke-RestMethod -Uri "$QdrantBase/collections/$QdrantCollection/points/delete" -Method Post -ContentType "application/json" -Body $body | Out-Null
            Write-Host "  deleted anchors for $t" -ForegroundColor DarkGray
        } catch {
            Write-Warning "  failed to delete anchors for ${t}: $_"
        }
    }
}

function Cleanup-ManualTests {
    Section "CLEANUP - Postgres"
    Write-Host "Dropping test views..." -ForegroundColor DarkGray
    Invoke-Psql "DROP VIEW IF EXISTS manual_test_revenue_by_year;"
    Write-Host "Dropping test tables..." -ForegroundColor DarkGray
    Invoke-Psql "DROP TABLE IF EXISTS manual_test_orders, manual_test_calc, manual_test_dropme, manual_test_products CASCADE;"
    Write-Host "Dropping backup tables from drop tests..." -ForegroundColor DarkGray
    $backupSql = @"
DO `$`$
DECLARE r RECORD;
BEGIN
  FOR r IN SELECT tablename FROM pg_tables WHERE tablename LIKE '\_dropped\_backup\_manual\_test\_%' LOOP
    EXECUTE 'DROP TABLE IF EXISTS ' || quote_ident(r.tablename) || ' CASCADE';
  END LOOP;
END
`$`$;
"@
    Invoke-Psql $backupSql

    Section "CLEANUP - Qdrant"
    Remove-QdrantAnchorsForAllTestTables

    Section "CLEANUP - PageIndex (schema_index.json)"
    Remove-OrphanedSchemaIndexNodes

    Section "VERIFY CLEANUP - all three systems should show nothing left"
    Write-Host "-- Postgres --" -ForegroundColor DarkGray
    Invoke-Psql "SELECT tablename FROM pg_tables WHERE tablename LIKE 'manual\_test\_%' OR tablename LIKE '\_dropped\_backup\_manual\_test\_%';"
    Invoke-Psql "SELECT viewname FROM pg_views WHERE viewname LIKE 'manual\_test\_%';"
    Write-Host "-- PageIndex --" -ForegroundColor DarkGray
    foreach ($t in $AllTestTables) {
        $n = Get-SchemaIndexNode -TableName $t
        if ($n) { Write-Host "  STILL PRESENT: $t" -ForegroundColor Red }
    }
    Write-Host "  (no 'STILL PRESENT' lines above = clean)" -ForegroundColor DarkGray
    Write-Host "-- Qdrant --" -ForegroundColor DarkGray
    foreach ($t in $AllTestTables) {
        $c = Get-QdrantAnchorCount -TableName $t
        Write-Host "  $t -> $c anchors"
    }
}

# ══════════════════════════════════════════════════════════════
if ($Cleanup) {
    Cleanup-ManualTests
} elseif ($Walkthrough) {
    Invoke-FullWalkthrough
    Write-Host ""
    Write-Host "Walkthrough complete. Run '.\TechnicalTab_ManualTest.ps1 -Cleanup' when done reviewing results." -ForegroundColor Cyan
} else {
    Write-Host "Dot-source this file to load the functions into your session:" -ForegroundColor Cyan
    Write-Host "    . .\TechnicalTab_ManualTest.ps1"
    Write-Host ""
    Write-Host "Per test case:  Show-TC1 / Verify-TC1, Show-TC2 / Verify-TC2, ... Show-TC7 / Verify-TC7"
    Write-Host "Or run with -Walkthrough for a guided end-to-end pass, or -Cleanup to tear everything down."
}
