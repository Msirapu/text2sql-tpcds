import asyncio, sys
sys.path.insert(0, '/app')

async def test():
    from backend.config.settings import get_settings
    from backend.pipeline.orchestrator import run_pipeline
    settings = await get_settings()
    result = await run_pipeline(
        question="q1) What is total store revenue in 2001? q2) What is total catalog revenue in 2001?",
        session_id="test-session",
        user_id="test-user",
        max_results=10,
        bypass_cache=True,
        settings=settings
    )
    print("Status:", result.get('status'))
    print("Strategy:", result.get('execution_strategy'))
    print("Sub questions:", result.get('sub_question_count'))
    print("Row count:", result.get('row_count'))
    print("Answer:", result.get('answer_text'))
    print("SQL:", result.get('sql', '')[:100])

asyncio.run(test())
