"""
Unit tests for prompts/manager.py's fallback path — no Langfuse
required. Confirms every registered prompt resolves to real text and
that the sql_generation_system_prompt template's {dialect}/{domain}
placeholders format cleanly without leaking literal braces from the
embedded JSON example.
"""
import pytest
from backend.prompts.manager import ALL_PROMPT_NAMES, _get_default_prompt, get_prompt


@pytest.mark.asyncio
@pytest.mark.parametrize("name", ALL_PROMPT_NAMES)
async def test_every_registered_prompt_has_nonempty_default(name):
    text, version = await get_prompt(name)
    assert isinstance(text, str)
    assert len(text) > 10
    assert "[Default prompt for" not in text  # would mean a typo'd/missing name


def test_unknown_prompt_name_returns_placeholder_not_crash():
    text = _get_default_prompt("this_name_does_not_exist")
    assert "not found" in text


def test_sql_generation_template_formats_cleanly():
    template = _get_default_prompt("sql_generation_system_prompt")
    resolved = template.format(dialect="PostgreSQL", domain="a retail data warehouse")
    assert "PostgreSQL" in resolved
    assert "{dialect}" not in resolved
    assert "{domain}" not in resolved
    # The literal JSON example brace must survive the .format() call intact.
    assert '{"generated_sql": "SELECT ...' in resolved
