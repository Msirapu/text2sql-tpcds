"""
Upload Page Index to Cosmos DB
================================
Uploads the enriched TPC-DS schema to Azure Cosmos DB NoSQL.

Run after generate_page_index.py:
  COSMOS_ENDPOINT=... COSMOS_KEY=... python3 upload_page_index.py

The schema is stored as a single JSON document with id='tpcds_schema_v1'.
Track A fetches this document on every request (with in-memory caching).
"""

import os
import json
import sys

def main():
    endpoint = os.getenv("COSMOS_ENDPOINT", "")
    key = os.getenv("COSMOS_KEY", "")
    database = os.getenv("COSMOS_DATABASE", "text2sqldb")
    container = os.getenv("COSMOS_CONTAINER", "schema_index")

    if not endpoint or not key:
        print("ERROR: Set COSMOS_ENDPOINT and COSMOS_KEY environment variables")
        sys.exit(1)

    # Load page index
    index_path = os.path.join(os.path.dirname(__file__), "tpcds_page_index.json")
    if not os.path.exists(index_path):
        print(f"ERROR: {index_path} not found. Run generate_page_index.py first.")
        sys.exit(1)

    with open(index_path) as f:
        page_index = json.load(f)

    print(f"Connecting to Cosmos DB: {endpoint}")

    try:
        from azure.cosmos import CosmosClient

        client = CosmosClient(url=endpoint, credential=key)
        db = client.get_database_client(database)
        container_client = db.get_container_client(container)

        # Upsert the schema document
        document = {
            "id": "tpcds_schema_v1",
            "schemaId": "tpcds_schema_v1",
            "schema": page_index,
            "schema_version": page_index.get("schema_version", "1.0"),
            "table_count": len(page_index.get("tables", {}))
        }

        container_client.upsert_item(document)

        print(f"✅ Schema uploaded to Cosmos DB")
        print(f"   Database: {database}")
        print(f"   Container: {container}")
        print(f"   Document ID: tpcds_schema_v1")
        print(f"   Tables: {document['table_count']}")

    except ImportError:
        print("ERROR: azure-cosmos not installed. Run: pip install azure-cosmos")
        sys.exit(1)
    except Exception as e:
        print(f"ERROR: {e}")
        sys.exit(1)

if __name__ == "__main__":
    main()
