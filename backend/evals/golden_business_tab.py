"""
Golden question set for Ragas evaluation of the Business tab flow.

Each `reference` is a verified ground-truth answer, computed by running
independently hand-written SQL directly against the live TPC-DS
Postgres database (not derived from the pipeline's own output) —
see the comment on each entry for the exact reference query used.

Restricted to single-value-answer SQL_RETRIEVAL questions on purpose:
metadata/chitchat questions never build a retrieval blueprint (there's
no "context" to score in the Ragas sense), and multi-row table answers
don't reduce to a single comparable ground-truth string cleanly.
"""

GOLDEN_QUESTIONS = [
    {
        "question": "total store sales revenue in 2001",
        "reference": "The total store sales revenue in 2001 is 917,918,948.37.",
        # SELECT SUM(ss_net_paid) FROM store_sales ss JOIN date_dim d
        #   ON ss.ss_sold_date_sk = d.d_date_sk WHERE d.d_year = 2001;
    },
    {
        "question": "how many distinct customers made a purchase in 2002",
        "reference": "38,175 distinct customers made a purchase in 2002.",
        # SELECT COUNT(DISTINCT ss_customer_sk) FROM store_sales ss JOIN date_dim d
        #   ON ss.ss_sold_date_sk = d.d_date_sk WHERE d.d_year = 2002;
    },
    {
        "question": "total sales revenue for the Electronics category",
        "reference": "The total sales revenue for the Electronics category is 473,303,174.58.",
        # SELECT SUM(ss_net_paid) FROM store_sales ss JOIN item i
        #   ON ss.ss_item_sk = i.i_item_sk WHERE i.i_category = 'Electronics';
    },
    {
        "question": "what percentage of web orders placed in 2001 were later returned",
        "reference": "About 9.95% of web order line items placed in 2001 were later returned.",
        # SELECT 100.0 * COUNT(DISTINCT (wr.wr_order_number, wr.wr_item_sk))
        #   / NULLIF(COUNT(DISTINCT (ws.ws_order_number, ws.ws_item_sk)), 0)
        #   FROM web_sales ws JOIN date_dim d ON ws.ws_sold_date_sk = d.d_date_sk
        #   LEFT JOIN web_returns wr ON ws.ws_order_number = wr.wr_order_number
        #     AND ws.ws_item_sk = wr.wr_item_sk
        #   WHERE d.d_year = 2001;
    },
    {
        "question": "total store sales revenue for female customers with a good credit rating in 2001",
        "reference": (
            "The total store sales revenue for female customers with a good "
            "credit rating in 2001 is 116,916,772.28."
        ),
        # SELECT SUM(ss_net_paid) FROM store_sales ss
        #   JOIN date_dim d ON ss.ss_sold_date_sk = d.d_date_sk
        #   JOIN customer_demographics cd ON ss.ss_cdemo_sk = cd.cd_demo_sk
        #   WHERE d.d_year = 2001 AND cd.cd_gender = 'F' AND cd.cd_credit_rating = 'Good';
    },
    {
        "question": "total web sales revenue in 2000",
        "reference": "The total web sales revenue in 2000 is 325,920,362.16.",
        # SELECT SUM(ws_net_paid) FROM web_sales ws JOIN date_dim d
        #   ON ws.ws_sold_date_sk = d.d_date_sk WHERE d.d_year = 2000;
    },
]
