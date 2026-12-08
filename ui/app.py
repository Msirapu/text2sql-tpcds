"""
Text2SQL — Streamlit Chat UI
==============================
Full ChatGPT/Claude style conversation interface.
"""

import os
import uuid
import json
import requests
import streamlit as st
import streamlit.components.v1 as components

# ── CONFIGURATION ─────────────────────────────────────────────
BACKEND_URL = os.getenv("BACKEND_URL", "http://localhost:8000")
APP_NAME = os.getenv("APP_NAME", "Text2SQL")

# ── PAGE SETUP ────────────────────────────────────────────────
st.set_page_config(
    page_title=APP_NAME,
    page_icon="🔍",
    layout="wide",
    initial_sidebar_state="expanded"
)

# ── CUSTOM CSS ────────────────────────────────────────────────
st.markdown("""
<style>
@import url('https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700&display=swap');

html, body, [class*="css"] {
    font-family: 'Inter', -apple-system, BlinkMacSystemFont, sans-serif;
}

@keyframes fadeInUp {
    from { opacity: 0; transform: translateY(6px); }
    to { opacity: 1; transform: translateY(0); }
}

@keyframes pulse {
    0%, 100% { opacity: 1; }
    50% { opacity: 0.55; }
}

.chat-row {
    display: flex;
    align-items: flex-start;
    gap: 10px;
    margin: 14px 0;
    animation: fadeInUp 0.35s ease-out;
}
.chat-row.user-row {
    flex-direction: row-reverse;
}
.chat-avatar {
    flex: 0 0 32px;
    width: 32px;
    height: 32px;
    border-radius: 50%;
    display: flex;
    align-items: center;
    justify-content: center;
    font-size: 15px;
    background: #1c2333;
    border: 1px solid rgba(255,255,255,0.06);
}
.chat-avatar.user-avatar {
    background: linear-gradient(135deg, #8b5cf6, #6366f1);
}
.chat-message-user {
    background: linear-gradient(135deg, #8b5cf6, #6366f1);
    color: white;
    padding: 12px 16px;
    border-radius: 16px 16px 4px 16px;
    max-width: 72%;
    word-wrap: break-word;
    box-shadow: 0 4px 14px rgba(99, 102, 241, 0.25);
}
.chat-message-bot {
    background: #141a24;
    border: 1px solid rgba(255,255,255,0.06);
    color: #e6e9ef;
    padding: 12px 16px;
    border-radius: 16px 16px 16px 4px;
    max-width: 78%;
    word-wrap: break-word;
    box-shadow: 0 4px 14px rgba(0,0,0,0.25);
}
.chat-message-error {
    background: rgba(239, 68, 68, 0.08);
    border: 1px solid rgba(239, 68, 68, 0.35);
    color: #fca5a5;
    padding: 12px 16px;
    border-radius: 16px 16px 16px 4px;
    max-width: 78%;
    word-wrap: break-word;
}
.chat-meta {
    color: #7d8597;
    font-size: 0.78rem;
    margin-top: 4px;
}
.thinking-dots span {
    animation: pulse 1.2s ease-in-out infinite;
}
.thinking-dots span:nth-child(2) { animation-delay: 0.15s; }
.thinking-dots span:nth-child(3) { animation-delay: 0.3s; }

/* ── Token usage dashboard ─────────────────────────────────── */
.token-hero {
    background: linear-gradient(135deg, rgba(139,92,246,0.18), rgba(99,102,241,0.08));
    border: 1px solid rgba(139,92,246,0.25);
    border-radius: 14px;
    padding: 14px 16px;
    margin-bottom: 10px;
}
.token-hero-label {
    font-size: 0.72rem;
    text-transform: uppercase;
    letter-spacing: 0.06em;
    color: #b8b0f0;
}
.token-hero-value {
    font-size: 1.6rem;
    font-weight: 700;
    color: #f2f0fb;
    line-height: 1.3;
}
.token-hero-sub {
    font-size: 0.75rem;
    color: #9ca3af;
    margin-top: 2px;
}
.token-grid {
    display: grid;
    grid-template-columns: 1fr 1fr;
    gap: 8px;
}
.token-card {
    background: #141a24;
    border: 1px solid rgba(255,255,255,0.06);
    border-radius: 12px;
    padding: 10px 12px;
}
.token-card-label {
    font-size: 0.68rem;
    text-transform: uppercase;
    letter-spacing: 0.05em;
    color: #7d8597;
}
.token-card-value {
    font-size: 1.05rem;
    font-weight: 600;
    color: #e6e9ef;
}

#MainMenu {visibility: hidden;}
footer {visibility: hidden;}
</style>
""", unsafe_allow_html=True)


# ── SESSION STATE INIT ────────────────────────────────────────
def init_session():
    if "session_id" not in st.session_state:
        st.session_state.session_id = str(uuid.uuid4())[:8]
    if "messages" not in st.session_state:
        st.session_state.messages = []
    if "total_queries" not in st.session_state:
        st.session_state.total_queries = 0
    if "total_latency_ms" not in st.session_state:
        st.session_state.total_latency_ms = 0.0
    if "last_query_tokens" not in st.session_state:
        st.session_state.last_query_tokens = 0


# ── TOKEN USAGE DASHBOARD DATA ──────────────────────────────────
def fetch_token_usage() -> dict:
    """Best-effort fetch of aggregated token usage. Never raises —
    returns zeros if the backend/Redis is unavailable."""
    try:
        r = requests.get(f"{BACKEND_URL}/usage/tokens", timeout=4)
        r.raise_for_status()
        return r.json()
    except Exception:
        return {"today": 0, "this_week": 0, "this_month": 0, "avg_per_query": 0}


# ── API CALL ─────────────────────────────────────────────────
def _friendly_http_error(status_code: int, payload) -> str:
    """
    Turn a non-2xx backend response into a plain-language message.
    Prefers the backend's own crafted error text when present
    (e.g. the rate limiter's message, or our error_message field)
    over a generic status-code explanation — never surfaces raw
    requests/HTTP exception text to the user.
    """
    if isinstance(payload, dict):
        validation_errors = payload.get("validation_errors")
        if validation_errors:
            fields = ", ".join(
                str(v.get("field", "")) for v in validation_errors if isinstance(v, dict)
            )
            return f"Your question wasn't valid ({fields}). Please rephrase and try again."

        msg = payload.get("error_message")
        if msg:
            return msg

    if status_code == 429:
        return "You're sending requests too quickly. Please wait a moment and try again."
    if status_code == 422:
        return "That question couldn't be processed. Please rephrase and try again."
    if status_code >= 500:
        return "The backend ran into an internal error. Please try again in a moment."
    if status_code == 404:
        return "The requested resource wasn't found."
    return f"The backend returned an unexpected error (HTTP {status_code}). Please try again."


def call_backend(question: str, session_id: str) -> dict:
    try:
        response = requests.post(
            f"{BACKEND_URL}/query",
            json={
                "question": question,
                "session_id": session_id,
                "max_results": 200
            },
            timeout=600  # 10 minutes — allows for rate limit retry waits
        )
    except requests.exceptions.Timeout:
        return {
            "status": "error",
            "error_message": "The request took too long and timed out. Please try again.",
            "rows": [], "row_count": 0, "sql": None,
            "total_latency_ms": 600000
        }
    except requests.exceptions.ConnectionError:
        return {
            "status": "error",
            "error_message": f"Can't reach the backend at {BACKEND_URL}. Please check it's running and try again.",
            "rows": [], "row_count": 0, "sql": None,
            "total_latency_ms": 0
        }
    except requests.exceptions.RequestException:
        return {
            "status": "error",
            "error_message": "Something went wrong while contacting the backend. Please try again.",
            "rows": [], "row_count": 0, "sql": None,
            "total_latency_ms": 0
        }

    # The backend always returns structured JSON, on success and on
    # error alike (see main.py's exception handlers) — parse it first
    # regardless of status code so we can surface its own message.
    try:
        payload = response.json()
    except ValueError:
        payload = None

    if response.status_code == 200 and isinstance(payload, dict):
        return payload

    return {
        "status": "error",
        "error_message": _friendly_http_error(response.status_code, payload),
        "rows": [], "row_count": 0, "sql": None,
        "total_latency_ms": 0
    }


# ── RENDER HELPERS ────────────────────────────────────────────
def render_user_message(content: str):
    st.markdown(
        f'<div class="chat-row user-row">'
        f'<div class="chat-avatar user-avatar">🧑</div>'
        f'<div class="chat-message-user">{content}</div>'
        f'</div>',
        unsafe_allow_html=True
    )


def render_dataframe(rows, label=None, sql=None):
    """Render a single result table with optional label and SQL expander."""
    import pandas as pd
    if not rows:
        return
    df = pd.DataFrame(rows)
    for col in df.columns:
        if df[col].dtype in ["float64", "float32"]:
            df[col] = df[col].round(2)
    if label:
        st.markdown(f"**{label}**")
    st.dataframe(
        df,
        use_container_width=True,
        hide_index=True,
        height=min(400, 35 + len(df) * 35)
    )
    st.caption(f"{len(rows):,} row{'s' if len(rows) != 1 else ''} returned")
    if sql:
        with st.expander("📝 View SQL", expanded=False):
            st.code(sql, language="sql")


def render_bot_response(response: dict, question: str):
    status = response.get("status", "error")
    latency = response.get("total_latency_ms", 0)
    from_cache = response.get("from_cache", False)
    row_count = response.get("row_count", 0)
    sql = response.get("sql", "")
    rows = response.get("rows", []) or []
    answer_text = response.get("answer_text", "")
    repairs = response.get("total_repair_attempts", 0)
    decomposed = response.get("was_decomposed", False)

    # ----------------------------------------------------------
    # Normalize sub_results.
    #
    # Expected backend format:
    #
    # [
    #   {
    #       "id": 1,
    #       "rows": [...],
    #       "sql": "..."
    #   },
    #   {
    #       "id": 2,
    #       "rows": [...],
    #       "sql": "..."
    #   }
    # ]
    #
    # Also tolerate a dictionary keyed by sub-question ID.
    # ----------------------------------------------------------

    raw_sub_results = response.get("sub_question_results", []) or []

    if isinstance(raw_sub_results, dict):
        normalized_sub_results = []

        for key, value in raw_sub_results.items():

            if isinstance(value, dict):
                sr = dict(value)
                sr.setdefault("id", key)
                normalized_sub_results.append(sr)

            elif isinstance(value, list):
                normalized_sub_results.append({
                    "id": key,
                    "rows": value
                })

        sub_results = normalized_sub_results

    elif isinstance(raw_sub_results, list):
        sub_results = raw_sub_results

    else:
        sub_results = []

    # ----------------------------------------------------------
    # Error response
    # ----------------------------------------------------------

    if status in ("error", "moderation_blocked"):

        error_msg = response.get(
            "error_message",
            "An error occurred"
        )

        st.markdown(
            f'<div class="chat-row">'
            f'<div class="chat-avatar">⚠️</div>'
            f'<div class="chat-message-error">{error_msg}</div>'
            f'</div>',
            unsafe_allow_html=True
        )

        return

    # ----------------------------------------------------------
    # Bot message
    # ----------------------------------------------------------

    cache_badge = (
        " 🔵 cached"
        if from_cache
        else ""
    )

    repair_badge = (
        f" 🔧 {repairs} repair"
        f"{'s' if repairs != 1 else ''}"
        if repairs > 0
        else ""
    )

    decomposed_badge = (
        " 🔀 multi-question"
        if decomposed
        else ""
    )

    latency_str = (
        f"{latency / 1000:.1f}s"
        if latency > 0
        else ""
    )

    bot_text = (
        answer_text
        or
        f"Found {row_count:,} result"
        f"{'s' if row_count != 1 else ''}."
    )

    total_tokens = response.get("total_tokens") or {}
    token_badge = (
        f" · 🎟️ {total_tokens.get('total', 0):,} tokens"
        if total_tokens.get("total")
        else ""
    )

    st.markdown(
        f'<div class="chat-row">'
        f'<div class="chat-avatar">✨</div>'
        f'<div>'
        f'<div class="chat-message-bot">{bot_text}</div>'
        f'<div class="chat-meta">'
        f'{latency_str}'
        f'{cache_badge}'
        f'{repair_badge}'
        f'{decomposed_badge}'
        f'{token_badge}'
        f'</div>'
        f'</div>'
        f'</div>',
        unsafe_allow_html=True
    )

    # ==========================================================
    # MULTI-QUESTION RESULTS
    # ==========================================================

    if sub_results:

        displayed_tables = 0

        for index, sr in enumerate(
            sub_results,
            start=1
        ):

            # --------------------------------------------------
            # Defensive normalization of each sub-result
            # --------------------------------------------------

            if not isinstance(sr, dict):
                continue

            sr_id = sr.get(
                "id",
                index
            )

            sr_sql = sr.get(
                "sql",
                ""
            ) or ""

            sr_error = sr.get(
                "error",
                ""
            ) or ""

            sr_rows = sr.get(
                "rows",
                []
            ) or []

            # Some result packaging may put the actual result
            # inside "result". Support that without changing
            # the backend.
            if not sr_rows and isinstance(
                sr.get("result"),
                dict
            ):

                result_obj = sr["result"]

                sr_rows = result_obj.get(
                    "rows",
                    []
                ) or []

                if not sr_sql:
                    sr_sql = result_obj.get(
                        "sql",
                        ""
                    ) or ""

                if not sr_error:
                    sr_error = result_obj.get(
                        "error",
                        ""
                    ) or ""

            # A sub-result may itself contain a single
            # dictionary row.
            if isinstance(sr_rows, dict):
                sr_rows = [sr_rows]

            if sr_error and not sr_rows:
                st.warning(
                    f"Answer {sr_id}: {sr_error}"
                )
                continue

            # --------------------------------------------------
            # ACTUAL TABLE RENDERING
            # --------------------------------------------------

            if sr_rows:

                displayed_tables += 1

                render_dataframe(
                    sr_rows,
                    label=f"Answer {sr_id}",
                    sql=sr_sql
                )

        # ------------------------------------------------------
        # Important: do NOT fall through to the single-result
        # renderer when sub_results exists.
        # ------------------------------------------------------

        if displayed_tables == 0:

            st.warning(
                "The backend returned multiple result sets, "
                "but no table rows were found in the response."
            )

        return

    # ==========================================================
    # SINGLE RESULT
    # ==========================================================

    if rows and row_count > 0:

        render_dataframe(
            rows,
            sql=sql
        )

        return

    # ==========================================================
    # EMPTY RESULT
    # ==========================================================

    if status == "success" and row_count == 0:

        st.info(
            "Query returned no results. "
            "Try rephrasing or check filters."
        )


# ── SIDEBAR ───────────────────────────────────────────────────
def render_sidebar():
    with st.sidebar:
        st.title(f"🔍 {APP_NAME}")
        st.markdown("---")

        st.markdown("**Session**")
        st.code(st.session_state.session_id, language=None)

        st.markdown("**Session Stats**")
        col1, col2 = st.columns(2)
        col1.metric("Queries", st.session_state.total_queries)
        if st.session_state.total_queries > 0:
            avg_latency = st.session_state.total_latency_ms / st.session_state.total_queries
            col2.metric("Avg latency", f"{avg_latency/1000:.1f}s")
        else:
            col2.metric("Avg latency", "—")

        st.markdown("---")

        st.markdown("**Token Usage**")
        usage = fetch_token_usage()
        st.markdown(
            f'<div class="token-hero">'
            f'<div class="token-hero-label">Today</div>'
            f'<div class="token-hero-value">{usage.get("today", 0):,}</div>'
            f'<div class="token-hero-sub">'
            f'Last query: {st.session_state.last_query_tokens:,} tokens'
            f'</div>'
            f'</div>'
            f'<div class="token-grid">'
            f'<div class="token-card">'
            f'<div class="token-card-label">This Week</div>'
            f'<div class="token-card-value">{usage.get("this_week", 0):,}</div>'
            f'</div>'
            f'<div class="token-card">'
            f'<div class="token-card-label">This Month</div>'
            f'<div class="token-card-value">{usage.get("this_month", 0):,}</div>'
            f'</div>'
            f'<div class="token-card">'
            f'<div class="token-card-label">Avg / Query</div>'
            f'<div class="token-card-value">{usage.get("avg_per_query", 0):,}</div>'
            f'</div>'
            f'<div class="token-card">'
            f'<div class="token-card-label">This Session</div>'
            f'<div class="token-card-value">{st.session_state.total_queries:,} qs</div>'
            f'</div>'
            f'</div>',
            unsafe_allow_html=True
        )

        st.markdown("---")

        if st.button("🆕 New Conversation", use_container_width=True):
            st.session_state.messages = []
            st.session_state.session_id = str(uuid.uuid4())[:8]
            st.session_state.total_queries = 0
            st.session_state.total_latency_ms = 0.0
            st.rerun()

        st.markdown("---")

        st.markdown("**Example Questions**")
        examples_env = os.getenv("EXAMPLE_QUESTIONS", "")
        if examples_env:
            examples = [e.strip() for e in examples_env.split("|") if e.strip()]
        else:
            examples = []
        for ex in examples:
            if st.button(ex, use_container_width=True, key=f"ex_{hash(ex)}"):
                st.session_state["prefill_question"] = ex
                st.rerun()

        st.markdown("---")

        if st.button("🏥 Check Health", use_container_width=True):
            try:
                r = requests.get(f"{BACKEND_URL}/health", timeout=5)
                health = r.json()
                for svc, status in health.items():
                    if svc not in ("status", "timestamp"):
                        icon = "✅" if status == "healthy" else "⚠️"
                        st.caption(f"{icon} {svc}: {status}")
            except Exception as e:
                st.error(f"Backend unreachable: {e}")


# ── BUSINESS TAB ──────────────────────────────────────────────
def render_business_tab():
    for msg in st.session_state.messages:
        if msg["role"] == "user":
            render_user_message(msg["content"])
        else:
            render_bot_response(msg["response"], msg.get("question", ""))

    prefill = st.session_state.pop("prefill_question", "")
    user_input = st.chat_input("Ask anything about your data...", key="chat_input")
    question = user_input or prefill

    if question:
        st.session_state.messages.append({"role": "user", "content": question})
        render_user_message(question)

        with st.spinner("Thinking..."):
            response = call_backend(question, st.session_state.session_id)

        st.session_state.messages.append({
            "role": "assistant",
            "response": response,
            "question": question
        })

        st.session_state.total_queries += 1
        st.session_state.total_latency_ms += response.get("total_latency_ms", 0)
        st.session_state.last_query_tokens = (
            (response.get("total_tokens") or {}).get("total", 0)
        )

        if response.get("session_id"):
            st.session_state.session_id = response["session_id"]

        render_bot_response(response, question)
        st.rerun()


# ── ANALYST TAB — ER DIAGRAM ────────────────────────────────────
DOMAIN_COLORS = [
    "#8b5cf6", "#3b82f6", "#06b6d4", "#f59e0b",
    "#ec4899", "#10b981", "#f43f5e", "#84cc16",
]


def fetch_schema_graph() -> dict:
    """Best-effort fetch of the schema graph for the ER diagram."""
    try:
        r = requests.get(f"{BACKEND_URL}/schema/graph", timeout=10)
        r.raise_for_status()
        return r.json()
    except Exception as e:
        return {"nodes": [], "edges": [], "domains": [], "error": str(e)}


def _build_diagram_html(graph: dict) -> str:
    """
    Self-contained ER diagram: Cytoscape.js (force-directed layout,
    domain-colored table nodes) + the cytoscape-node-html-label
    extension so each table renders as a real HTML card with a
    per-column row. Column descriptions show on hover via a pure-CSS
    tooltip (no JS re-binding needed on re-render). Click a table to
    highlight its direct relationships. Search box filters/fits to
    matching tables. Everything ships in the payload up front — no
    further backend calls happen on hover.
    """
    domain_color_by_id = {
        d["id"]: DOMAIN_COLORS[i % len(DOMAIN_COLORS)]
        for i, d in enumerate(graph.get("domains", []))
    }

    elements = []
    for node in graph.get("nodes", []):
        elements.append({
            "data": {
                "id": node["id"],
                "title": node.get("title", node["id"]),
                "domain": node.get("domain", ""),
                "color": domain_color_by_id.get(node.get("domain", ""), "#6b7280"),
                "summary": node.get("summary", ""),
                "grain": node.get("grain", ""),
                "columns": node.get("columns", []),
            }
        })
    for edge in graph.get("edges", []):
        elements.append({
            "data": {
                "id": f"{edge['source']}__{edge['target']}",
                "source": edge["source"],
                "target": edge["target"],
                "condition": edge.get("condition", ""),
            }
        })

    legend_items = "".join(
        f'<div class="er-legend-item">'
        f'<span class="er-legend-dot" style="background:{domain_color_by_id.get(d["id"], "#6b7280")}"></span>'
        f'{d["title"]}</div>'
        for d in graph.get("domains", [])
    )

    # Guard against a stray "</script" inside any curated text breaking
    # out of the embedded <script> block.
    elements_json = json.dumps(elements).replace("</", "<\\/")

    return f"""
<style>
  html, body {{ margin:0; padding:0; height:100%; background:#0b0f17; font-family: Inter, sans-serif; }}
  #er-wrap {{ position: relative; width: 100%; height: 100%; }}
  #er-canvas {{ position: absolute; top:0; left:0; right:0; bottom:0; }}
  #er-toolbar {{
    position: absolute; top: 10px; left: 10px; z-index: 20;
    display: flex; gap: 6px; align-items: center;
  }}
  #er-search {{
    background: #141a24; border: 1px solid rgba(255,255,255,0.12);
    color: #e6e9ef; border-radius: 8px; padding: 6px 10px;
    font-size: 12px; width: 200px; outline: none;
  }}
  .er-btn {{
    background: #141a24; border: 1px solid rgba(255,255,255,0.12);
    color: #e6e9ef; border-radius: 8px; width: 28px; height: 28px;
    cursor: pointer; font-size: 14px;
  }}
  .er-btn:hover {{ background: #1c2333; }}
  #er-zoom-label {{
    color: #7d8597; font-size: 11px; margin-left: 2px; min-width: 34px;
  }}
  #er-legend {{
    position: absolute; bottom: 10px; left: 10px; z-index: 20;
    background: rgba(20,26,36,0.9); border: 1px solid rgba(255,255,255,0.1);
    border-radius: 10px; padding: 8px 10px; max-width: 220px;
    max-height: 180px; overflow-y: auto;
  }}
  .er-legend-item {{
    display: flex; align-items: center; gap: 6px;
    font-size: 10px; color: #cbd5e1; padding: 2px 0;
  }}
  .er-legend-dot {{
    width: 9px; height: 9px; border-radius: 50%; flex: 0 0 9px;
  }}
  .er-table-card {{
    background: #141a24; border-radius: 8px; width: 210px;
    font-size: 11px; color: #e6e9ef;
    box-shadow: 0 4px 12px rgba(0,0,0,0.45);
  }}
  .er-table-header {{
    color: #0b0f17; font-weight: 700; padding: 6px 8px;
    border-radius: 8px 8px 0 0; font-size: 12px;
  }}
  .er-table-body {{ padding: 2px 0; }}
  .er-col-row {{
    position: relative; display: flex; justify-content: space-between;
    gap: 6px; padding: 3px 8px; border-bottom: 1px solid rgba(255,255,255,0.05);
  }}
  .er-col-name {{ color: #cbd5e1; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }}
  .er-col-key {{ color: #7d8597; font-size: 9px; white-space: nowrap; flex: 0 0 auto; }}
  .er-col-tooltip {{
    display: none; position: absolute; left: 100%; top: 0; margin-left: 6px;
    background: #1c2333; border: 1px solid rgba(255,255,255,0.15);
    border-radius: 6px; padding: 6px 8px; width: 190px; font-size: 10px;
    color: #e6e9ef; z-index: 999; box-shadow: 0 4px 14px rgba(0,0,0,0.55);
  }}
  .er-col-row:hover {{ background: rgba(255,255,255,0.06); }}
  .er-col-row:hover .er-col-tooltip {{ display: block; }}
</style>
<div id="er-wrap">
  <div id="er-toolbar">
    <input id="er-search" placeholder="Search tables..." />
    <button class="er-btn" id="er-zoom-in" title="Zoom in">+</button>
    <button class="er-btn" id="er-zoom-out" title="Zoom out">−</button>
    <button class="er-btn" id="er-fit" title="Fit to screen">⤢</button>
    <span id="er-zoom-label">100%</span>
  </div>
  <div id="er-canvas"></div>
  <div id="er-legend">{legend_items}</div>
</div>
<script src="https://unpkg.com/cytoscape@3.30.2/dist/cytoscape.min.js"></script>
<script src="https://unpkg.com/cytoscape-node-html-label@1.2.2/dist/cytoscape-node-html-label.min.js"></script>
<script>
  const elements = {elements_json};

  function escapeHtml(s) {{
    return (s || "").replace(/[&<>"']/g, c => ({{
      "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"
    }})[c]);
  }}

  function tableCardHtml(data) {{
    const rows = (data.columns || []).map(c => `
      <div class="er-col-row">
        <span class="er-col-name">${{escapeHtml(c.name)}}</span>
        <span class="er-col-key">${{escapeHtml(c.key || c.type || "")}}</span>
        ${{c.description ? `<div class="er-col-tooltip">${{escapeHtml(c.description)}}</div>` : ""}}
      </div>`).join("");
    return `
      <div class="er-table-card">
        <div class="er-table-header" style="background:${{data.color}}">${{escapeHtml(data.title)}}</div>
        <div class="er-table-body">${{rows}}</div>
      </div>`;
  }}

  // Cards render with real HTML content whose height varies with column
  // count (header ~26px + ~20px per column row). The layout engine only
  // sees the plain node box, so give it a height estimate that matches
  // the real card — otherwise cose's collision math thinks tall cards
  // are tiny and lets them overlap heavily.
  function cardHeight(ele) {{
    const n = (ele.data('columns') || []).length;
    return 30 + n * 20;
  }}

  const cy = cytoscape({{
    container: document.getElementById('er-canvas'),
    elements: elements,
    style: [
      {{ selector: 'node', style: {{
          'background-opacity': 0, 'width': 210, 'height': cardHeight,
          'shape': 'round-rectangle'
      }}}},
      {{ selector: 'edge', style: {{
          'width': 1.5, 'line-color': 'rgba(255,255,255,0.18)',
          'curve-style': 'bezier', 'target-arrow-shape': 'none'
      }}}},
      {{ selector: '.er-dimmed', style: {{ 'opacity': 0.15 }}}},
      {{ selector: '.er-highlighted', style: {{
          'line-color': '#8b5cf6', 'width': 3, 'opacity': 1
      }}}},
      {{ selector: 'node.er-search-match', style: {{
          'border-width': 3, 'border-color': '#facc15'
      }}}}
    ],
    layout: {{
      name: 'cose', animate: false, padding: 80,
      nodeRepulsion: 40000, idealEdgeLength: 220,
      nodeOverlap: 40, componentSpacing: 120,
      nestingFactor: 5, gravity: 40
    }},
    // Google-Maps-style interaction: drag always pans (no accidental
    // box-select), scroll always zooms toward the cursor, and zoom is
    // bounded so you can't scroll into an unreadable speck or an
    // infinitely-zoomed-out blank canvas.
    userZoomingEnabled: true,
    userPanningEnabled: true,
    boxSelectionEnabled: false,
    autoungrabify: true,
    minZoom: 0.15,
    maxZoom: 3,
    wheelSensitivity: 0.25
  }});

  cy.nodeHtmlLabel([{{
    query: 'node',
    tpl: tableCardHtml
  }}]);

  cy.on('layoutstop', () => cy.fit(undefined, 40));

  cy.on('tap', 'node', function(evt) {{
    const node = evt.target;
    const neighborhood = node.closedNeighborhood();
    cy.elements().difference(neighborhood).addClass('er-dimmed').removeClass('er-highlighted');
    neighborhood.removeClass('er-dimmed');
    node.connectedEdges().addClass('er-highlighted');
  }});

  cy.on('tap', function(evt) {{
    if (evt.target === cy) {{
      cy.elements().removeClass('er-dimmed').removeClass('er-highlighted');
    }}
  }});

  // Double-click/double-tap to zoom in, centered on the click point —
  // the same gesture Google Maps uses. Double-clicking a table zooms
  // in on it specifically; double-clicking empty canvas zooms in on
  // that spot.
  cy.on('dbltap', function(evt) {{
    const target = evt.target === cy ? null : evt.target;
    const position = target ? target.position() : evt.position;
    const nextZoom = Math.min(cy.maxZoom(), cy.zoom() * 1.6);
    cy.animate({{ zoom: nextZoom, center: {{ eles: undefined, position }} }}, {{ duration: 200 }});
  }});

  const zoomLabel = document.getElementById('er-zoom-label');
  function updateZoomLabel() {{
    if (zoomLabel) zoomLabel.textContent = Math.round(cy.zoom() * 100) + '%';
  }}
  cy.on('zoom', updateZoomLabel);
  cy.on('layoutstop', updateZoomLabel);

  document.getElementById('er-search').addEventListener('input', function(e) {{
    const q = e.target.value.trim().toLowerCase();
    cy.nodes().removeClass('er-search-match');
    if (!q) {{ return; }}
    const matches = cy.nodes().filter(n => n.data('title').toLowerCase().includes(q));
    matches.addClass('er-search-match');
    if (matches.length > 0) {{ cy.animate({{ fit: {{ eles: matches, padding: 80 }} }}, {{ duration: 250 }}); }}
  }});

  document.getElementById('er-zoom-in').addEventListener('click', () => {{
    cy.animate({{ zoom: Math.min(cy.maxZoom(), cy.zoom() * 1.4) }}, {{ duration: 150 }});
  }});
  document.getElementById('er-zoom-out').addEventListener('click', () => {{
    cy.animate({{ zoom: Math.max(cy.minZoom(), cy.zoom() / 1.4) }}, {{ duration: 150 }});
  }});
  document.getElementById('er-fit').addEventListener('click', () => {{
    cy.animate({{ fit: {{ eles: cy.elements(), padding: 40 }} }}, {{ duration: 250 }});
  }});
</script>
"""


def init_analyst_session():
    if "analyst_session_id" not in st.session_state:
        st.session_state.analyst_session_id = None
    if "analyst_messages" not in st.session_state:
        st.session_state.analyst_messages = []
    if "analyst_pending" not in st.session_state:
        st.session_state.analyst_pending = None


def analyst_preview_call(question: str, session_id) -> dict:
    try:
        r = requests.post(
            f"{BACKEND_URL}/analyst/preview",
            json={"question": question, "session_id": session_id},
            timeout=120
        )
        r.raise_for_status()
        return r.json()
    except requests.exceptions.Timeout:
        return {"status": "error", "error_message": "The request took too long and timed out. Please try again."}
    except requests.exceptions.ConnectionError:
        return {"status": "error", "error_message": f"Can't reach the backend at {BACKEND_URL}."}
    except Exception as e:
        return {"status": "error", "error_message": f"Something went wrong: {e}"}


def analyst_apply_call(payload: dict) -> dict:
    try:
        r = requests.post(f"{BACKEND_URL}/analyst/apply", json=payload, timeout=600)
        r.raise_for_status()
        return r.json()
    except requests.exceptions.Timeout:
        return {"status": "error", "error_message": "Applying the change took too long and timed out."}
    except requests.exceptions.ConnectionError:
        return {"status": "error", "error_message": f"Can't reach the backend at {BACKEND_URL}."}
    except Exception as e:
        return {"status": "error", "error_message": f"Something went wrong: {e}"}


def render_analyst_message(role: str, content: str):
    if role == "user":
        render_user_message(content)
    else:
        st.markdown(
            f'<div class="chat-row">'
            f'<div class="chat-avatar">🛠️</div>'
            f'<div class="chat-message-bot" style="max-width:92%;">{content}</div>'
            f'</div>',
            unsafe_allow_html=True
        )


def render_analyst_response(resp: dict):
    if resp.get("status") == "error" or resp.get("error_message") and resp.get("intent") != "compute_preview":
        error_msg = resp.get("error_message", "Something went wrong.")
        st.markdown(
            f'<div class="chat-row"><div class="chat-avatar">⚠️</div>'
            f'<div class="chat-message-error">{error_msg}</div></div>',
            unsafe_allow_html=True
        )
        return

    intent = resp.get("intent")
    explanation = resp.get("explanation", "")
    render_analyst_message("assistant", explanation or "Here's what I found.")

    if intent == "compute_preview":
        if resp.get("error_message"):
            st.warning(resp["error_message"])
        elif resp.get("rows"):
            render_dataframe(resp["rows"], sql=resp.get("sql"))
        elif resp.get("sql"):
            st.info("Query ran successfully but returned no rows.")
            with st.expander("📝 View SQL", expanded=False):
                st.code(resp["sql"], language="sql")

    elif intent in ("create_table", "add_column", "drop"):
        if resp.get("ddl"):
            with st.expander("📝 View SQL", expanded=True):
                st.code(resp["ddl"], language="sql")
        for w in resp.get("warnings", []) or []:
            st.warning(w)
        if not resp.get("ddl_valid"):
            st.error(resp.get("guard_message") or "This change can't be applied as generated.")

    elif intent == "describe":
        if resp.get("summary") or resp.get("grain"):
            if resp.get("summary"):
                st.markdown(f"**Summary:** {resp['summary']}")
            if resp.get("grain"):
                st.markdown(f"**Grain:** {resp['grain']}")
        if resp.get("columns"):
            render_dataframe(resp["columns"], label="Columns")
        if resp.get("anchors"):
            render_dataframe(resp["anchors"], label="Known value meanings (Qdrant)")

    elif intent == "update_metadata":
        st.markdown(f"**Current:** {resp.get('current_value') or '_(empty)_'}")
        st.markdown(f"**New:** {resp.get('metadata_value') or ''}")


def render_pending_action():
    pending = st.session_state.analyst_pending
    if not pending:
        return

    st.markdown("---")
    st.markdown("**Ready to apply?**")

    if pending["kind"] == "attach_view":
        col1, col2 = st.columns([3, 1])
        view_name = col1.text_input(
            "View name",
            value=pending.get("default_view_name", "analyst_view"),
            key=f"view_name_{id(pending)}"
        )
        if col2.button("✅ Attach as View", use_container_width=True, key=f"attach_{id(pending)}"):
            with st.spinner("Creating view and syncing schema..."):
                result = analyst_apply_call({
                    "action": "create_view",
                    "view_name": view_name,
                    "preview_sql": pending["preview_sql"],
                })
            _handle_apply_result(result)

    elif pending["kind"] == "execute_ddl":
        metadata_questions = pending.get("metadata_questions") or []
        metadata_answers = {}
        if metadata_questions:
            st.markdown(
                "**Before this goes live** — a few quick questions so this table "
                "can actually be found and queried correctly later "
                "(this is what feeds the schema search index):"
            )
            for q in metadata_questions:
                metadata_answers[q["key"]] = st.text_input(
                    q["question"], key=f"meta_{id(pending)}_{q['key']}"
                )

        if pending.get("is_drop"):
            typed = st.text_input(
                f"Type '{pending['table_name']}' to confirm deletion",
                key=f"confirm_{id(pending)}"
            )
            confirmed = typed == pending["table_name"]
            if st.button(
                "🗑️ Confirm & Apply", type="primary", disabled=not confirmed,
                key=f"apply_{id(pending)}"
            ):
                with st.spinner("Applying change..."):
                    result = analyst_apply_call({
                        "action": "execute_ddl",
                        "ddl": pending["ddl"],
                        "table_name": pending["table_name"],
                        "confirm_name": typed,
                    })
                _handle_apply_result(result)
        else:
            if st.button("✅ Confirm & Apply", key=f"apply_{id(pending)}"):
                with st.spinner("Applying change and syncing schema..."):
                    result = analyst_apply_call({
                        "action": "execute_ddl",
                        "ddl": pending["ddl"],
                        "table_name": pending["table_name"],
                        "metadata_answers": metadata_answers,
                    })
                _handle_apply_result(result)

    elif pending["kind"] == "update_metadata":
        st.markdown(f"**Current:** {pending.get('current_value') or '_(empty)_'}")
        st.markdown(f"**New:** {pending.get('metadata_value') or ''}")
        if st.button("✅ Confirm & Apply", key=f"apply_{id(pending)}"):
            with st.spinner("Updating metadata..."):
                result = analyst_apply_call({
                    "action": "update_metadata",
                    "table_name": pending["table_name"],
                    "column_name": pending.get("column_name"),
                    "metadata_field": pending["metadata_field"],
                    "metadata_value": pending["metadata_value"],
                    "literal_value": pending.get("literal_value"),
                })
            _handle_apply_result(result)

    if st.button("Cancel", key=f"cancel_{id(pending)}"):
        st.session_state.analyst_pending = None
        st.rerun()


def _handle_apply_result(result: dict):
    if result.get("status") == "success":
        st.session_state.analyst_pending = None
        st.session_state.analyst_messages.append({
            "role": "assistant",
            "response": {"intent": "applied", "explanation": f"✅ {result.get('message', 'Done.')}"}
        })
        st.rerun()
    else:
        st.error(result.get("error_message", "Failed to apply the change."))


def render_analyst_tab():
    init_analyst_session()
    left, right = st.columns([1, 1])

    with left:
        st.markdown("**Schema Explorer**")
        graph = fetch_schema_graph()
        if graph.get("error") or not graph.get("nodes"):
            st.warning(
                "Couldn't load the schema diagram right now. "
                "Check that the backend is running and try again."
            )
        else:
            components.html(_build_diagram_html(graph), height=650, scrolling=False)

    with right:
        st.markdown("**Schema Assistant**")

        with st.container(height=650, border=False):
            for msg in st.session_state.analyst_messages:
                if msg["role"] == "user":
                    render_analyst_message("user", msg["content"])
                else:
                    render_analyst_response(msg["response"])

            render_pending_action()

        question = st.chat_input(
            "Describe a table, column, or view change...", key="analyst_chat_input"
        )
        if question:
            st.session_state.analyst_messages.append({"role": "user", "content": question})

            with st.spinner("Thinking..."):
                resp = analyst_preview_call(question, st.session_state.analyst_session_id)

            if resp.get("session_id"):
                st.session_state.analyst_session_id = resp["session_id"]

            st.session_state.analyst_messages.append({"role": "assistant", "response": resp})

            intent = resp.get("intent")
            if intent == "compute_preview" and resp.get("sql") and not resp.get("error_message"):
                st.session_state.analyst_pending = {
                    "kind": "attach_view",
                    "preview_sql": resp["sql"],
                    # Generated once here, not on every render — a fresh
                    # random default on each rerun was clobbering the
                    # analyst's typed edits to this field.
                    "default_view_name": f"analyst_view_{uuid.uuid4().hex[:6]}",
                }
            elif intent in ("create_table", "add_column", "drop") and resp.get("ddl_valid"):
                st.session_state.analyst_pending = {
                    "kind": "execute_ddl",
                    "ddl": resp["ddl"],
                    "table_name": resp.get("table_name"),
                    "is_drop": intent == "drop",
                    "metadata_questions": resp.get("metadata_questions", []),
                }
            elif intent == "update_metadata" and not resp.get("error_message"):
                st.session_state.analyst_pending = {
                    "kind": "update_metadata",
                    "table_name": resp.get("table_name"),
                    "column_name": resp.get("column_name"),
                    "metadata_field": resp.get("metadata_field"),
                    "metadata_value": resp.get("metadata_value"),
                    "literal_value": resp.get("literal_value"),
                    "current_value": resp.get("current_value"),
                }
            else:
                st.session_state.analyst_pending = None

            st.rerun()


# ── MAIN APP ──────────────────────────────────────────────────
def main():
    init_session()
    render_sidebar()

    st.markdown(f"### {APP_NAME}")

    business_tab, analyst_tab = st.tabs(["💬 Business", "🛠️ Technical"])

    with business_tab:
        render_business_tab()

    with analyst_tab:
        render_analyst_tab()


if __name__ == "__main__":
    main()
