# Text2SQL TPC-DS — Tester's Guide

This app lets you explore a retail data warehouse in plain English. There are
two tabs:

- **💬 Business** — ask questions about sales, customers, products, etc. in
  plain English. Read-only: it never changes the database.
- **🛠️ Technical** — browse the database schema visually (ER diagram), and
  create/modify/drop tables and views using natural language. Every change
  is shown to you as exact SQL before it runs, and nothing executes without
  your explicit confirmation.

This document describes what data is in the database and what kinds of
questions/actions actually work, so you know what's fair game to try. The
last section is written so you can hand this whole file to ChatGPT, Claude,
or any other LLM and ask it to generate more test questions for you.

---

## 1. What's in the database

This is TPC-DS, a standard retail data warehouse benchmark, loaded with a
small sample dataset. It's a *fictional* retailer that sells through three
channels: physical stores, mail/phone catalog orders, and a website.

**Data time range: 1998–2003.** Questions about years outside this range
will correctly come back empty — that's not a bug.

**Approximate scale:** ~2.75M store sales line items, ~1.4M catalog sales
line items, ~720K web sales line items, 100,000 customers, 18,000 items,
12 stores.

The schema is organized into 8 subject areas:

### Store Channel (Physical Retail)
- `store_sales` — one row per line item per in-store transaction. Revenue
  column: `ss_net_paid`.
- `store_returns` — in-store returns/refunds.
- `store` — store location info (city, state, name, employee count).

### Catalog Channel (Mail/Phone Orders)
- `catalog_sales` — one row per catalog order line item. Revenue column:
  `cs_net_paid`.
- `catalog_returns` — catalog channel returns.

### Web Channel (Online Sales)
- `web_sales` — one row per web order line item. Revenue column:
  `ws_net_paid`.
- `web_returns` — web channel returns.

### Time Dimensions
- `date_dim` — calendar lookup: year, month, quarter, day-of-week, weekend
  flag, holiday flag.
- `time_dim` — time-of-day lookup: hour, shift (morning/afternoon/evening).

### Product / Item Dimension
- `item` — product catalog: category, class, brand, product name, price,
  color, size. Categories in this dataset: **Electronics, Books, Clothing,
  Home, Sports, Jewelry, Music, Shoes, Children, Women, Men**.

### Customer Dimensions
- `customer` — name, email, birth year, preferred-customer flag.
- `customer_demographics` — gender, marital status, education, credit
  rating, dependents.
- `customer_address` — city, county, state, zip, country.
- `household_demographics` — income band, buying potential, vehicle count.
- `income_band` — income range lookup.

### Inventory
- `inventory` — daily stock-on-hand per item per warehouse. (Not sales —
  don't use this for revenue questions.)
- `warehouse` — warehouse locations.

### Operational Dimensions
- `promotion` — promo campaigns (email/TV/direct-mail channel flags,
  discount flag, cost).
- `ship_mode`, `call_center`, `catalog_page`, `web_page`, `web_site`,
  `reason` (return-reason codes).

### Technical-Created Tables
Anything created via the Technical tab shows up here — starts empty on a
fresh install.

---

## 2. Business tab — what kinds of questions work

The system understands plain English — you don't need to know table or
column names, or exact database values. It resolves everyday phrases (like
"Electronics", "married", "good credit", "weekend", "Q1") to the right
database values automatically.

**Try questions like:**

| Category | Example |
|---|---|
| Simple aggregate | "Total store sales revenue in 2001" |
| Simple count | "How many distinct customers made a purchase in 2002?" |
| Multiple questions at once | "q1) total store revenue in 2001 q2) total web revenue in 2001" |
| Demographic filter | "Total sales revenue by customer state for female customers with a good credit rating" |
| Category/product filter | "Total sales revenue for the Electronics category" |
| Market-basket analysis | "Which product categories are most frequently purchased together with Electronics items in the same store transaction?" |
| Funnel / return-rate | "What percentage of web orders placed in 2001 were later returned?" |
| Cohort / retention | "Of customers who made a purchase in the first half of 2001, how many made another purchase in the second half of 2001?" |
| Time-series trend | "Monthly store sales revenue trend for 2001" |
| Top-N ranking | "Top 10 customers by total spend across all sales channels in 2002" |
| Cross-channel comparison | "Compare total revenue between store, web, and catalog channels for 2001" |
| Year-over-year growth | "Year over year growth in web sales revenue from 2000 to 2001" |
| Complex multi-condition | "Average discount percentage on promotional items sold in stores located in California during Q4 2001" |

**Metadata questions also work** (no SQL is run, it just answers from the
real schema — never guesses):
- "How many tables are in this database?"
- "What are the table names in this database?"
- "What columns does the store table have?"
- "What is the datatype of s_state in the store table?"
- "What is the store_sales table used for?"

If you ask about a table or column that doesn't exist, it will say so
honestly rather than making something up.

**Chitchat works too** ("hello", "thank you") and gets a normal reply
without hitting the database.

**What it won't do:** anything that would modify data (that's Technical-tab
territory), or answer questions with no basis in the schema — it will ask
you to clarify instead of guessing.

### Terms it already understands out of the box
These English phrases resolve to real database values automatically, so you
can use natural language instead of DB codes:

- Product categories: Electronics, Books, Clothing, Home, Sports, Jewelry,
  Music, Shoes, Children, Women, Men
- Gender: male / female
- Marital status: single / married / divorced
- Education: college, graduate degree, 2-year degree, 4-year degree,
  advanced degree, primary/no high school, unknown
- Credit rating: good / high risk
- Income: "high income" / "wealthy" vs. "low income" / "budget conscious"
- Quarters: Q1–Q4
- Weekend / weekday, holiday
- Promotion channels: email, TV, discount-active
- "preferred customers" / "loyal customers"

Feel free to try synonyms of these too — the resolution is semantic, not
exact-string matching.

---

## 3. Technical tab — what kinds of actions work

Everything here is confirm-before-apply: you describe what you want in
plain English, it shows you the exact SQL, and nothing runs until you click
confirm.

- **Browse the schema** — the left panel is a live, pannable/zoomable ER
  diagram of every table and its relationships. Click a table to highlight
  its joins; hover a column for its description.
- **Create a table** — e.g. "create a table called orders with columns
  order_id (integer, primary key), customer_ref (integer), status_code
  (varchar), placed_on (date)". You'll be asked a couple of quick metadata
  questions (what the table represents, what one row means) so the new
  table integrates properly with search/retrieval.
- **Add a column**, including computed columns — e.g. "add a column to
  orders called days_open that's placed_on subtracted from today". Simple
  per-row calculations become a real computed column; anything that
  aggregates across rows (like "add a column showing average order value")
  is instead treated as a preview you can turn into a view.
- **Explore/aggregate data** — e.g. "total store sales revenue by year" —
  runs like a Business-tab question, and you can iterate on it, then
  "attach this as a view" to save it permanently.
- **Drop a table** — requires typing the table's name to confirm, is
  blocked if anything else references it, and automatically backs up the
  data first.

Every create/alter/drop is automatically kept in sync with the schema
diagram and the semantic search index — no manual step needed, and no
backend restart required.

---

## 4. Prompt for generating more test questions

Copy everything below this line and paste it into ChatGPT, Claude, or any
LLM, after pasting in this whole document (or just this file) as context.

> Using the database schema and capabilities described in this document,
> generate 20 new test questions for the "Business" tab of a natural-language
> retail analytics tool. Requirements:
> - Only reference tables and columns that are explicitly listed in this
>   document — do not invent table or column names.
> - Only use years within 1998–2003.
> - Cover a mix of: simple aggregates, multi-table joins, demographic
>   segmentation, cross-channel comparisons, time-series/trend analysis,
>   ranking (top-N), cohort/retention-style analysis, and at least 2
>   deliberately ambiguous or borderline questions (to test how gracefully
>   the system asks for clarification instead of guessing).
> - Also generate 8 test actions for the "Technical" tab: 3 create-table
>   requests, 2 add-column requests (at least one that should legitimately
>   require a view instead of a column, e.g. anything with "average" or
>   "total" across rows), 2 aggregate/explore-then-attach-as-view requests,
>   and 1 drop-table request.
> - For each item, briefly note what a correct/reasonable response should
>   look like, so a human tester can judge pass/fail.
