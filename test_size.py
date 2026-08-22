import asyncio, sys
sys.path.insert(0, '/app')

async def test():
    from backend.config.settings import get_settings
    from backend.retrieval.track_a import _load_schema_tree
    settings = await get_settings()
    tree, nav = await _load_schema_tree(settings)
    
    system_prompt = (
        'You are a schema navigator. Select node_ids. '
        'Return JSON: {"node_ids": ["id1"]}'
    )
    question = 'Total store sales revenue 2001'
    user_msg = f'Question: {question}\n\nSchema Tree:\n{nav}\n\nReturn core node_ids JSON.'
    
    total_chars = len(system_prompt) + len(user_msg)
    print('System:', len(system_prompt), 'chars')
    print('User msg:', len(user_msg), 'chars')  
    print('Total:', total_chars, 'chars ~', total_chars//4, 'tokens')
    print('Model:', settings.llm_model_name)

asyncio.run(test())
