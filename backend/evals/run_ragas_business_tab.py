"""
Ragas evaluation of the Business tab flow.

For each golden question (backend/evals/golden_business_tab.py):
  1. Runs the real pipeline IN-PROCESS via pipeline/executor.py's
     execute_sub_question() (NOT the live /query HTTP endpoint — that's
     served by the already-running gunicorn process, whose GROQ_API_KEY
     is fixed for that process's lifetime and unreachable from here) to
     get the same sql/rows/answer a user would see — this is Ragas's
     "response".
  2. Separately replays the retrieval-only steps (Track A -> Track B ->
     reranker -> blueprint builder) to capture the exact SQL-generation
     blueprint text — this is Ragas's "retrieved_contexts". (One extra
     Track A LLM call per question vs. step 1 alone; no second SQL
     generation or DB execution.)
  3. Scores each (question, contexts, response, reference) via Ragas,
     using ChatGroq as judge and the same local FastEmbed model Track B
     already uses for embeddings — zero extra API cost for the
     embedding side.

Both steps 1 and 2 run against a Settings copy using
RAGAS_JUDGE_GROQ_API_KEY (if set) instead of the app's own configured
key — see main() — so a rate-limited/exhausted live key never blocks
this script, and this script's heavy call volume never exhausts the
live app's own quota either.

Run inside the backend container (needs `backend.*` importable and the
Postgres/Qdrant/Redis service hostnames resolvable):
    docker exec text2sql_backend python -m backend.evals.run_ragas_business_tab

Needs (installed separately, NOT part of the production image — see
backend/evals/requirements-eval.txt): ragas, langchain-groq,
langchain-community, datasets.
"""

import asyncio
import os
import sys
import types
import warnings

# ── Workaround for a ragas==0.4.3 packaging bug: it eagerly imports
# ChatVertexAI from a langchain_community path that newer
# langchain-community versions no longer have, even though we never
# use Vertex AI. Stub the unused import before ragas loads anything. ──
_stub = types.ModuleType("langchain_community.chat_models.vertexai")


class _ChatVertexAIStub:
    pass


_stub.ChatVertexAI = _ChatVertexAIStub
sys.modules["langchain_community.chat_models.vertexai"] = _stub

warnings.filterwarnings("ignore", category=DeprecationWarning)

from langchain_groq import ChatGroq  # noqa: E402

from ragas import EvaluationDataset, SingleTurnSample, evaluate  # noqa: E402
from ragas.embeddings import LangchainEmbeddingsWrapper  # noqa: E402
from ragas.llms import LangchainLLMWrapper  # noqa: E402
from ragas.metrics import (  # noqa: E402
    answer_correctness,
    answer_relevancy,
    context_precision,
    context_recall,
    faithfulness,
)
from ragas.run_config import RunConfig  # noqa: E402

from backend.evals.golden_business_tab import GOLDEN_QUESTIONS  # noqa: E402


class FastEmbedForRagas:
    """Minimal LangChain-Embeddings-compatible wrapper around FastEmbed,
    reusing the same local model Track B already uses (zero extra API
    cost). Written as a plain class, not langchain_community's
    FastEmbedEmbeddings (a pydantic model) — that class's `.model`
    field holds the loaded TextEmbedding *object*, not a string, and
    ragas==0.4.3's usage-event telemetry reads `.model` expecting a
    string, so it fails Pydantic validation on every single call and
    silently nulls out every embedding-dependent metric. Confirmed via
    a real run before this fix (context_precision/recall,
    answer_relevancy, answer_correctness came back null across the board).
    """

    def __init__(self, model_name: str = "BAAI/bge-small-en-v1.5"):
        from fastembed import TextEmbedding

        self.model = model_name  # must stay a plain string — see docstring
        self._embedder = TextEmbedding(model_name=model_name)

    def embed_documents(self, texts):
        return [v.tolist() for v in self._embedder.embed(texts)]

    def embed_query(self, text):
        return self.embed_documents([text])[0]

    async def aembed_documents(self, texts):
        # FastEmbed itself is sync/CPU-bound (local ONNX inference) — run it
        # off the event loop rather than blocking it. Some ragas==0.4.3 code
        # paths call the async variant directly instead of falling back to
        # the sync one, so this must exist even though there's no real I/O.
        return await asyncio.to_thread(self.embed_documents, texts)

    async def aembed_query(self, text):
        return await asyncio.to_thread(self.embed_query, text)


async def _capture_context(question: str, settings) -> str:
    """Replay Track A -> Track B -> reranker -> blueprint, exactly as
    pipeline/executor.py's execute_sub_question() does, and return the
    blueprint text without generating or executing any SQL."""
    from backend.pipeline.executor import _build_sql_blueprint
    from backend.retrieval.reranker import rerank_combined_context
    from backend.retrieval.track_a import get_relevant_schema
    from backend.retrieval.track_b import resolve_semantic_anchors

    selected_schemas, table_names = await get_relevant_schema(question, settings, None)
    semantic_anchors = await resolve_semantic_anchors(
        question, settings, relevant_tables=table_names, span=None
    )
    reranked_schemas, reranked_anchors = await rerank_combined_context(
        question, selected_schemas, semantic_anchors, settings=settings, span=None
    )
    return _build_sql_blueprint(question, reranked_schemas, reranked_anchors)


async def build_dataset(settings) -> EvaluationDataset:
    """
    Runs the pipeline IN-PROCESS via execute_sub_question(), not the
    live /query HTTP endpoint. The HTTP endpoint is served by the
    already-running gunicorn server, which read its own GROQ_API_KEY
    once at process start — a different Python process's env changes
    (or a different `settings` object passed only within this script)
    can't affect it. Calling execute_sub_question() directly, with the
    eval's own `settings` (built with the separate judge/eval Groq
    key), routes every LLM call in this script through that key
    instead, regardless of whatever key the live server is currently
    using or how rate-limited it is.
    """
    from backend.pipeline.executor import execute_sub_question
    from backend.pipeline.orchestrator import _build_answer_text

    samples = []
    skipped = []

    for i, item in enumerate(GOLDEN_QUESTIONS, start=1):
        question = item["question"]
        print(f"[{i}/{len(GOLDEN_QUESTIONS)}] {question}")

        # One retry on transient pipeline failures (e.g. a flaky tree-nav
        # LLM response) — see track_a.py's deliberate fail-fast raise on
        # unparseable navigation output. Skip and continue rather than
        # letting one bad question take down the whole eval run.
        result = None
        context = None
        last_error = None
        for attempt in (1, 2):
            try:
                result = await execute_sub_question(question, {}, settings, max_results=200)
                context = await _capture_context(question, settings)
                break
            except Exception as e:
                last_error = e
                print(f"    attempt {attempt} failed: {e}")

        if result is None or context is None:
            print(f"    SKIPPING after {2} failed attempts: {last_error}")
            skipped.append((question, str(last_error)))
            continue

        answer_text = _build_answer_text(
            question,
            result.get("sql") or "",
            result.get("rows") or [],
            result.get("row_count") or 0,
        )
        print(f"    sql: {(result.get('sql') or '')[:150]}")
        print(f"    answer: {answer_text}")
        if result.get("error"):
            print(f"    error: {result['error']}")
        print(f"    context: {len(context)} chars captured")

        samples.append(
            SingleTurnSample(
                user_input=question,
                retrieved_contexts=[context],
                response=answer_text,
                reference=item["reference"],
            )
        )

    if skipped:
        print(f"\n{len(skipped)} question(s) skipped after retry:")
        for q, err in skipped:
            print(f"  - {q}: {err}")

    return EvaluationDataset(samples=samples)


async def main():
    import dataclasses

    from backend.config.settings import get_settings

    live_settings = await get_settings()

    # Use a SEPARATE Groq key for this entire eval run (pipeline calls AND
    # judge calls) when RAGAS_JUDGE_GROQ_API_KEY is set — confirmed via a
    # real run that the live server's own key can be exhausted (Groq
    # reported a 1162s backoff at one point), and that's a different OS
    # process with its own fixed env, unreachable from this script. A
    # plain dataclasses.replace() gives every LLM call in this script
    # (via execute_sub_question -> llm/client.py's call_llm(settings=...))
    # this key instead, without touching the live server's config at all.
    eval_api_key = os.getenv("RAGAS_JUDGE_GROQ_API_KEY") or live_settings.groq_api_key
    settings = dataclasses.replace(live_settings, groq_api_key=eval_api_key)

    dataset = await build_dataset(settings)

    judge_llm = LangchainLLMWrapper(
        ChatGroq(model=settings.llm_model_name, api_key=eval_api_key, temperature=0)
    )
    judge_embeddings = LangchainEmbeddingsWrapper(FastEmbedForRagas())

    # answer_relevancy defaults to strictness=3 (asks the LLM for 3 sampled
    # reverse-questions per answer, for self-consistency). Groq's API
    # rejects n>1 outright (BadRequestError: "'n' : number must be at most
    # 1"), confirmed via a real run where this killed several jobs entirely
    # rather than gracefully degrading. strictness=1 makes it never ask.
    answer_relevancy.strictness = 1

    # Ragas defaults to max_workers=16 concurrent judge LLM calls with a
    # 180s per-job timeout. 16 simultaneous requests blows straight through
    # a single Groq key's rate limit, so most jobs queue behind Groq's own
    # backoff and blow the 180s timeout before ever completing — confirmed
    # via a real run where ~20 of 30 jobs failed with TimeoutError this way.
    # Low concurrency + a generous timeout lets jobs actually finish,
    # sequentially-ish, instead of piling up and timing out.
    run_config = RunConfig(timeout=600, max_workers=2, max_retries=5, max_wait=60)

    print("\nRunning Ragas evaluation (max_workers=2, timeout=600s — this will take a while longer but should actually complete)...")
    result = evaluate(
        dataset=dataset,
        metrics=[faithfulness, answer_relevancy, context_precision, context_recall, answer_correctness],
        llm=judge_llm,
        embeddings=judge_embeddings,
        run_config=run_config,
        raise_exceptions=False,
    )

    df = result.to_pandas()
    print("\n" + df.to_string())

    report_path = "/app/backend/evals/ragas_report.json"
    df.to_json(report_path, orient="records", indent=2)
    print(f"\nFull per-question report saved to {report_path}")

    print("\n=== Aggregate scores ===")
    for metric in ["faithfulness", "answer_relevancy", "context_precision", "context_recall", "answer_correctness"]:
        if metric in df.columns:
            print(f"  {metric}: {df[metric].mean():.3f}")


if __name__ == "__main__":
    asyncio.run(main())
