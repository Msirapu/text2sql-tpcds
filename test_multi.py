import asyncio, sys
sys.path.insert(0, '/app')

async def test():
    from backend.config.settings import get_settings
    from backend.pipeline.planner import plan_query
    settings = await get_settings()
    question = "q1) Which item category had the highest revenue growth from 2001 to 2002 in store sales? q2) Show me the top 10 items by store sales revenue in 2001"
    plan = await plan_query(question, [], settings)
    import json
    print(json.dumps(plan, indent=2))

asyncio.run(test())
