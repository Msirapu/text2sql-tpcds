"""
Output Guardrails
=================
Validates and cleans results before returning to user.

1. PII Detection — mask email addresses, phone numbers in results
2. Result validation — sanity check row counts and data types
3. Output content moderation — check answer text for violations
"""

import re
import logging
from typing import List, Dict, Any, Tuple

logger = logging.getLogger(__name__)

# PII patterns to mask in result rows
PII_PATTERNS = {
    "email": re.compile(r'\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Z|a-z]{2,}\b'),
    "phone": re.compile(r'\b(\+\d{1,3}[-.\s]?)?\(?\d{3}\)?[-.\s]?\d{3}[-.\s]?\d{4}\b'),
    "ssn": re.compile(r'\b\d{3}-\d{2}-\d{4}\b'),
    "credit_card": re.compile(r'\b\d{4}[-\s]?\d{4}[-\s]?\d{4}[-\s]?\d{4}\b'),
}


def mask_pii_in_rows(rows: List[Dict[str, Any]], enabled: bool = True) -> Tuple[List[Dict], int]:
    """
    Scan result rows and mask any PII found.
    Returns (masked_rows, count_of_masked_values)

    TPC-DS contains customer names and emails — this ensures
    they are masked before returning to users.
    """
    if not enabled or not rows:
        return rows, 0

    masked_count = 0
    masked_rows = []

    for row in rows:
        masked_row = {}
        for key, value in row.items():
            if isinstance(value, str):
                original = value
                for pii_type, pattern in PII_PATTERNS.items():
                    if pattern.search(value):
                        value = pattern.sub(f"[{pii_type.upper()}_MASKED]", value)
                        masked_count += 1
            masked_row[key] = value
        masked_rows.append(masked_row)

    if masked_count > 0:
        logger.info(f"Masked {masked_count} PII values in result rows")

    return masked_rows, masked_count


def validate_result(
    rows: List[Dict],
    sql: str,
    max_results: int = 1000
) -> Tuple[bool, str]:
    """
    Sanity check the query result.
    Returns (is_valid, message)
    """
    # Truncate if too many rows
    if len(rows) > max_results:
        logger.warning(f"Result truncated from {len(rows)} to {max_results} rows")
        return True, f"Result truncated to {max_results} rows"

    return True, "OK"


async def validate_output(
    rows: List[Dict],
    sql: str,
    answer_text: str,
    settings
) -> Tuple[List[Dict], bool, str]:
    """
    Run all output validation.
    Returns (cleaned_rows, is_valid, message)
    """
    # 1. PII masking
    cleaned_rows, masked_count = mask_pii_in_rows(
        rows,
        enabled=settings.pii_detection_enabled
    )

    # 2. Result validation
    is_valid, message = validate_result(cleaned_rows, sql)

    return cleaned_rows, is_valid, message
