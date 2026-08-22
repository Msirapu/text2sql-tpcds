import asyncio, sys
sys.path.insert(0, '/app')

async def test():
    from backend.config.settings import get_settings
    from backend.retrieval.track_a import _load_schema_tree, navigate_tree
    settings = await get_settings()
    tree, nav = await _load_schema_tree(settings)
    node_ids = await navigate_tree(
        'Show me the top 10 items by store sales revenue in 2001',
        nav, settings
    )
    print('Selected:', node_ids)

asyncio.run(test())
