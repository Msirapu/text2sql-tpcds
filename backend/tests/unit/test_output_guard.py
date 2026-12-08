"""
Unit tests for guardrails/output_guard.py — PII masking on result rows.
"""
from backend.guardrails.output_guard import mask_pii_in_rows


def test_masks_email():
    rows = [{"c_email_address": "jane.doe@example.com", "c_first_name": "Jane"}]
    masked, count = mask_pii_in_rows(rows)
    assert count == 1
    assert "EMAIL_MASKED" in masked[0]["c_email_address"]
    assert masked[0]["c_first_name"] == "Jane"


def test_masks_phone():
    rows = [{"note": "call 555-123-4567 for details"}]
    masked, count = mask_pii_in_rows(rows)
    assert count == 1
    assert "PHONE_MASKED" in masked[0]["note"]


def test_masks_ssn():
    rows = [{"note": "SSN on file: 123-45-6789"}]
    masked, count = mask_pii_in_rows(rows)
    assert count == 1
    assert "SSN_MASKED" in masked[0]["note"]


def test_masks_credit_card():
    rows = [{"note": "card 4111 1111 1111 1111 on file"}]
    masked, count = mask_pii_in_rows(rows)
    assert count == 1
    assert "CREDIT_CARD_MASKED" in masked[0]["note"]


def test_no_pii_leaves_row_unchanged():
    rows = [{"s_state": "CA", "total_revenue": 917918948.37}]
    masked, count = mask_pii_in_rows(rows)
    assert count == 0
    assert masked == rows


def test_disabled_returns_rows_unmodified():
    rows = [{"c_email_address": "jane.doe@example.com"}]
    masked, count = mask_pii_in_rows(rows, enabled=False)
    assert count == 0
    assert masked[0]["c_email_address"] == "jane.doe@example.com"


def test_empty_rows_handled():
    masked, count = mask_pii_in_rows([])
    assert masked == []
    assert count == 0


def test_non_string_values_untouched():
    rows = [{"total": 12345, "is_active": True, "created": None}]
    masked, count = mask_pii_in_rows(rows)
    assert count == 0
    assert masked[0]["total"] == 12345
    assert masked[0]["is_active"] is True
    assert masked[0]["created"] is None
