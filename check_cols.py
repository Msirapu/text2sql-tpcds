import asyncio, sys
sys.path.insert(0, '/app')

async def test():
    from backend.config.settings import get_settings
    from backend.retrieval.track_a import _load_schema_tree, _get_node_by_id
    settings = await get_settings()
    tree, nav = await _load_schema_tree(settings)
    node = _get_node_by_id(tree, '05.01')
    cols = node.get('columns', {})
    print('item has', len(cols), 'columns:')
    for col, info in cols.items():
        key = info.get('key', '') if isinstance(info, dict) else ''
        print(' ', col, '[' + key + ']')

asyncio.run(test())
