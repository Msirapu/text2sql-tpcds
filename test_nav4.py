import asyncio, sys
sys.path.insert(0, '/app')

async def test():
    from backend.config.settings import get_settings
    from backend.retrieval.track_a import _load_schema_tree, _build_nav_summary
    from backend.llm.client import call_llm, extract_json
    settings = await get_settings()
    tree, nav = await _load_schema_tree(settings)
    
    system_prompt = (
        "You are a schema navigator. Select the node_ids of the CORE tables "
        "most directly needed to answer the question. Prefer leaf node_ids. "
        "Return JSON only: {\"node_ids\": [\"<id1>\", \"<id2>\"]}"
    )
    messages = [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": "Question: Show me the top 10 items by store sales revenue in 2001\n\nSchema Tree:\n" + nav + "\n\nReturn core node_ids JSON."}
    ]
    response, inp, out = await call_llm(messages=messages, settings=settings, max_tokens=500)
    print("Response:", response)
    print("Parsed:", extract_json(response))

asyncio.run(test())
