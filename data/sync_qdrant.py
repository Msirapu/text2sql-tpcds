"""
Sync Qdrant — Build Metadata Anchor Collection
================================================
Creates and populates the Qdrant hybrid search collection
used by Track B for semantic anchor resolution.

Each "anchor" is a mapping of a natural language term
to a database literal value. Examples:
  "electronics"  → item.i_category = 'Electronics'
  "store revenue" → store_sales.ss_net_paid
  "Q1"           → date_dim.d_qoy = 1

Run after PostgreSQL is loaded:
  python3 sync_qdrant.py

Then Track B can resolve user queries to exact DB values.
"""

import os
import sys
import json

QDRANT_HOST = os.getenv("QDRANT_HOST", "localhost")
QDRANT_PORT = int(os.getenv("QDRANT_PORT", "6333"))
QDRANT_API_KEY = os.getenv("QDRANT_API_KEY", "")
COLLECTION_NAME = os.getenv("QDRANT_COLLECTION", "tpcds_metadata_anchors")
VECTOR_DIM = 384  # BAAI/bge-small-en-v1.5

# ── METADATA ANCHORS ─────────────────────────────────────────
# Each anchor: what a user might say → what the DB literal is
ANCHORS = [
    # ── Item categories ───────────────────────────────────────
    {"resolved_description": "Electronics category", "db_literal": "Electronics", "target_table": "item", "target_column": "i_category", "anchor_type": "category_value"},
    {"resolved_description": "Books category", "db_literal": "Books", "target_table": "item", "target_column": "i_category", "anchor_type": "category_value"},
    {"resolved_description": "Clothing category", "db_literal": "Clothing", "target_table": "item", "target_column": "i_category", "anchor_type": "category_value"},
    {"resolved_description": "Home category", "db_literal": "Home", "target_table": "item", "target_column": "i_category", "anchor_type": "category_value"},
    {"resolved_description": "Sports category", "db_literal": "Sports", "target_table": "item", "target_column": "i_category", "anchor_type": "category_value"},
    {"resolved_description": "Jewelry category", "db_literal": "Jewelry", "target_table": "item", "target_column": "i_category", "anchor_type": "category_value"},
    {"resolved_description": "Music category", "db_literal": "Music", "target_table": "item", "target_column": "i_category", "anchor_type": "category_value"},
    {"resolved_description": "Shoes category", "db_literal": "Shoes", "target_table": "item", "target_column": "i_category", "anchor_type": "category_value"},
    {"resolved_description": "Children category", "db_literal": "Children", "target_table": "item", "target_column": "i_category", "anchor_type": "category_value"},
    {"resolved_description": "Women category", "db_literal": "Women", "target_table": "item", "target_column": "i_category", "anchor_type": "category_value"},
    {"resolved_description": "Men category", "db_literal": "Men", "target_table": "item", "target_column": "i_category", "anchor_type": "category_value"},

    # ── Revenue measures ──────────────────────────────────────
    {"resolved_description": "Store revenue or store sales net paid amount", "db_literal": "ss_net_paid", "target_table": "store_sales", "target_column": "ss_net_paid", "anchor_type": "measure"},
    {"resolved_description": "Catalog revenue or catalog sales net paid amount", "db_literal": "cs_net_paid", "target_table": "catalog_sales", "target_column": "cs_net_paid", "anchor_type": "measure"},
    {"resolved_description": "Web revenue or web sales net paid amount", "db_literal": "ws_net_paid", "target_table": "web_sales", "target_column": "ws_net_paid", "anchor_type": "measure"},

    # ── Date attributes ───────────────────────────────────────
    {"resolved_description": "First quarter Q1", "db_literal": "1", "target_table": "date_dim", "target_column": "d_qoy", "anchor_type": "date_value"},
    {"resolved_description": "Second quarter Q2", "db_literal": "2", "target_table": "date_dim", "target_column": "d_qoy", "anchor_type": "date_value"},
    {"resolved_description": "Third quarter Q3", "db_literal": "3", "target_table": "date_dim", "target_column": "d_qoy", "anchor_type": "date_value"},
    {"resolved_description": "Fourth quarter Q4", "db_literal": "4", "target_table": "date_dim", "target_column": "d_qoy", "anchor_type": "date_value"},
    {"resolved_description": "Weekend days", "db_literal": "Y", "target_table": "date_dim", "target_column": "d_weekend", "anchor_type": "date_value"},
    {"resolved_description": "Weekday non-weekend", "db_literal": "N", "target_table": "date_dim", "target_column": "d_weekend", "anchor_type": "date_value"},
    {"resolved_description": "Holiday", "db_literal": "Y", "target_table": "date_dim", "target_column": "d_holiday", "anchor_type": "date_value"},

    # ── Customer demographics ─────────────────────────────────
    {"resolved_description": "Male customers gender M", "db_literal": "M", "target_table": "customer_demographics", "target_column": "cd_gender", "anchor_type": "demographic_value"},
    {"resolved_description": "Female customers gender F", "db_literal": "F", "target_table": "customer_demographics", "target_column": "cd_gender", "anchor_type": "demographic_value"},
    {"resolved_description": "Single marital status", "db_literal": "S", "target_table": "customer_demographics", "target_column": "cd_marital_status", "anchor_type": "demographic_value"},
    {"resolved_description": "Married marital status", "db_literal": "M", "target_table": "customer_demographics", "target_column": "cd_marital_status", "anchor_type": "demographic_value"},
    {"resolved_description": "Divorced marital status", "db_literal": "D", "target_table": "customer_demographics", "target_column": "cd_marital_status", "anchor_type": "demographic_value"},
    {"resolved_description": "College education level", "db_literal": "College", "target_table": "customer_demographics", "target_column": "cd_education_status", "anchor_type": "demographic_value"},
    {"resolved_description": "Graduate degree education", "db_literal": "Graduate Degree", "target_table": "customer_demographics", "target_column": "cd_education_status", "anchor_type": "demographic_value"},
    {"resolved_description": "Good credit rating", "db_literal": "Good", "target_table": "customer_demographics", "target_column": "cd_credit_rating", "anchor_type": "demographic_value"},
    {"resolved_description": "High risk credit rating", "db_literal": "High Risk", "target_table": "customer_demographics", "target_column": "cd_credit_rating", "anchor_type": "demographic_value"},

    # ── Promotion channels ────────────────────────────────────
    {"resolved_description": "Email promotion channel active", "db_literal": "Y", "target_table": "promotion", "target_column": "p_channel_email", "anchor_type": "promo_value"},
    {"resolved_description": "TV promotion channel active", "db_literal": "Y", "target_table": "promotion", "target_column": "p_channel_tv", "anchor_type": "promo_value"},
    {"resolved_description": "Discount active on promotion", "db_literal": "Y", "target_table": "promotion", "target_column": "p_discount_active", "anchor_type": "promo_value"},

    # ── Preferred customers ───────────────────────────────────
    {"resolved_description": "Preferred customers loyal customers", "db_literal": "Y", "target_table": "customer", "target_column": "c_preferred_cust_flag", "anchor_type": "customer_value"},

    # ── Education status (exact TPC-DS literal values) ────────
    {"resolved_description": "2 year degree education associate degree", "db_literal": "2 yr Degree", "target_table": "customer_demographics", "target_column": "cd_education_status", "anchor_type": "demographic_value"},
    {"resolved_description": "4 year degree education bachelor degree undergraduate", "db_literal": "4 yr Degree", "target_table": "customer_demographics", "target_column": "cd_education_status", "anchor_type": "demographic_value"},
    {"resolved_description": "College education some college", "db_literal": "College", "target_table": "customer_demographics", "target_column": "cd_education_status", "anchor_type": "demographic_value"},
    {"resolved_description": "Graduate degree masters degree postgraduate", "db_literal": "Graduate Degree", "target_table": "customer_demographics", "target_column": "cd_education_status", "anchor_type": "demographic_value"},
    {"resolved_description": "Advanced degree doctorate PhD professional degree", "db_literal": "Advanced Degree", "target_table": "customer_demographics", "target_column": "cd_education_status", "anchor_type": "demographic_value"},
    {"resolved_description": "Primary school education elementary school no high school", "db_literal": "Primary", "target_table": "customer_demographics", "target_column": "cd_education_status", "anchor_type": "demographic_value"},
    {"resolved_description": "Unknown education level not specified", "db_literal": "Unknown", "target_table": "customer_demographics", "target_column": "cd_education_status", "anchor_type": "demographic_value"},

    # ── Item display name ─────────────────────────────────────
    {"resolved_description": "Item product name display name label", "db_literal": "i_product_name", "target_table": "item", "target_column": "i_product_name", "anchor_type": "display_column"},
    {"resolved_description": "Item brand name brand label", "db_literal": "i_brand", "target_table": "item", "target_column": "i_brand", "anchor_type": "display_column"},

    # ── Store display columns ─────────────────────────────────
    {"resolved_description": "Store state geographic state location", "db_literal": "s_state", "target_table": "store", "target_column": "s_state", "anchor_type": "display_column"},
    {"resolved_description": "Store name store location name", "db_literal": "s_store_name", "target_table": "store", "target_column": "s_store_name", "anchor_type": "display_column"},
    {"resolved_description": "Store city geographic city location", "db_literal": "s_city", "target_table": "store", "target_column": "s_city", "anchor_type": "display_column"},

    # ── Purchase estimate bands ───────────────────────────────
    {"resolved_description": "High income customers wealthy customers high earners", "db_literal": "5001-10000", "target_table": "household_demographics", "target_column": "hd_buy_potential", "anchor_type": "demographic_value"},
    {"resolved_description": "Low income customers lower income budget conscious", "db_literal": "Unknown", "target_table": "household_demographics", "target_column": "hd_buy_potential", "anchor_type": "demographic_value"},
]


def main():
    try:
        from qdrant_client import QdrantClient
        from qdrant_client.models import (
            Distance, VectorParams, SparseVectorParams,
            PointStruct, SparseVector
        )
        from fastembed import TextEmbedding, SparseTextEmbedding
    except ImportError as e:
        print(f"ERROR: Missing package: {e}")
        print("Run: pip install qdrant-client fastembed")
        sys.exit(1)

    print(f"Connecting to Qdrant at {QDRANT_HOST}:{QDRANT_PORT}...")
    client = QdrantClient(
        host=QDRANT_HOST,
        port=QDRANT_PORT,
        api_key=QDRANT_API_KEY or None
    )

    # ── Delete and recreate collection ────────────────────────
    try:
        client.delete_collection(COLLECTION_NAME)
        print(f"Deleted existing collection: {COLLECTION_NAME}")
    except Exception:
        pass

    client.create_collection(
        collection_name=COLLECTION_NAME,
        vectors_config=VectorParams(size=VECTOR_DIM, distance=Distance.COSINE),
        sparse_vectors_config={"text-sparse": SparseVectorParams()}
    )
    print(f"Created collection: {COLLECTION_NAME}")

    # ── Generate embeddings ───────────────────────────────────
    print("Loading embedding models...")
    dense_model = TextEmbedding(model_name="BAAI/bge-small-en-v1.5")
    sparse_model = SparseTextEmbedding(model_name="Qdrant/bm25")

    texts = [a["resolved_description"] for a in ANCHORS]

    print(f"Generating embeddings for {len(ANCHORS)} anchors...")
    dense_vectors = list(dense_model.embed(texts))
    sparse_vectors = list(sparse_model.embed(texts))

    # ── Upload to Qdrant ──────────────────────────────────────
    points = []
    for i, (anchor, dv, sv) in enumerate(zip(ANCHORS, dense_vectors, sparse_vectors)):
        points.append(PointStruct(
            id=i,
            vector={
                "": dv.tolist(),
                "text-sparse": SparseVector(
                    indices=sv.indices.tolist(),
                    values=sv.values.tolist()
                )
            },
            payload=anchor
        ))

    client.upsert(collection_name=COLLECTION_NAME, points=points)

    print(f"\n✅ Qdrant collection ready")
    print(f"   Collection: {COLLECTION_NAME}")
    print(f"   Anchors: {len(ANCHORS)}")
    print(f"\nSystem is ready. Start the backend and UI.")


if __name__ == "__main__":
    main()
