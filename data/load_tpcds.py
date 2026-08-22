"""
TPC-DS Data Loader
==================
Run this DIRECTLY ON THE AZURE VM after SSH-ing in.

Steps:
  1. Generates TPC-DS SF=1 data using DuckDB (~1GB, ~6M rows in store_sales)
  2. Creates all 24 tables in PostgreSQL
  3. Loads all data

Usage:
  pip3 install duckdb psycopg2-binary --break-system-packages
  python3 load_tpcds.py

Environment variables required:
  POSTGRES_HOST, POSTGRES_PORT, POSTGRES_DB,
  POSTGRES_USER, POSTGRES_PASSWORD
"""

import os
import sys
import time
import duckdb
import psycopg2
from psycopg2.extensions import ISOLATION_LEVEL_AUTOCOMMIT

# ── CONFIGURATION ─────────────────────────────────────────────
SCALE_FACTOR = 1        # 1 = ~1GB data
POSTGRES_HOST = os.getenv("POSTGRES_HOST", "127.0.0.1")
POSTGRES_PORT = int(os.getenv("POSTGRES_PORT", "5432"))
POSTGRES_DB   = os.getenv("POSTGRES_DB", "tpcds")
POSTGRES_USER = os.getenv("POSTGRES_USER", "tpcds_user")
POSTGRES_PASS = os.getenv("POSTGRES_PASSWORD", "StrongPass123!")

ALL_TABLES = [
    "store_sales", "store_returns", "catalog_sales", "catalog_returns",
    "web_sales", "web_returns", "inventory", "customer", "customer_address",
    "customer_demographics", "date_dim", "time_dim", "item", "store",
    "warehouse", "ship_mode", "household_demographics", "web_page",
    "web_site", "catalog_page", "promotion", "reason", "income_band",
    "call_center"
]


def generate_tpcds_data():
    """Generate TPC-DS data in DuckDB memory"""
    print(f"\n{'='*60}")
    print(f"Generating TPC-DS SF={SCALE_FACTOR} data...")
    print(f"{'='*60}")

    con = duckdb.connect(":memory:")
    con.execute("INSTALL tpcds")
    con.execute("LOAD tpcds")

    start = time.time()
    con.execute(f"CALL dsdgen(sf={SCALE_FACTOR})")
    elapsed = time.time() - start

    print(f"✅ Data generated in {elapsed:.1f}s")

    # Show row counts
    for table in ALL_TABLES:
        try:
            count = con.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
            print(f"   {table:<30} {count:>12,} rows")
        except Exception:
            pass

    return con


def create_postgres_schema(pg_conn):
    """Create all TPC-DS tables in PostgreSQL"""
    print(f"\n{'='*60}")
    print("Creating PostgreSQL schema...")
    print(f"{'='*60}")

    schema_sql = """
    -- TPC-DS Schema for PostgreSQL

    CREATE TABLE IF NOT EXISTS call_center (
        cc_call_center_sk     BIGINT PRIMARY KEY,
        cc_call_center_id     CHAR(16),
        cc_rec_start_date     DATE,
        cc_rec_end_date       DATE,
        cc_closed_date_sk     BIGINT,
        cc_open_date_sk       BIGINT,
        cc_name               VARCHAR(50),
        cc_class              VARCHAR(50),
        cc_employees          INTEGER,
        cc_sq_ft              INTEGER,
        cc_hours              CHAR(20),
        cc_manager            VARCHAR(40),
        cc_mkt_id             INTEGER,
        cc_mkt_class          CHAR(50),
        cc_mkt_desc           VARCHAR(100),
        cc_market_manager     VARCHAR(40),
        cc_division           INTEGER,
        cc_division_name      VARCHAR(50),
        cc_company            INTEGER,
        cc_company_name       CHAR(50),
        cc_street_number      CHAR(10),
        cc_street_name        VARCHAR(60),
        cc_street_type        CHAR(15),
        cc_suite_number       CHAR(10),
        cc_city               VARCHAR(60),
        cc_county             VARCHAR(30),
        cc_state              CHAR(2),
        cc_zip                CHAR(10),
        cc_country            VARCHAR(20),
        cc_gmt_offset         DECIMAL(5,2),
        cc_tax_percentage     DECIMAL(5,2)
    );

    CREATE TABLE IF NOT EXISTS catalog_page (
        cp_catalog_page_sk    BIGINT PRIMARY KEY,
        cp_catalog_page_id    CHAR(16),
        cp_start_date_sk      BIGINT,
        cp_end_date_sk        BIGINT,
        cp_department         VARCHAR(50),
        cp_catalog_number     INTEGER,
        cp_catalog_page_number INTEGER,
        cp_description        VARCHAR(100),
        cp_type               VARCHAR(100)
    );

    CREATE TABLE IF NOT EXISTS customer_address (
        ca_address_sk         BIGINT PRIMARY KEY,
        ca_address_id         CHAR(16),
        ca_street_number      CHAR(10),
        ca_street_name        VARCHAR(60),
        ca_street_type        CHAR(15),
        ca_suite_number       CHAR(10),
        ca_city               VARCHAR(60),
        ca_county             VARCHAR(30),
        ca_state              CHAR(2),
        ca_zip                CHAR(10),
        ca_country            VARCHAR(20),
        ca_gmt_offset         DECIMAL(5,2),
        ca_location_type      CHAR(20)
    );

    CREATE TABLE IF NOT EXISTS customer_demographics (
        cd_demo_sk            BIGINT PRIMARY KEY,
        cd_gender             CHAR(1),
        cd_marital_status     CHAR(1),
        cd_education_status   CHAR(20),
        cd_purchase_estimate  INTEGER,
        cd_credit_rating      CHAR(10),
        cd_dep_count          INTEGER,
        cd_dep_employed_count INTEGER,
        cd_dep_college_count  INTEGER
    );

    CREATE TABLE IF NOT EXISTS date_dim (
        d_date_sk             BIGINT PRIMARY KEY,
        d_date_id             CHAR(16),
        d_date                DATE,
        d_month_seq           INTEGER,
        d_week_seq            INTEGER,
        d_quarter_seq         INTEGER,
        d_year                INTEGER,
        d_dow                 INTEGER,
        d_moy                 INTEGER,
        d_dom                 INTEGER,
        d_qoy                 INTEGER,
        d_fy_year             INTEGER,
        d_fy_quarter_seq      INTEGER,
        d_fy_week_seq         INTEGER,
        d_day_name            CHAR(9),
        d_quarter_name        CHAR(6),
        d_holiday             CHAR(1),
        d_weekend             CHAR(1),
        d_following_holiday   CHAR(1),
        d_first_dom           INTEGER,
        d_last_dom            INTEGER,
        d_same_day_ly         INTEGER,
        d_same_day_lq         INTEGER,
        d_current_day         CHAR(1),
        d_current_week        CHAR(1),
        d_current_month       CHAR(1),
        d_current_quarter     CHAR(1),
        d_current_year        CHAR(1)
    );

    CREATE TABLE IF NOT EXISTS warehouse (
        w_warehouse_sk        BIGINT PRIMARY KEY,
        w_warehouse_id        CHAR(16),
        w_warehouse_name      VARCHAR(20),
        w_warehouse_sq_ft     INTEGER,
        w_street_number       CHAR(10),
        w_street_name         VARCHAR(60),
        w_street_type         CHAR(15),
        w_suite_number        CHAR(10),
        w_city                VARCHAR(60),
        w_county              VARCHAR(30),
        w_state               CHAR(2),
        w_zip                 CHAR(10),
        w_country             VARCHAR(20),
        w_gmt_offset          DECIMAL(5,2)
    );

    CREATE TABLE IF NOT EXISTS ship_mode (
        sm_ship_mode_sk       BIGINT PRIMARY KEY,
        sm_ship_mode_id       CHAR(16),
        sm_type               CHAR(30),
        sm_code               CHAR(10),
        sm_carrier            CHAR(20),
        sm_contract           CHAR(20)
    );

    CREATE TABLE IF NOT EXISTS time_dim (
        t_time_sk             BIGINT PRIMARY KEY,
        t_time_id             CHAR(16),
        t_time                INTEGER,
        t_hour                INTEGER,
        t_minute              INTEGER,
        t_second              INTEGER,
        t_am_pm               CHAR(2),
        t_shift               CHAR(20),
        t_sub_shift           CHAR(20),
        t_meal_time           CHAR(20)
    );

    CREATE TABLE IF NOT EXISTS reason (
        r_reason_sk           BIGINT PRIMARY KEY,
        r_reason_id           CHAR(16),
        r_reason_desc         CHAR(100)
    );

    CREATE TABLE IF NOT EXISTS income_band (
        ib_income_band_sk     BIGINT PRIMARY KEY,
        ib_lower_bound        INTEGER,
        ib_upper_bound        INTEGER
    );

    CREATE TABLE IF NOT EXISTS item (
        i_item_sk             BIGINT PRIMARY KEY,
        i_item_id             CHAR(16),
        i_rec_start_date      DATE,
        i_rec_end_date        DATE,
        i_item_desc           VARCHAR(200),
        i_current_price       DECIMAL(7,2),
        i_wholesale_cost      DECIMAL(7,2),
        i_brand_id            INTEGER,
        i_brand               CHAR(50),
        i_class_id            INTEGER,
        i_class               CHAR(50),
        i_category_id         INTEGER,
        i_category            CHAR(50),
        i_manufact_id         INTEGER,
        i_manufact            CHAR(50),
        i_size                CHAR(20),
        i_formulation         CHAR(20),
        i_color               CHAR(20),
        i_units               CHAR(10),
        i_container           CHAR(10),
        i_manager_id          INTEGER,
        i_product_name        CHAR(50)
    );

    CREATE TABLE IF NOT EXISTS store (
        s_store_sk            BIGINT PRIMARY KEY,
        s_store_id            CHAR(16),
        s_rec_start_date      DATE,
        s_rec_end_date        DATE,
        s_closed_date_sk      BIGINT,
        s_store_name          VARCHAR(50),
        s_number_employees    INTEGER,
        s_floor_space         INTEGER,
        s_hours               CHAR(20),
        s_manager             VARCHAR(40),
        s_market_id           INTEGER,
        s_geography_class     VARCHAR(100),
        s_market_desc         VARCHAR(100),
        s_market_manager      VARCHAR(40),
        s_division_id         INTEGER,
        s_division_name       VARCHAR(50),
        s_company_id          INTEGER,
        s_company_name        VARCHAR(50),
        s_street_number       VARCHAR(10),
        s_street_name         VARCHAR(60),
        s_street_type         CHAR(15),
        s_suite_number        CHAR(10),
        s_city                VARCHAR(60),
        s_county              VARCHAR(30),
        s_state               CHAR(2),
        s_zip                 CHAR(10),
        s_country             VARCHAR(20),
        s_gmt_offset          DECIMAL(5,2),
        s_tax_precentage      DECIMAL(5,2)
    );

    CREATE TABLE IF NOT EXISTS household_demographics (
        hd_demo_sk            BIGINT PRIMARY KEY,
        hd_income_band_sk     BIGINT,
        hd_buy_potential      CHAR(15),
        hd_dep_count          INTEGER,
        hd_vehicle_count      INTEGER
    );

    CREATE TABLE IF NOT EXISTS web_page (
        wp_web_page_sk        BIGINT PRIMARY KEY,
        wp_web_page_id        CHAR(16),
        wp_rec_start_date     DATE,
        wp_rec_end_date       DATE,
        wp_creation_date_sk   BIGINT,
        wp_access_date_sk     BIGINT,
        wp_autogen_flag       CHAR(1),
        wp_customer_sk        BIGINT,
        wp_url                VARCHAR(100),
        wp_type               CHAR(50),
        wp_char_count         INTEGER,
        wp_link_count         INTEGER,
        wp_image_count        INTEGER,
        wp_max_ad_count       INTEGER
    );

    CREATE TABLE IF NOT EXISTS promotion (
        p_promo_sk            BIGINT PRIMARY KEY,
        p_promo_id            CHAR(16),
        p_start_date_sk       BIGINT,
        p_end_date_sk         BIGINT,
        p_item_sk             BIGINT,
        p_cost                DECIMAL(15,2),
        p_response_target     INTEGER,
        p_promo_name          CHAR(50),
        p_channel_dmail       CHAR(1),
        p_channel_email       CHAR(1),
        p_channel_catalog     CHAR(1),
        p_channel_tv          CHAR(1),
        p_channel_radio       CHAR(1),
        p_channel_press       CHAR(1),
        p_channel_event       CHAR(1),
        p_channel_demo        CHAR(1),
        p_channel_details     VARCHAR(100),
        p_purpose             CHAR(15),
        p_discount_active     CHAR(1)
    );

    CREATE TABLE IF NOT EXISTS catalog_sales (
        cs_sold_date_sk       BIGINT,
        cs_sold_time_sk       BIGINT,
        cs_ship_date_sk       BIGINT,
        cs_bill_customer_sk   BIGINT,
        cs_bill_cdemo_sk      BIGINT,
        cs_bill_hdemo_sk      BIGINT,
        cs_bill_addr_sk       BIGINT,
        cs_ship_customer_sk   BIGINT,
        cs_ship_cdemo_sk      BIGINT,
        cs_ship_hdemo_sk      BIGINT,
        cs_ship_addr_sk       BIGINT,
        cs_call_center_sk     BIGINT,
        cs_catalog_page_sk    BIGINT,
        cs_ship_mode_sk       BIGINT,
        cs_warehouse_sk       BIGINT,
        cs_item_sk            BIGINT NOT NULL,
        cs_promo_sk           BIGINT,
        cs_order_number       BIGINT NOT NULL,
        cs_quantity           INTEGER,
        cs_wholesale_cost     DECIMAL(7,2),
        cs_list_price         DECIMAL(7,2),
        cs_sales_price        DECIMAL(7,2),
        cs_ext_discount_amt   DECIMAL(7,2),
        cs_ext_sales_price    DECIMAL(7,2),
        cs_ext_wholesale_cost DECIMAL(7,2),
        cs_ext_list_price     DECIMAL(7,2),
        cs_ext_tax            DECIMAL(7,2),
        cs_coupon_amt         DECIMAL(7,2),
        cs_ext_ship_cost      DECIMAL(7,2),
        cs_net_paid           DECIMAL(7,2),
        cs_net_paid_inc_tax   DECIMAL(7,2),
        cs_net_paid_inc_ship  DECIMAL(7,2),
        cs_net_paid_inc_ship_tax DECIMAL(7,2),
        cs_net_profit         DECIMAL(7,2),
        PRIMARY KEY (cs_item_sk, cs_order_number)
    );

    CREATE TABLE IF NOT EXISTS catalog_returns (
        cr_returned_date_sk       BIGINT,
        cr_returned_time_sk       BIGINT,
        cr_item_sk                BIGINT NOT NULL,
        cr_refunded_customer_sk   BIGINT,
        cr_refunded_cdemo_sk      BIGINT,
        cr_refunded_hdemo_sk      BIGINT,
        cr_refunded_addr_sk       BIGINT,
        cr_returning_customer_sk  BIGINT,
        cr_returning_cdemo_sk     BIGINT,
        cr_returning_hdemo_sk     BIGINT,
        cr_returning_addr_sk      BIGINT,
        cr_call_center_sk         BIGINT,
        cr_catalog_page_sk        BIGINT,
        cr_ship_mode_sk           BIGINT,
        cr_warehouse_sk           BIGINT,
        cr_reason_sk              BIGINT,
        cr_order_number           BIGINT NOT NULL,
        cr_return_quantity        INTEGER,
        cr_return_amount          DECIMAL(7,2),
        cr_return_tax             DECIMAL(7,2),
        cr_return_amt_inc_tax     DECIMAL(7,2),
        cr_fee                    DECIMAL(7,2),
        cr_return_ship_cost       DECIMAL(7,2),
        cr_refunded_cash          DECIMAL(7,2),
        cr_reversed_charge        DECIMAL(7,2),
        cr_store_credit           DECIMAL(7,2),
        cr_net_loss               DECIMAL(7,2),
        PRIMARY KEY (cr_item_sk, cr_order_number)
    );

    CREATE TABLE IF NOT EXISTS inventory (
        inv_date_sk            BIGINT NOT NULL,
        inv_item_sk            BIGINT NOT NULL,
        inv_warehouse_sk       BIGINT NOT NULL,
        inv_quantity_on_hand   INTEGER,
        PRIMARY KEY (inv_date_sk, inv_item_sk, inv_warehouse_sk)
    );

    CREATE TABLE IF NOT EXISTS store_sales (
        ss_sold_date_sk       BIGINT,
        ss_sold_time_sk       BIGINT,
        ss_item_sk            BIGINT NOT NULL,
        ss_customer_sk        BIGINT,
        ss_cdemo_sk           BIGINT,
        ss_hdemo_sk           BIGINT,
        ss_addr_sk            BIGINT,
        ss_store_sk           BIGINT,
        ss_promo_sk           BIGINT,
        ss_ticket_number      BIGINT NOT NULL,
        ss_quantity           INTEGER,
        ss_wholesale_cost     DECIMAL(7,2),
        ss_list_price         DECIMAL(7,2),
        ss_sales_price        DECIMAL(7,2),
        ss_ext_discount_amt   DECIMAL(7,2),
        ss_ext_sales_price    DECIMAL(7,2),
        ss_ext_wholesale_cost DECIMAL(7,2),
        ss_ext_list_price     DECIMAL(7,2),
        ss_ext_tax            DECIMAL(7,2),
        ss_coupon_amt         DECIMAL(7,2),
        ss_net_paid           DECIMAL(7,2),
        ss_net_paid_inc_tax   DECIMAL(7,2),
        ss_net_profit         DECIMAL(7,2),
        PRIMARY KEY (ss_item_sk, ss_ticket_number)
    );

    CREATE TABLE IF NOT EXISTS store_returns (
        sr_returned_date_sk   BIGINT,
        sr_return_time_sk     BIGINT,
        sr_item_sk            BIGINT NOT NULL,
        sr_customer_sk        BIGINT,
        sr_cdemo_sk           BIGINT,
        sr_hdemo_sk           BIGINT,
        sr_addr_sk            BIGINT,
        sr_store_sk           BIGINT,
        sr_reason_sk          BIGINT,
        sr_ticket_number      BIGINT NOT NULL,
        sr_return_quantity    INTEGER,
        sr_return_amt         DECIMAL(7,2),
        sr_return_tax         DECIMAL(7,2),
        sr_return_amt_inc_tax DECIMAL(7,2),
        sr_fee                DECIMAL(7,2),
        sr_return_ship_cost   DECIMAL(7,2),
        sr_refunded_cash      DECIMAL(7,2),
        sr_reversed_charge    DECIMAL(7,2),
        sr_store_credit       DECIMAL(7,2),
        sr_net_loss           DECIMAL(7,2),
        PRIMARY KEY (sr_item_sk, sr_ticket_number)
    );

    CREATE TABLE IF NOT EXISTS web_sales (
        ws_sold_date_sk       BIGINT,
        ws_sold_time_sk       BIGINT,
        ws_ship_date_sk       BIGINT,
        ws_item_sk            BIGINT NOT NULL,
        ws_bill_customer_sk   BIGINT,
        ws_bill_cdemo_sk      BIGINT,
        ws_bill_hdemo_sk      BIGINT,
        ws_bill_addr_sk       BIGINT,
        ws_ship_customer_sk   BIGINT,
        ws_ship_cdemo_sk      BIGINT,
        ws_ship_hdemo_sk      BIGINT,
        ws_ship_addr_sk       BIGINT,
        ws_web_page_sk        BIGINT,
        ws_web_site_sk        BIGINT,
        ws_ship_mode_sk       BIGINT,
        ws_warehouse_sk       BIGINT,
        ws_promo_sk           BIGINT,
        ws_order_number       BIGINT NOT NULL,
        ws_quantity           INTEGER,
        ws_wholesale_cost     DECIMAL(7,2),
        ws_list_price         DECIMAL(7,2),
        ws_sales_price        DECIMAL(7,2),
        ws_ext_discount_amt   DECIMAL(7,2),
        ws_ext_sales_price    DECIMAL(7,2),
        ws_ext_wholesale_cost DECIMAL(7,2),
        ws_ext_list_price     DECIMAL(7,2),
        ws_ext_tax            DECIMAL(7,2),
        ws_coupon_amt         DECIMAL(7,2),
        ws_ext_ship_cost      DECIMAL(7,2),
        ws_net_paid           DECIMAL(7,2),
        ws_net_paid_inc_tax   DECIMAL(7,2),
        ws_net_paid_inc_ship  DECIMAL(7,2),
        ws_net_paid_inc_ship_tax DECIMAL(7,2),
        ws_net_profit         DECIMAL(7,2),
        PRIMARY KEY (ws_item_sk, ws_order_number)
    );

    CREATE TABLE IF NOT EXISTS web_returns (
        wr_returned_date_sk      BIGINT,
        wr_returned_time_sk      BIGINT,
        wr_item_sk               BIGINT NOT NULL,
        wr_refunded_customer_sk  BIGINT,
        wr_refunded_cdemo_sk     BIGINT,
        wr_refunded_hdemo_sk     BIGINT,
        wr_refunded_addr_sk      BIGINT,
        wr_returning_customer_sk BIGINT,
        wr_returning_cdemo_sk    BIGINT,
        wr_returning_hdemo_sk    BIGINT,
        wr_returning_addr_sk     BIGINT,
        wr_web_page_sk           BIGINT,
        wr_reason_sk             BIGINT,
        wr_order_number          BIGINT NOT NULL,
        wr_return_quantity       INTEGER,
        wr_return_amount         DECIMAL(7,2),
        wr_return_tax            DECIMAL(7,2),
        wr_return_amt_inc_tax    DECIMAL(7,2),
        wr_fee                   DECIMAL(7,2),
        wr_return_ship_cost      DECIMAL(7,2),
        wr_refunded_cash         DECIMAL(7,2),
        wr_reversed_charge       DECIMAL(7,2),
        wr_store_credit          DECIMAL(7,2),
        wr_net_loss              DECIMAL(7,2),
        PRIMARY KEY (wr_item_sk, wr_order_number)
    );

    CREATE TABLE IF NOT EXISTS customer (
        c_customer_sk         BIGINT PRIMARY KEY,
        c_customer_id         CHAR(16),
        c_current_cdemo_sk    BIGINT,
        c_current_hdemo_sk    BIGINT,
        c_current_addr_sk     BIGINT,
        c_first_shipto_date_sk BIGINT,
        c_first_sales_date_sk BIGINT,
        c_salutation          CHAR(10),
        c_first_name          CHAR(20),
        c_last_name           CHAR(30),
        c_preferred_cust_flag CHAR(1),
        c_birth_day           INTEGER,
        c_birth_month         INTEGER,
        c_birth_year          INTEGER,
        c_birth_country       VARCHAR(20),
        c_login               CHAR(13),
        c_email_address       CHAR(50),
        c_last_review_date    CHAR(10)
    );

    CREATE TABLE IF NOT EXISTS web_site (
        web_site_sk           BIGINT PRIMARY KEY,
        web_site_id           CHAR(16),
        web_rec_start_date    DATE,
        web_rec_end_date      DATE,
        web_name              VARCHAR(50),
        web_open_date_sk      BIGINT,
        web_close_date_sk     BIGINT,
        web_class             VARCHAR(50),
        web_manager           VARCHAR(40),
        web_mkt_id            INTEGER,
        web_mkt_class         VARCHAR(50),
        web_mkt_desc          VARCHAR(100),
        web_market_manager    VARCHAR(40),
        web_company_id        INTEGER,
        web_company_name      CHAR(50),
        web_street_number     CHAR(10),
        web_street_name       VARCHAR(60),
        web_street_type       CHAR(15),
        web_suite_number      CHAR(10),
        web_city              VARCHAR(60),
        web_county            VARCHAR(30),
        web_state             CHAR(2),
        web_zip               CHAR(10),
        web_country           VARCHAR(20),
        web_gmt_offset        DECIMAL(5,2),
        web_tax_percentage    DECIMAL(5,2)
    );

    -- Schema index table for page index storage
    CREATE TABLE IF NOT EXISTS schema_index (
        id                    VARCHAR(50) PRIMARY KEY,
        schema_version        VARCHAR(20),
        schema_data           JSONB NOT NULL,
        updated_at            TIMESTAMP DEFAULT NOW()
    );
    """

    with pg_conn.cursor() as cur:
        cur.execute(schema_sql)
    pg_conn.commit()
    print("✅ Schema created")


def load_table(duck_con, pg_conn, table_name):
    """Load one table from DuckDB into PostgreSQL"""
    try:
        # Get data from DuckDB as list of tuples
        rows = duck_con.execute(f"SELECT * FROM {table_name}").fetchall()
        if not rows:
            print(f"   {table_name:<30} 0 rows (skipping)")
            return 0

        # Get column count
        col_count = len(rows[0])
        placeholders = ",".join(["%s"] * col_count)

        with pg_conn.cursor() as cur:
            # Truncate first to allow re-runs
            cur.execute(f"TRUNCATE TABLE {table_name} CASCADE")

            # Batch insert for performance
            batch_size = 10000
            for i in range(0, len(rows), batch_size):
                batch = rows[i:i + batch_size]
                cur.executemany(
                    f"INSERT INTO {table_name} VALUES ({placeholders})",
                    batch
                )

        pg_conn.commit()
        print(f"   {table_name:<30} {len(rows):>12,} rows ✅")
        return len(rows)

    except Exception as e:
        pg_conn.rollback()
        print(f"   {table_name:<30} ERROR: {e}")
        return 0


def main():
    print("\n" + "=" * 60)
    print("TPC-DS Data Loader — SF=1 → PostgreSQL")
    print("=" * 60)

    # ── STEP 1: Generate TPC-DS data in DuckDB ───────────────
    duck_con = generate_tpcds_data()

    # ── STEP 2: Connect to PostgreSQL ────────────────────────
    print(f"\nConnecting to PostgreSQL at {POSTGRES_HOST}:{POSTGRES_PORT}...")
    pg_conn = psycopg2.connect(
        host=POSTGRES_HOST,
        port=POSTGRES_PORT,
        dbname=POSTGRES_DB,
        user=POSTGRES_USER,
        password=POSTGRES_PASS
    )
    print("✅ Connected")

    # ── STEP 3: Create schema ─────────────────────────────────
    create_postgres_schema(pg_conn)

    # ── STEP 4: Load all tables ───────────────────────────────
    print(f"\n{'='*60}")
    print("Loading data into PostgreSQL...")
    print(f"{'='*60}")

    # Load dimension tables first (no FK dependencies)
    dimension_tables = [
        "date_dim", "time_dim", "income_band", "reason",
        "ship_mode", "warehouse", "call_center", "catalog_page",
        "web_page", "customer_address", "customer_demographics",
        "household_demographics", "item", "store", "promotion",
        "web_site", "customer"
    ]

    # Load fact tables after dimensions
    fact_tables = [
        "store_sales", "store_returns",
        "catalog_sales", "catalog_returns",
        "web_sales", "web_returns",
        "inventory"
    ]

    total_rows = 0
    start = time.time()

    for table in dimension_tables + fact_tables:
        rows = load_table(duck_con, pg_conn, table)
        total_rows += rows

    elapsed = time.time() - start

    print(f"\n{'='*60}")
    print(f"✅ Data loading complete")
    print(f"   Total rows: {total_rows:,}")
    print(f"   Total time: {elapsed:.1f}s")
    print(f"{'='*60}")
    print("\nNext: Run generate_page_index.py")

    pg_conn.close()
    duck_con.close()


if __name__ == "__main__":
    main()
