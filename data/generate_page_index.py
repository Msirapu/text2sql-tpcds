"""
Generate TPC-DS PageIndex Tree
================================
Builds a hierarchical tree index of the TPC-DS schema,
inspired by VectifyAI PageIndex's two-phase approach:

Phase 1 (this script) — INDEXING:
  Build a tree where:
    - Root = entire TPC-DS schema
    - Level 1 nodes = business domains (Store Channel, Product, Time, etc.)
    - Level 2 nodes = individual tables with full schema

Phase 2 (track_a.py) — RETRIEVAL per query:
  Step 1: LLM sees ONLY node titles + summaries (~500 tokens)
          → picks relevant node_ids
  Step 2: Fetch ONLY those nodes' full schemas
          → sends ~1,500 tokens to SQL generator

This scales to any number of tables because the LLM
navigates the tree structure, not the full schema.

Output: data/tpcds_page_index.json
"""

import json
import os

TREE = {
    "node_id": "root",
    "title": "TPC-DS Retail Analytics Schema",
    "summary": (
        "Multi-channel retail analytics benchmark. "
        "Three sales channels: store (physical), catalog (mail/phone), web (online). "
        "Use this schema to answer questions about sales revenue, returns, "
        "customer behavior, product performance, and inventory."
    ),
    "nodes": [

        # ── DOMAIN 1: Store Channel ──────────────────────────────────
        {
            "node_id": "01",
            "title": "Store Channel (Physical Retail)",
            "summary": (
                "All in-store sales and return transactions. "
                "Use for: store revenue, store transaction counts, in-store returns, "
                "store-level performance, physical retail analysis. "
                "Revenue metric: ss_net_paid. "
                "DO NOT use for catalog or web questions."
            ),
            "nodes": [
                {
                    "node_id": "01.01",
                    "title": "store_sales",
                    "summary": "FACT table. One row per line item per store transaction. Primary revenue table for store channel.",
                    "grain": "One row per line item per store ticket (transaction)",
                    "grain_warning": "COUNT(DISTINCT ss_ticket_number) for transaction count, not COUNT(*)",
                    "columns": {
                        "ss_sold_date_sk": {"type": "BIGINT", "key": "FK→date_dim.d_date_sk", "description": "Sale date"},
                        "ss_sold_time_sk": {"type": "BIGINT", "key": "FK→time_dim.t_time_sk", "description": "Sale time"},
                        "ss_item_sk": {"type": "BIGINT", "key": "PK+FK→item.i_item_sk", "description": "Item sold"},
                        "ss_customer_sk": {"type": "BIGINT", "key": "FK→customer.c_customer_sk", "description": "Customer (nullable)"},
                        "ss_cdemo_sk": {"type": "BIGINT", "key": "FK→customer_demographics.cd_demo_sk", "description": "Customer demographics"},
                        "ss_hdemo_sk": {"type": "BIGINT", "key": "FK→household_demographics.hd_demo_sk", "description": "Household demographics"},
                        "ss_addr_sk": {"type": "BIGINT", "key": "FK→customer_address.ca_address_sk", "description": "Customer address"},
                        "ss_store_sk": {"type": "BIGINT", "key": "FK→store.s_store_sk", "description": "Store location"},
                        "ss_promo_sk": {"type": "BIGINT", "key": "FK→promotion.p_promo_sk", "description": "Promotion applied"},
                        "ss_ticket_number": {"type": "BIGINT", "key": "PK", "description": "Transaction ticket number — use DISTINCT for transaction count"},
                        "ss_quantity": {"type": "INTEGER", "key": "MEASURE", "description": "Units sold"},
                        "ss_list_price": {"type": "DECIMAL(7,2)", "key": "MEASURE", "description": "List price before discounts"},
                        "ss_sales_price": {"type": "DECIMAL(7,2)", "key": "MEASURE", "description": "Actual sale price after discounts"},
                        "ss_ext_discount_amt": {"type": "DECIMAL(7,2)", "key": "MEASURE", "description": "Total discount amount"},
                        "ss_ext_sales_price": {"type": "DECIMAL(7,2)", "key": "MEASURE", "description": "Extended sales price (price × quantity)"},
                        "ss_net_paid": {"type": "DECIMAL(7,2)", "key": "REVENUE_MEASURE", "description": "PRIMARY STORE REVENUE METRIC — net amount paid"},
                        "ss_net_paid_inc_tax": {"type": "DECIMAL(7,2)", "key": "MEASURE", "description": "Net paid including tax"},
                        "ss_net_profit": {"type": "DECIMAL(7,2)", "key": "MEASURE", "description": "Net profit (can be negative)"}
                    },
                    "relationships": {
                        "date_dim": "ss_sold_date_sk = d_date_sk",
                        "item": "ss_item_sk = i_item_sk",
                        "store": "ss_store_sk = s_store_sk",
                        "customer": "ss_customer_sk = c_customer_sk",
                        "store_returns": "ss_item_sk = sr_item_sk AND ss_ticket_number = sr_ticket_number",
                        "customer_demographics": "ss_cdemo_sk = cd_demo_sk",
                        "household_demographics": "ss_hdemo_sk = hd_demo_sk",
                        "customer_address": "ss_addr_sk = ca_address_sk",
                        "promotion": "ss_promo_sk = p_promo_sk"
                    }
                },
                {
                    "node_id": "01.02",
                    "title": "store_returns",
                    "summary": "Returns and refunds against store channel sales. Contains return quantity, return amount, and net loss per returned line item.",
                    "grain": "One row per returned line item",
                    "columns": {
                        "sr_returned_date_sk": {"type": "BIGINT", "key": "FK→date_dim.d_date_sk", "description": "Return date"},
                        "sr_item_sk": {"type": "BIGINT", "key": "PK+FK→item.i_item_sk", "description": "Returned item"},
                        "sr_customer_sk": {"type": "BIGINT", "key": "FK→customer.c_customer_sk", "description": "Customer"},
                        "sr_store_sk": {"type": "BIGINT", "key": "FK→store.s_store_sk", "description": "Store"},
                        "sr_ticket_number": {"type": "BIGINT", "key": "PK", "description": "Original ticket number — join key to store_sales"},
                        "sr_return_quantity": {"type": "INTEGER", "key": "MEASURE", "description": "Units returned"},
                        "sr_return_amt": {"type": "DECIMAL(7,2)", "key": "MEASURE", "description": "Return amount"},
                        "sr_net_loss": {"type": "DECIMAL(7,2)", "key": "MEASURE", "description": "Net loss from return"}
                    },
                    "relationships": {
                        "date_dim": "sr_returned_date_sk = d_date_sk",
                        "store_sales": "sr_item_sk = ss_item_sk AND sr_ticket_number = ss_ticket_number",
                        "item": "sr_item_sk = i_item_sk",
                        "store": "sr_store_sk = s_store_sk"
                    }
                },
                {
                    "node_id": "01.03",
                    "title": "store",
                    "summary": "SELECT THIS NODE for: store state, store city, store location, revenue per store, store-level geographic analysis. Join: store_sales.ss_store_sk = s_store_sk. Use s_state not ss_store_sk in SELECT.",
                    "columns": {
                        "s_store_sk": {"type": "BIGINT", "key": "PK", "description": "Surrogate key"},
                        "s_store_id": {"type": "CHAR(16)", "key": "NATURAL_KEY", "description": "Natural store ID"},
                        "s_store_name": {"type": "VARCHAR(50)", "key": "ATTRIBUTE", "description": "Store name"},
                        "s_city": {"type": "VARCHAR(60)", "key": "FILTER", "description": "City"},
                        "s_state": {"type": "CHAR(2)", "key": "FILTER", "description": "State abbreviation (e.g. CA, TX)"},
                        "s_country": {"type": "VARCHAR(20)", "key": "FILTER", "description": "Country"},
                        "s_market_id": {"type": "INTEGER", "key": "FILTER", "description": "Market grouping ID"},
                        "s_number_employees": {"type": "INTEGER", "key": "ATTRIBUTE", "description": "Employee count"}
                    },
                    "relationships": {}
                }
            ]
        },

        # ── DOMAIN 2: Catalog Channel ────────────────────────────────
        {
            "node_id": "02",
            "title": "Catalog Channel (Mail/Phone Orders)",
            "summary": (
                "Catalog sales and returns — mail order and phone orders. "
                "Use for: catalog revenue, catalog order counts, catalog returns. "
                "Revenue metric: cs_net_paid. "
                "DO NOT use for store or web questions."
            ),
            "nodes": [
                {
                    "node_id": "02.01",
                    "title": "catalog_sales",
                    "summary": "FACT table. One row per catalog order line item. Primary revenue table for catalog channel.",
                    "grain": "One row per line item per catalog order",
                    "columns": {
                        "cs_sold_date_sk": {"type": "BIGINT", "key": "FK→date_dim.d_date_sk", "description": "Sale date"},
                        "cs_item_sk": {"type": "BIGINT", "key": "PK+FK→item.i_item_sk", "description": "Item ordered"},
                        "cs_bill_customer_sk": {"type": "BIGINT", "key": "FK→customer.c_customer_sk", "description": "Billing customer"},
                        "cs_ship_customer_sk": {"type": "BIGINT", "key": "FK→customer.c_customer_sk", "description": "Shipping customer"},
                        "cs_call_center_sk": {"type": "BIGINT", "key": "FK→call_center.cc_call_center_sk", "description": "Call center"},
                        "cs_catalog_page_sk": {"type": "BIGINT", "key": "FK→catalog_page.cp_catalog_page_sk", "description": "Catalog page"},
                        "cs_ship_mode_sk": {"type": "BIGINT", "key": "FK→ship_mode.sm_ship_mode_sk", "description": "Shipping method"},
                        "cs_warehouse_sk": {"type": "BIGINT", "key": "FK→warehouse.w_warehouse_sk", "description": "Fulfillment warehouse"},
                        "cs_order_number": {"type": "BIGINT", "key": "PK", "description": "Catalog order number"},
                        "cs_quantity": {"type": "INTEGER", "key": "MEASURE", "description": "Units ordered"},
                        "cs_net_paid": {"type": "DECIMAL(7,2)", "key": "REVENUE_MEASURE", "description": "PRIMARY CATALOG REVENUE METRIC"},
                        "cs_net_profit": {"type": "DECIMAL(7,2)", "key": "MEASURE", "description": "Net profit"}
                    },
                    "relationships": {
                        "date_dim": "cs_sold_date_sk = d_date_sk",
                        "item": "cs_item_sk = i_item_sk",
                        "catalog_returns": "cs_item_sk = cr_item_sk AND cs_order_number = cr_order_number"
                    }
                },
                {
                    "node_id": "02.02",
                    "title": "catalog_returns",
                    "summary": "FACT table. Catalog channel returns. Join with catalog_sales for net revenue.",
                    "grain": "One row per returned catalog line item",
                    "columns": {
                        "cr_returned_date_sk": {"type": "BIGINT", "key": "FK→date_dim.d_date_sk", "description": "Return date"},
                        "cr_item_sk": {"type": "BIGINT", "key": "PK+FK→item.i_item_sk", "description": "Returned item"},
                        "cr_order_number": {"type": "BIGINT", "key": "PK", "description": "Original order number"},
                        "cr_return_quantity": {"type": "INTEGER", "key": "MEASURE", "description": "Units returned"},
                        "cr_return_amount": {"type": "DECIMAL(7,2)", "key": "MEASURE", "description": "Return amount"},
                        "cr_net_loss": {"type": "DECIMAL(7,2)", "key": "MEASURE", "description": "Net loss"}
                    },
                    "relationships": {
                        "date_dim": "cr_returned_date_sk = d_date_sk",
                        "catalog_sales": "cr_item_sk = cs_item_sk AND cr_order_number = cs_order_number",
                        "item": "cr_item_sk = i_item_sk"
                    }
                }
            ]
        },

        # ── DOMAIN 3: Web Channel ────────────────────────────────────
        {
            "node_id": "03",
            "title": "Web Channel (Online Sales)",
            "summary": (
                "Web/online sales and returns. "
                "Use for: web revenue, online order counts, web returns, e-commerce analysis. "
                "Revenue metric: ws_net_paid. "
                "DO NOT use for store or catalog questions."
            ),
            "nodes": [
                {
                    "node_id": "03.01",
                    "title": "web_sales",
                    "summary": "FACT table. One row per web order line item. Primary revenue table for web/online channel.",
                    "grain": "One row per line item per web order",
                    "columns": {
                        "ws_sold_date_sk": {"type": "BIGINT", "key": "FK→date_dim.d_date_sk", "description": "Sale date"},
                        "ws_item_sk": {"type": "BIGINT", "key": "PK+FK→item.i_item_sk", "description": "Item ordered"},
                        "ws_bill_customer_sk": {"type": "BIGINT", "key": "FK→customer.c_customer_sk", "description": "Billing customer"},
                        "ws_web_page_sk": {"type": "BIGINT", "key": "FK→web_page.wp_web_page_sk", "description": "Web page"},
                        "ws_web_site_sk": {"type": "BIGINT", "key": "FK→web_site.web_site_sk", "description": "Web site"},
                        "ws_order_number": {"type": "BIGINT", "key": "PK", "description": "Web order number"},
                        "ws_quantity": {"type": "INTEGER", "key": "MEASURE", "description": "Units ordered"},
                        "ws_net_paid": {"type": "DECIMAL(7,2)", "key": "REVENUE_MEASURE", "description": "PRIMARY WEB REVENUE METRIC"},
                        "ws_net_profit": {"type": "DECIMAL(7,2)", "key": "MEASURE", "description": "Net profit"}
                    },
                    "relationships": {
                        "date_dim": "ws_sold_date_sk = d_date_sk",
                        "item": "ws_item_sk = i_item_sk",
                        "web_returns": "ws_item_sk = wr_item_sk AND ws_order_number = wr_order_number"
                    }
                },
                {
                    "node_id": "03.02",
                    "title": "web_returns",
                    "summary": "FACT table. Web channel returns. Join with web_sales for net revenue.",
                    "grain": "One row per returned web line item",
                    "columns": {
                        "wr_returned_date_sk": {"type": "BIGINT", "key": "FK→date_dim.d_date_sk", "description": "Return date"},
                        "wr_item_sk": {"type": "BIGINT", "key": "PK+FK→item.i_item_sk", "description": "Returned item"},
                        "wr_order_number": {"type": "BIGINT", "key": "PK", "description": "Original order number"},
                        "wr_return_quantity": {"type": "INTEGER", "key": "MEASURE", "description": "Units returned"},
                        "wr_return_amount": {"type": "DECIMAL(7,2)", "key": "MEASURE", "description": "Return amount"},
                        "wr_net_loss": {"type": "DECIMAL(7,2)", "key": "MEASURE", "description": "Net loss"}
                    },
                    "relationships": {
                        "date_dim": "wr_returned_date_sk = d_date_sk",
                        "web_sales": "wr_item_sk = ws_item_sk AND wr_order_number = ws_order_number",
                        "item": "wr_item_sk = i_item_sk"
                    }
                }
            ]
        },

        # ── DOMAIN 4: Time Dimension ─────────────────────────────────
        {
            "node_id": "04",
            "title": "Time Dimensions",
            "summary": (
                "Date and time reference tables. "
                "ALWAYS include date_dim when the query involves any time period: "
                "year, month, quarter, day, holiday, weekend. "
                "Join: fact_table.*_date_sk = date_dim.d_date_sk"
            ),
            "nodes": [
                {
                    "node_id": "04.01",
                    "title": "date_dim",
                    "summary": "DIMENSION. Calendar date lookup. Use d_year for year filter, d_moy for month, d_qoy for quarter. ALWAYS join on *_date_sk = d_date_sk.",
                    "columns": {
                        "d_date_sk": {"type": "BIGINT", "key": "PK", "description": "Surrogate key — join to all *_date_sk columns"},
                        "d_date": {"type": "DATE", "key": "ATTRIBUTE", "description": "Actual calendar date"},
                        "d_year": {"type": "INTEGER", "key": "FILTER", "description": "Calendar year — USE THIS for year filter (WHERE d_year = 2001)"},
                        "d_moy": {"type": "INTEGER", "key": "FILTER", "description": "Month of year 1-12"},
                        "d_dom": {"type": "INTEGER", "key": "FILTER", "description": "Day of month 1-31"},
                        "d_qoy": {"type": "INTEGER", "key": "FILTER", "description": "Quarter of year 1-4"},
                        "d_quarter_name": {"type": "CHAR(6)", "key": "FILTER", "description": "Quarter name e.g. 1999Q1"},
                        "d_dow": {"type": "INTEGER", "key": "FILTER", "description": "Day of week 0=Sunday"},
                        "d_weekend": {"type": "CHAR(1)", "key": "FILTER", "description": "Y=weekend N=weekday"},
                        "d_holiday": {"type": "CHAR(1)", "key": "FILTER", "description": "Y=holiday N=regular"},
                        "d_current_year": {"type": "CHAR(1)", "key": "FILTER", "description": "Y if current year"}
                    },
                    "relationships": {}
                },
                {
                    "node_id": "04.02",
                    "title": "time_dim",
                    "summary": "DIMENSION. Time of day lookup. Use for queries about morning/afternoon/evening, hour-of-day, shift analysis.",
                    "columns": {
                        "t_time_sk": {"type": "BIGINT", "key": "PK", "description": "Surrogate key"},
                        "t_hour": {"type": "INTEGER", "key": "FILTER", "description": "Hour 0-23"},
                        "t_minute": {"type": "INTEGER", "key": "FILTER", "description": "Minute 0-59"},
                        "t_shift": {"type": "CHAR(20)", "key": "FILTER", "description": "morning / afternoon / evening / night"},
                        "t_meal_time": {"type": "CHAR(20)", "key": "FILTER", "description": "breakfast / lunch / dinner or null"}
                    },
                    "relationships": {}
                }
            ]
        },

        # ── DOMAIN 5: Product Dimension ──────────────────────────────
        {
            "node_id": "05",
            "title": "Product / Item Dimension",
            "summary": (
                "Product catalog. Use when query involves: "
                "category, brand, class, department, product, item, merchandise. "
                "Hierarchy: i_category → i_class → i_brand → i_product_name. "
                "Join: fact_table.*_item_sk = item.i_item_sk"
            ),
            "nodes": [
                {
                    "node_id": "05.01",
                    "title": "item",
                    "summary": "SELECT for: items, products, top items, item names, product names, category, brand. Join: *_item_sk = i_item_sk",
                    "grain": "One row per item version (slowly changing dimension)",
                    "columns": {
                        "i_item_sk": {"type": "BIGINT", "key": "PK", "description": "Surrogate key"},
                        "i_item_id": {"type": "CHAR(16)", "key": "NATURAL_KEY", "description": "Natural item ID — same across versions"},
                        "i_item_desc": {"type": "VARCHAR(200)", "key": "ATTRIBUTE", "description": "Item description"},
                        "i_current_price": {"type": "DECIMAL(7,2)", "key": "MEASURE", "description": "Current list price"},
                        "i_wholesale_cost": {"type": "DECIMAL(7,2)", "key": "MEASURE", "description": "Wholesale cost"},
                        "i_brand_id": {"type": "INTEGER", "key": "ATTRIBUTE", "description": "Brand ID"},
                        "i_brand": {"type": "CHAR(50)", "key": "FILTER", "description": "Brand name — use for brand analysis"},
                        "i_class_id": {"type": "INTEGER", "key": "ATTRIBUTE", "description": "Class ID"},
                        "i_class": {"type": "CHAR(50)", "key": "FILTER", "description": "Product class within category"},
                        "i_category_id": {"type": "INTEGER", "key": "ATTRIBUTE", "description": "Category ID"},
                        "i_category": {"type": "CHAR(50)", "key": "FILTER", "description": "TOP-LEVEL product category. Values: Electronics, Books, Clothing, Home, Sports, Jewelry, Music, Shoes, Children, Women, Men"},
                        "i_manufact": {"type": "CHAR(50)", "key": "FILTER", "description": "Manufacturer name"},
                        "i_size": {"type": "CHAR(20)", "key": "FILTER", "description": "Size"},
                        "i_color": {"type": "CHAR(20)", "key": "FILTER", "description": "Color"},
                        "i_product_name": {"type": "CHAR(50)", "key": "FILTER", "description": "Product name — use for item-level GROUP BY and display"}
                    },
                    "relationships": {}
                }
            ]
        },

        # ── DOMAIN 6: Customer Dimensions ────────────────────────────
        {
            "node_id": "06",
            "title": "Customer Dimensions",
            "summary": (
                "Customer master data and demographics. Use when query involves: "
                "customer demographics, age, gender, income, education, credit rating, "
                "preferred customers, household size, location. "
                "Join: fact_table.*_customer_sk = customer.c_customer_sk"
            ),
            "nodes": [
                {
                    "node_id": "06.01",
                    "title": "customer",
                    "summary": "DIMENSION. Customer master. Use for preferred customer flag, birth year analysis.",
                    "columns": {
                        "c_customer_sk": {"type": "BIGINT", "key": "PK", "description": "Surrogate key"},
                        "c_customer_id": {"type": "CHAR(16)", "key": "NATURAL_KEY", "description": "Natural customer ID"},
                        "c_current_cdemo_sk": {"type": "BIGINT", "key": "FK→customer_demographics", "description": "Current demographics FK"},
                        "c_current_hdemo_sk": {"type": "BIGINT", "key": "FK→household_demographics", "description": "Household demographics FK"},
                        "c_current_addr_sk": {"type": "BIGINT", "key": "FK→customer_address", "description": "Current address FK"},
                        "c_first_name": {"type": "CHAR(20)", "key": "PII", "description": "First name — masked in output"},
                        "c_last_name": {"type": "CHAR(30)", "key": "PII", "description": "Last name — masked in output"},
                        "c_email_address": {"type": "CHAR(50)", "key": "PII", "description": "Email — masked in output"},
                        "c_birth_year": {"type": "INTEGER", "key": "FILTER", "description": "Birth year for age calculations"},
                        "c_preferred_cust_flag": {"type": "CHAR(1)", "key": "FILTER", "description": "Y=preferred/loyal customer N=regular"}
                    },
                    "relationships": {
                        "customer_demographics": "c_current_cdemo_sk = cd_demo_sk",
                        "household_demographics": "c_current_hdemo_sk = hd_demo_sk",
                        "customer_address": "c_current_addr_sk = ca_address_sk"
                    }
                },
                {
                    "node_id": "06.02",
                    "title": "customer_demographics",
                    "summary": "SELECT THIS NODE for: education level, gender (male/female), marital status (single/married), credit rating (good/high risk), college degree queries. Join: store_sales.ss_cdemo_sk = cd_demo_sk",
                    "columns": {
                        "cd_demo_sk": {"type": "BIGINT", "key": "PK", "description": "Surrogate key"},
                        "cd_gender": {"type": "CHAR(1)", "key": "FILTER", "description": "M=male F=female"},
                        "cd_marital_status": {"type": "CHAR(1)", "key": "FILTER", "description": "S=single M=married D=divorced W=widowed U=unknown"},
                        "cd_education_status": {"type": "CHAR(20)", "key": "FILTER", "description": "Education: College / Graduate Degree / 4 yr Degree / 2 yr Degree / Unknown / Advanced Degree / Primary"},
                        "cd_purchase_estimate": {"type": "INTEGER", "key": "MEASURE", "description": "Estimated purchase amount"},
                        "cd_credit_rating": {"type": "CHAR(10)", "key": "FILTER", "description": "Good / Low Risk / High Risk / Unknown"},
                        "cd_dep_count": {"type": "INTEGER", "key": "FILTER", "description": "Number of dependents"},
                        "cd_dep_employed_count": {"type": "INTEGER", "key": "FILTER", "description": "Employed dependents"},
                        "cd_dep_college_count": {"type": "INTEGER", "key": "FILTER", "description": "Dependents in college"}
                    },
                    "relationships": {}
                },
                {
                    "node_id": "06.03",
                    "title": "customer_address",
                    "summary": "DIMENSION. Customer shipping/billing addresses. Use for geographic analysis by customer location.",
                    "columns": {
                        "ca_address_sk": {"type": "BIGINT", "key": "PK", "description": "Surrogate key"},
                        "ca_city": {"type": "VARCHAR(60)", "key": "FILTER", "description": "City"},
                        "ca_county": {"type": "VARCHAR(30)", "key": "FILTER", "description": "County"},
                        "ca_state": {"type": "CHAR(2)", "key": "FILTER", "description": "State abbreviation"},
                        "ca_zip": {"type": "CHAR(10)", "key": "FILTER", "description": "ZIP code"},
                        "ca_country": {"type": "VARCHAR(20)", "key": "FILTER", "description": "Country"},
                        "ca_gmt_offset": {"type": "DECIMAL(5,2)", "key": "ATTRIBUTE", "description": "GMT offset"},
                        "ca_location_type": {"type": "CHAR(20)", "key": "FILTER", "description": "apartment / house / condo"}
                    },
                    "relationships": {}
                },
                {
                    "node_id": "06.04",
                    "title": "household_demographics",
                    "summary": "DIMENSION. Household-level demographics: income band, vehicle count, dependents, buying potential.",
                    "columns": {
                        "hd_demo_sk": {"type": "BIGINT", "key": "PK", "description": "Surrogate key"},
                        "hd_income_band_sk": {"type": "BIGINT", "key": "FK→income_band.ib_income_band_sk", "description": "Income band FK"},
                        "hd_buy_potential": {"type": "CHAR(15)", "key": "FILTER", "description": "Buying potential segment"},
                        "hd_dep_count": {"type": "INTEGER", "key": "FILTER", "description": "Number of dependents"},
                        "hd_vehicle_count": {"type": "INTEGER", "key": "FILTER", "description": "Number of vehicles"}
                    },
                    "relationships": {
                        "income_band": "hd_income_band_sk = ib_income_band_sk"
                    }
                },
                {
                    "node_id": "06.05",
                    "title": "income_band",
                    "summary": "DIMENSION. Income range lookup. Use with household_demographics for income-based analysis.",
                    "columns": {
                        "ib_income_band_sk": {"type": "BIGINT", "key": "PK", "description": "Surrogate key"},
                        "ib_lower_bound": {"type": "INTEGER", "key": "FILTER", "description": "Lower income bound in dollars"},
                        "ib_upper_bound": {"type": "INTEGER", "key": "FILTER", "description": "Upper income bound in dollars"}
                    },
                    "relationships": {}
                }
            ]
        },

        # ── DOMAIN 7: Inventory ──────────────────────────────────────
        {
            "node_id": "07",
            "title": "Inventory",
            "summary": (
                "Warehouse inventory levels. Use ONLY for inventory quantity, "
                "stock level, warehouse inventory questions. "
                "NOT for sales or revenue questions."
            ),
            "nodes": [
                {
                    "node_id": "07.01",
                    "title": "inventory",
                    "summary": "FACT table. Daily inventory quantity per item per warehouse. Use for stock level analysis.",
                    "grain": "One row per date per item per warehouse",
                    "columns": {
                        "inv_date_sk": {"type": "BIGINT", "key": "PK+FK→date_dim.d_date_sk", "description": "Inventory date"},
                        "inv_item_sk": {"type": "BIGINT", "key": "PK+FK→item.i_item_sk", "description": "Item"},
                        "inv_warehouse_sk": {"type": "BIGINT", "key": "PK+FK→warehouse.w_warehouse_sk", "description": "Warehouse"},
                        "inv_quantity_on_hand": {"type": "INTEGER", "key": "MEASURE", "description": "Quantity in stock"}
                    },
                    "relationships": {
                        "date_dim": "inv_date_sk = d_date_sk",
                        "item": "inv_item_sk = i_item_sk",
                        "warehouse": "inv_warehouse_sk = w_warehouse_sk"
                    }
                },
                {
                    "node_id": "07.02",
                    "title": "warehouse",
                    "summary": "DIMENSION. Warehouse/fulfillment center locations.",
                    "columns": {
                        "w_warehouse_sk": {"type": "BIGINT", "key": "PK", "description": "Surrogate key"},
                        "w_warehouse_name": {"type": "VARCHAR(20)", "key": "ATTRIBUTE", "description": "Warehouse name"},
                        "w_city": {"type": "VARCHAR(60)", "key": "FILTER", "description": "City"},
                        "w_state": {"type": "CHAR(2)", "key": "FILTER", "description": "State"},
                        "w_country": {"type": "VARCHAR(20)", "key": "FILTER", "description": "Country"}
                    },
                    "relationships": {}
                }
            ]
        },

        # ── DOMAIN 8: Operational Dimensions ────────────────────────
        {
            "node_id": "08",
            "title": "Operational Dimensions (Promotions, Shipping, Call Center)",
            "summary": (
                "Supporting dimensions for promotions, shipping modes, call centers, "
                "catalog pages, and web pages. Use when query involves: "
                "promotions, discounts, shipping method, call center performance, "
                "catalog page analysis, web page analysis."
            ),
            "nodes": [
                {
                    "node_id": "08.01",
                    "title": "promotion",
                    "summary": "DIMENSION. Promotional campaigns. Use for promotion/discount analysis.",
                    "columns": {
                        "p_promo_sk": {"type": "BIGINT", "key": "PK", "description": "Surrogate key"},
                        "p_promo_name": {"type": "CHAR(50)", "key": "ATTRIBUTE", "description": "Promotion name"},
                        "p_channel_dmail": {"type": "CHAR(1)", "key": "FILTER", "description": "Y=direct mail channel"},
                        "p_channel_email": {"type": "CHAR(1)", "key": "FILTER", "description": "Y=email channel"},
                        "p_channel_catalog": {"type": "CHAR(1)", "key": "FILTER", "description": "Y=catalog channel"},
                        "p_channel_tv": {"type": "CHAR(1)", "key": "FILTER", "description": "Y=TV channel"},
                        "p_discount_active": {"type": "CHAR(1)", "key": "FILTER", "description": "Y=discount active"},
                        "p_cost": {"type": "DECIMAL(15,2)", "key": "MEASURE", "description": "Promotion cost"},
                        "p_start_date_sk": {"type": "BIGINT", "key": "FK→date_dim", "description": "Promotion start date"},
                        "p_end_date_sk": {"type": "BIGINT", "key": "FK→date_dim", "description": "Promotion end date"}
                    },
                    "relationships": {}
                },
                {
                    "node_id": "08.02",
                    "title": "ship_mode",
                    "summary": "DIMENSION. Shipping methods/carriers. Use for shipping mode analysis.",
                    "columns": {
                        "sm_ship_mode_sk": {"type": "BIGINT", "key": "PK", "description": "Surrogate key"},
                        "sm_type": {"type": "CHAR(30)", "key": "FILTER", "description": "Ship type"},
                        "sm_code": {"type": "CHAR(10)", "key": "FILTER", "description": "Ship code"},
                        "sm_carrier": {"type": "CHAR(20)", "key": "FILTER", "description": "Carrier name"},
                        "sm_contract": {"type": "CHAR(20)", "key": "ATTRIBUTE", "description": "Contract type"}
                    },
                    "relationships": {}
                },
                {
                    "node_id": "08.03",
                    "title": "call_center",
                    "summary": "DIMENSION. Call center locations. Use for call center performance analysis.",
                    "columns": {
                        "cc_call_center_sk": {"type": "BIGINT", "key": "PK", "description": "Surrogate key"},
                        "cc_name": {"type": "VARCHAR(50)", "key": "ATTRIBUTE", "description": "Call center name"},
                        "cc_city": {"type": "VARCHAR(60)", "key": "FILTER", "description": "City"},
                        "cc_state": {"type": "CHAR(2)", "key": "FILTER", "description": "State"},
                        "cc_employees": {"type": "INTEGER", "key": "ATTRIBUTE", "description": "Employee count"},
                        "cc_hours": {"type": "CHAR(20)", "key": "ATTRIBUTE", "description": "Operating hours"}
                    },
                    "relationships": {}
                },
                {
                    "node_id": "08.04",
                    "title": "catalog_page",
                    "summary": "DIMENSION. Catalog page reference. Use for catalog page analysis.",
                    "columns": {
                        "cp_catalog_page_sk": {"type": "BIGINT", "key": "PK", "description": "Surrogate key"},
                        "cp_department": {"type": "VARCHAR(50)", "key": "FILTER", "description": "Department"},
                        "cp_catalog_number": {"type": "INTEGER", "key": "FILTER", "description": "Catalog number"},
                        "cp_type": {"type": "VARCHAR(100)", "key": "FILTER", "description": "Page type"}
                    },
                    "relationships": {}
                },
                {
                    "node_id": "08.05",
                    "title": "web_page",
                    "summary": "DIMENSION. Web page reference. Use for web page analysis.",
                    "columns": {
                        "wp_web_page_sk": {"type": "BIGINT", "key": "PK", "description": "Surrogate key"},
                        "wp_url": {"type": "VARCHAR(100)", "key": "ATTRIBUTE", "description": "Page URL"},
                        "wp_type": {"type": "CHAR(50)", "key": "FILTER", "description": "Page type"},
                        "wp_char_count": {"type": "INTEGER", "key": "MEASURE", "description": "Character count"},
                        "wp_link_count": {"type": "INTEGER", "key": "MEASURE", "description": "Link count"}
                    },
                    "relationships": {}
                },
                {
                    "node_id": "08.06",
                    "title": "web_site",
                    "summary": "DIMENSION. Web site reference. Use for web site level analysis.",
                    "columns": {
                        "web_site_sk": {"type": "BIGINT", "key": "PK", "description": "Surrogate key"},
                        "web_name": {"type": "VARCHAR(50)", "key": "ATTRIBUTE", "description": "Site name"},
                        "web_class": {"type": "VARCHAR(50)", "key": "FILTER", "description": "Site class"},
                        "web_manager": {"type": "VARCHAR(40)", "key": "ATTRIBUTE", "description": "Site manager"}
                    },
                    "relationships": {}
                },
                {
                    "node_id": "08.07",
                    "title": "reason",
                    "summary": "DIMENSION. Return reason codes. Use for return reason analysis.",
                    "columns": {
                        "r_reason_sk": {"type": "BIGINT", "key": "PK", "description": "Surrogate key"},
                        "r_reason_desc": {"type": "CHAR(100)", "key": "ATTRIBUTE", "description": "Return reason description"}
                    },
                    "relationships": {}
                }
            ]
        }
    ]
}


def build_tree_summary(tree: dict) -> str:
    """Build a compact summary of the tree for LLM navigation — titles + summaries only, NO column details."""
    lines = []

    def traverse(node, depth=0):
        indent = "  " * depth
        node_id = node.get("node_id", "")
        title = node.get("title", "")
        summary = node.get("summary", "")
        lines.append(f"{indent}[{node_id}] {title}")
        if summary and depth > 0:
            # Truncate summary for navigation view
            short = summary[:60] + "..." if len(summary) > 60 else summary
            lines.append(f"{indent}    → {short}")
        for child in node.get("nodes", []):
            traverse(child, depth + 1)

    traverse(tree)
    return "\n".join(lines)


def get_all_leaf_nodes(tree: dict) -> dict:
    """Extract all leaf nodes (individual tables) keyed by node_id."""
    leaves = {}

    def traverse(node):
        children = node.get("nodes", [])
        if not children:
            # Leaf node = individual table
            leaves[node["node_id"]] = node
        else:
            for child in children:
                traverse(child)

    traverse(tree)
    return leaves


def main():
    output_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "tpcds_page_index.json")

    # Build navigation-only tree (titles + summaries, no columns)
    nav_tree = build_tree_summary(TREE)

    # Count leaf nodes (tables)
    leaves = get_all_leaf_nodes(TREE)

    output = {
        "schema_id": "tpcds_schema_v1",
        "schema_version": "2.0",
        "description": "TPC-DS PageIndex-style hierarchical schema tree",
        "tree": TREE,
        "navigation_summary": nav_tree,
        "leaf_count": len(leaves),
        "business_concepts": {
            "revenue": "Use ss_net_paid (store), cs_net_paid (catalog), ws_net_paid (web). Never mix channels without intent.",
            "returns": "store_returns.sr_return_amt, catalog_returns.cr_return_amount, web_returns.wr_return_amount",
            "net_revenue": "JOIN sales with returns on (item_sk, ticket/order_number) and subtract return from sales",
            "fiscal_year": "Calendar year. Use date_dim.d_year for year filter. d_qoy for quarter (1-4).",
            "transaction_count": "COUNT(DISTINCT ticket_number/order_number), never COUNT(*) on fact tables"
        }
    }

    with open(output_path, "w") as f:
        json.dump(output, f, indent=2)

    print(f"✅ PageIndex tree generated: {output_path}")
    print(f"   Domain nodes: {len(TREE['nodes'])}")
    print(f"   Table nodes (leaves): {len(leaves)}")
    print(f"   Schema version: 2.0")
    print(f"\nNavigation tree (what LLM sees for table selection):")
    print("─" * 60)
    print(nav_tree)
    print("─" * 60)
    print("\nNext: Run upload_page_index.py")


if __name__ == "__main__":
    main()
