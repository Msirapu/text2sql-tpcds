import asyncio, sys
sys.path.insert(0, '/app')

async def test():
    from backend.config.settings import get_settings
    from backend.pipeline.planner import plan_query
    settings = await get_settings()
    plan = await plan_query(
        "q1) What is total store revenue in 2001? q2) What is total catalog revenue in 2001?",
        [], settings
    )
    import json
    print(json.dumps(plan, indent=2))

asyncio.run(test())
