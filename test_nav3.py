import asyncio, sys
sys.path.insert(0, '/app')

async def test():
    from backend.config.settings import get_settings
    from backend.retrieval.track_a import _load_schema_tree, _get_domain_node_ids
    from backend.llm.client import call_llm, extract_json
    settings = await get_settings()
    tree, nav = await _load_schema_tree(settings)
    domain_ids = _get_domain_node_ids(tree)

    system_prompt = (
        "You are a schema navigator. Given a hierarchical schema tree and a question, "
        "select the node_ids of the CORE tables most directly needed. "
        "Prefer leaf node_ids. Return JSON only: {\"node_ids\": [\"id1\", \"id2\"]}"
    )
    messages = [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": "Question: store return rate by category 2001\n\nSchema Tree:\n" + nav + "\n\nReturn core node_ids JSON."}
    ]
    response_text, inp, out = await call_llm(
        messages=messages, settings=settings, json_mode=False, max_tokens=300
    )
    print("LLM raw response:", repr(response_text))
    parsed = extract_json(response_text)
    print("Parsed:", parsed)

asyncio.run(test())
