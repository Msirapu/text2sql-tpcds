import asyncio, sys
sys.path.insert(0, '/app')

async def test():
    from backend.config.settings import get_settings
    from backend.llm.client import call_llm, extract_json
    settings = await get_settings()
    
    messages = [
        {"role": "system", "content": "Return JSON only: {\"node_ids\": [\"id1\"]}"},
        {"role": "user", "content": "Question: store return rate by category 2001. Return node_ids JSON."}
    ]
    
    response_text, input_tokens, output_tokens = await call_llm(
        messages=messages, settings=settings, json_mode=False, max_tokens=300
    )
    print("Raw response:", response_text[:500])
    parsed = extract_json(response_text)
    print("Parsed:", parsed)

asyncio.run(test())
