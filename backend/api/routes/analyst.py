"""
Analyst Routes — NL-Driven Schema Editing
============================================
A separate, parallel flow from the read-only Business /query pipeline
— reusing its infrastructure (LLM client, connection pool, guardrails,
session memory, schema cache invalidation) but never its SELECT-only
execution path, since this flow deliberately CAN mutate the schema.

POST /analyst/preview
  Natural-language request -> either:
    - a live query preview (compute_preview intent: reuses the exact
      same SELECT-only pipeline as the Business tab —
      pipeline/executor.py::execute_sub_question — since an aggregated
      "column" request is just a normal analytical question until the
      analyst decides to attach it), or
    - a proposed DDL statement to review (create_table/add_column/drop
      intents), never executed here.

POST /analyst/apply
  Executes a DDL statement the analyst has explicitly confirmed, after
  re-validating it through ddl_guard.py and running pre-checks (FK
  references for DROP, row-count warning for generated columns). On
  success, triggers the Track A (schema_index.json) and Track B
  (Qdrant) resync so the change is immediately visible without a
  backend restart.

GET /analyst/history/{session_id}
  Reuses memory/session.py as-is — analyst conversations live in the
  same Redis session store as Business chats, just under a
  "analyst-" prefixed session_id so the two never collide.
"""

import logging
import uuid
from typing import Dict, Optional

from backend.config.settings import get_settings
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

router = APIRouter()
logger = logging.getLogger(__name__)


class AnalystPreviewRequest(BaseModel):
    question: str
    session_id: Optional[str] = None
    user_id: Optional[str] = None


class AnalystApplyRequest(BaseModel):
    action: str  # "execute_ddl" | "create_view" | "update_metadata"
    ddl: Optional[str] = None
    table_name: Optional[str] = None
    view_name: Optional[str] = None
    preview_sql: Optional[str] = None
    confirm_name: Optional[str] = None  # must match table_name for DROP
    metadata_answers: Optional[Dict[str, str]] = None
    # update_metadata only:
    column_name: Optional[str] = None
    metadata_field: Optional[str] = None
    metadata_value: Optional[str] = None
    literal_value: Optional[str] = None
    session_id: Optional[str] = None
    user_id: Optional[str] = None


def _analyst_session_id(raw: Optional[str]) -> str:
    if raw and raw.startswith("analyst-"):
        return raw
    return f"analyst-{uuid.uuid4().hex[:8]}"


@router.post("/analyst/preview")
async def analyst_preview(body: AnalystPreviewRequest):
    from backend.analyst.ddl_generator import classify_and_generate
    from backend.guardrails.input_guard import validate_input
    from backend.memory.session import append_turn, get_conversation_history
    from backend.pipeline.error_messages import translate_pipeline_error

    settings = await get_settings()
    user_id = body.user_id or "local-dev-user"
    session_id = _analyst_session_id(body.session_id)

    is_valid, error_msg = await validate_input(body.question, settings)
    if not is_valid:
        return {
            "status": "error",
            "session_id": session_id,
            "error_message": error_msg,
        }

    history = await get_conversation_history(user_id, session_id, settings, max_turns=10)

    result = await classify_and_generate(body.question, history, settings)
    intent = result["intent"]

    response = {
        "status": "success",
        "session_id": session_id,
        "intent": intent,
        "explanation": result.get("explanation", ""),
    }

    if intent == "compute_preview":
        from backend.pipeline.executor import execute_sub_question

        preview = await execute_sub_question(body.question, {}, settings, span=None)
        preview_error = preview.get("error") or ""
        is_real_failure = bool(preview_error) and preview_error != "No results" and preview.get("row_count", 0) == 0

        response.update({
            "sql": preview.get("sql"),
            "rows": preview.get("rows", []),
            "row_count": preview.get("row_count", 0),
            "error_message": translate_pipeline_error(preview_error) if is_real_failure else None,
        })

        await append_turn(
            user_id=user_id, session_id=session_id,
            question=body.question,
            answer_text=result.get("explanation", ""),
            sql=preview.get("sql"),
            rows=preview.get("rows", []),
            row_count=preview.get("row_count", 0),
            turn_id=str(uuid.uuid4())[:8],
            settings=settings
        )

    elif intent in ("create_table", "add_column", "drop"):
        from backend.analyst.ddl_guard import validate_ddl
        from backend.analyst.schema_sync import check_inbound_references, introspect_table

        ddl = result.get("ddl") or ""
        table_name = result.get("table_name")

        allowed_tables = [table_name] if table_name and intent != "create_table" else None
        is_valid_ddl, guard_msg = validate_ddl(ddl, allowed_tables) if ddl else (False, "No DDL generated")

        warnings = []
        if intent == "drop" and table_name:
            referenced_by = await check_inbound_references(table_name, settings)
            if referenced_by:
                warnings.append(
                    f"'{table_name}' is referenced by: {', '.join(referenced_by)}. "
                    f"Dropping it may break queries against those tables."
                )

        if intent == "add_column" and "GENERATED" in ddl.upper() and table_name:
            info = await introspect_table(table_name, settings)
            if info is None:
                is_valid_ddl, guard_msg = False, f"Table '{table_name}' does not exist."

        response.update({
            "ddl": ddl,
            "table_name": table_name,
            "column_name": result.get("column_name"),
            "ddl_valid": is_valid_ddl,
            "guard_message": None if is_valid_ddl else guard_msg,
            "warnings": warnings,
            "requires_typed_confirmation": intent == "drop",
            # Only populated for create_table — see ddl_generator.py.
            # Answers to these flow back on /analyst/apply as
            # metadata_answers and become the AUTHORITATIVE summary/
            # grain/column descriptions synced into the PageIndex tree,
            # overriding the LLM's best-guess draft wherever answered.
            "metadata_questions": result.get("metadata_questions", []),
        })

    elif intent == "describe":
        from backend.retrieval.track_a import fetch_schema_from_cosmos, get_table_node

        table_name = result.get("table_name")
        column_name = result.get("column_name")
        response["ddl"] = None
        response["table_name"] = table_name
        response["column_name"] = column_name

        tree = await fetch_schema_from_cosmos(settings)
        node = get_table_node(tree, table_name) if table_name else None

        if node is None:
            response["error_message"] = (
                f"Couldn't find a table called '{table_name}'." if table_name
                else "I couldn't tell which table you meant — could you name it?"
            )
        else:
            raw_columns = node.get("columns", {})
            raw_columns = raw_columns if isinstance(raw_columns, dict) else {}

            if column_name:
                match_key = next((k for k in raw_columns if k.lower() == column_name.lower()), None)
                selected = {match_key: raw_columns[match_key]} if match_key else {}
            else:
                selected = raw_columns

            response.update({
                "summary": node.get("summary", ""),
                "grain": node.get("grain", ""),
                "columns": [
                    {
                        "column": col_name,
                        "type": col_info.get("type", "") if isinstance(col_info, dict) else "",
                        "key": col_info.get("key", "") if isinstance(col_info, dict) else "",
                        "description": col_info.get("description", "") if isinstance(col_info, dict) else "",
                    }
                    for col_name, col_info in selected.items()
                ],
            })

            # Qdrant anchors resolve "what does this value/column mean" for
            # a specific column — not fetched for whole-table describes,
            # where it would just be noise.
            if column_name:
                from backend.retrieval.track_b import resolve_semantic_anchors

                anchors = await resolve_semantic_anchors(
                    body.question, settings, relevant_tables=[table_name], span=None
                )
                response["anchors"] = anchors

        await append_turn(
            user_id=user_id, session_id=session_id,
            question=body.question,
            answer_text=result.get("explanation", ""),
            sql=None,
            rows=[],
            row_count=0,
            turn_id=str(uuid.uuid4())[:8],
            settings=settings
        )

    elif intent == "update_metadata":
        from backend.analyst.schema_sync import find_table_node, get_qdrant_anchor

        table_name = result.get("table_name")
        column_name = result.get("column_name")
        metadata_field = result.get("metadata_field")
        metadata_value = result.get("metadata_value")
        literal_value = result.get("literal_value")

        response["ddl"] = None
        response.update({
            "table_name": table_name,
            "column_name": column_name,
            "metadata_field": metadata_field,
            "metadata_value": metadata_value,
            "literal_value": literal_value,
        })

        valid_fields = {"table_summary", "table_grain", "col_description", "qdrant_meaning"}
        if not table_name or metadata_field not in valid_fields or not metadata_value:
            response["error_message"] = (
                "I couldn't tell exactly what to change — name the table and "
                "either the summary, the grain, a column's description, or "
                "what a specific value should mean."
            )
        elif metadata_field == "col_description" and not column_name:
            response["error_message"] = "Which column's description should I change?"
        elif metadata_field == "qdrant_meaning" and not (column_name and literal_value):
            response["error_message"] = (
                "I need the column and the exact existing value to redefine its meaning."
            )
        elif metadata_field == "qdrant_meaning":
            anchor = await get_qdrant_anchor(table_name, column_name, literal_value, settings)
            if anchor is None:
                response["error_message"] = (
                    f"No existing Qdrant anchor found for {table_name}.{column_name} "
                    f"= '{literal_value}' — it must already have a semantic anchor "
                    f"before its meaning can be redefined."
                )
            else:
                response["current_value"] = anchor.get("resolved_description", "")
        else:
            node = find_table_node(table_name)
            if node is None:
                response["error_message"] = f"Couldn't find a table called '{table_name}'."
            elif metadata_field == "col_description":
                columns = node.get("columns", {}) if isinstance(node.get("columns"), dict) else {}
                match_key = next((k for k in columns if k.lower() == column_name.lower()), None)
                if not match_key:
                    response["error_message"] = f"Column '{column_name}' not found on '{table_name}'."
                else:
                    response["current_value"] = (columns[match_key] or {}).get("description", "")
            elif metadata_field == "table_summary":
                response["current_value"] = node.get("summary", "")
            elif metadata_field == "table_grain":
                response["current_value"] = node.get("grain", "")

    else:
        response["ddl"] = None

    return response


@router.post("/analyst/apply")
async def analyst_apply(body: AnalystApplyRequest):
    from backend.analyst.ddl_guard import validate_ddl
    from backend.analyst.schema_sync import (
        check_inbound_references,
        remove_from_schema_tree,
        remove_qdrant_anchors,
        sync_qdrant_anchors,
        sync_schema_tree,
    )
    from backend.execution.ddl_executor import execute_ddl, execute_drop_with_backup
    from backend.pipeline.error_messages import translate_pipeline_error

    settings = await get_settings()

    if body.action == "update_metadata":
        from backend.analyst.schema_sync import update_metadata_field, update_qdrant_anchor_meaning

        if not body.table_name or not body.metadata_field or not body.metadata_value:
            raise HTTPException(status_code=400, detail="table_name, metadata_field, and metadata_value are required")

        if body.metadata_field == "qdrant_meaning":
            if not body.column_name or not body.literal_value:
                raise HTTPException(status_code=400, detail="column_name and literal_value are required for qdrant_meaning")
            success, error = await update_qdrant_anchor_meaning(
                body.table_name, body.column_name, body.literal_value, body.metadata_value, settings
            )
        else:
            success, error = update_metadata_field(
                body.table_name, body.metadata_field, body.metadata_value, body.column_name
            )

        if not success:
            return {"status": "error", "error_message": error}
        return {
            "status": "success",
            "message": f"Updated {body.metadata_field.replace('_', ' ')} for '{body.table_name}'.",
            "table_name": body.table_name,
        }

    if body.action == "create_view":
        if not body.view_name or not body.preview_sql:
            raise HTTPException(status_code=400, detail="view_name and preview_sql are required")
        ddl = f"CREATE VIEW {body.view_name} AS {body.preview_sql}"
        table_name = None  # new view — nothing to restrict the guard's allowlist to
        sync_target = body.view_name
    elif body.action == "execute_ddl":
        if not body.ddl:
            raise HTTPException(status_code=400, detail="ddl is required")
        ddl = body.ddl
        table_name = body.table_name
        sync_target = body.table_name
    else:
        raise HTTPException(status_code=400, detail=f"Unknown action: {body.action}")

    is_drop = ddl.strip().upper().startswith("DROP")
    allowed_tables = [table_name] if table_name else None

    is_valid, guard_msg = validate_ddl(ddl, allowed_tables)
    if not is_valid:
        return {"status": "error", "error_message": guard_msg}

    if is_drop and table_name:
        if body.confirm_name != table_name:
            return {
                "status": "error",
                "error_message": "Confirmation name doesn't match the table being dropped.",
            }
        referenced_by = await check_inbound_references(table_name, settings)
        if referenced_by:
            return {
                "status": "error",
                "error_message": (
                    f"Cannot drop '{table_name}' — referenced by: "
                    f"{', '.join(referenced_by)}."
                ),
            }
        success, error, backup_name = await execute_drop_with_backup(ddl, table_name, settings)
        if not success:
            return {"status": "error", "error_message": translate_pipeline_error(error)}

        await remove_from_schema_tree(table_name, settings)
        await remove_qdrant_anchors(table_name, settings)

        return {
            "status": "success",
            "message": f"Dropped '{table_name}'. Data backed up to '{backup_name}'.",
            "backup_table": backup_name,
        }

    success, error = await execute_ddl(ddl, settings)
    if not success:
        return {"status": "error", "error_message": translate_pipeline_error(error)}

    sync_result = None
    if sync_target:
        try:
            sync_result = await sync_schema_tree(
                sync_target, settings, analyst_metadata=body.metadata_answers
            )
            await sync_qdrant_anchors(sync_target, settings)
        except Exception as e:
            logger.warning(f"Post-DDL sync failed for {sync_target} (DDL already applied): {e}")

    return {
        "status": "success",
        "message": "Change applied successfully.",
        "table_name": sync_target,
        "synced_node": sync_result,
    }


@router.get("/analyst/history/{session_id}")
async def analyst_history(session_id: str, user_id: str = "local-dev-user"):
    from backend.memory.session import get_conversation_history

    settings = await get_settings()
    history = await get_conversation_history(user_id, session_id, settings)
    return {"session_id": session_id, "user_id": user_id, "history": history}
