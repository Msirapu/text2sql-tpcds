import asyncio, sys
sys.path.insert(0, '/app')

async def test():
    from backend.config.settings import get_settings
    from backend.retrieval.track_a import _load_schema_tree, navigate_tree, _get_domain_node_ids
    settings = await get_settings()
    tree, nav = await _load_schema_tree(settings)
    print("Nav summary length:", len(nav))
    print("Nav first 200 chars:", nav[:200])
    domain_ids = _get_domain_node_ids(tree)
    print("Domain fallback ids:", domain_ids)
    node_ids = await navigate_tree(
        "store return rate by category 2001",
        nav, domain_ids, settings
    )
    print("Selected node_ids:", node_ids)

asyncio.run(test())
