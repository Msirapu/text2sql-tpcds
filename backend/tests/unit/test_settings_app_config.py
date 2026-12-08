"""
Unit tests for config/settings.py's _merge_app_config_settings() —
generic, reflection-based type coercion of Azure App Configuration
values onto the Settings dataclass.
"""
from backend.config.settings import Settings, _merge_app_config_settings


def test_string_field_overridden():
    s = _merge_app_config_settings(Settings(), {"llm_model_name": "gpt-4o-mini"})
    assert s.llm_model_name == "gpt-4o-mini"


def test_float_field_coerced():
    s = _merge_app_config_settings(Settings(), {"llm_temperature": "0.2"})
    assert s.llm_temperature == 0.2
    assert isinstance(s.llm_temperature, float)


def test_int_field_coerced():
    s = _merge_app_config_settings(Settings(), {"max_repair_attempts": "7"})
    assert s.max_repair_attempts == 7
    assert isinstance(s.max_repair_attempts, int)


def test_bool_field_coerced_true():
    s = _merge_app_config_settings(Settings(), {"rate_limit_enabled": "true"})
    assert s.rate_limit_enabled is True


def test_bool_field_coerced_false():
    s = _merge_app_config_settings(Settings(), {"rate_limit_enabled": "false"})
    assert s.rate_limit_enabled is False


def test_reranker_top_k_fields_hot_reloadable():
    s = _merge_app_config_settings(Settings(), {"reranker_schema_top_k": "9", "reranker_anchor_top_k": "3"})
    assert s.reranker_schema_top_k == 9
    assert s.reranker_anchor_top_k == 3


def test_unknown_field_ignored_not_raised():
    s = _merge_app_config_settings(Settings(), {"totally_made_up_field": "x"})
    assert not hasattr(s, "totally_made_up_field")


def test_empty_string_value_ignored_keeps_default():
    s = _merge_app_config_settings(Settings(), {"input_max_length": ""})
    assert s.input_max_length == 2000  # dataclass default, untouched


def test_bad_int_value_skipped_without_raising():
    s = _merge_app_config_settings(Settings(), {"max_repair_attempts": "not-a-number"})
    assert s.max_repair_attempts == 4  # dataclass default, untouched


def test_empty_dict_is_a_noop():
    original = Settings()
    s = _merge_app_config_settings(Settings(), {})
    assert s.llm_model_name == original.llm_model_name
