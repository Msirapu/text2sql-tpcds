"""
Input Guardrails
================
Three layers of input protection:

1. Sanitization — remove dangerous characters, enforce length limits
2. Prompt injection detection — catch attempts to hijack the LLM
3. Content moderation — OpenAI moderation API for harmful content

All three run before any LLM call or database access.
If any check fails, the request is rejected with a clear error message.
The specific reason is logged but not shown to the user (security).
"""

import re
import logging
from typing import Tuple, Optional

logger = logging.getLogger(__name__)

# Prompt injection patterns — attempts to override system instructions
INJECTION_PATTERNS = [
    r"ignore (all |previous |above )?instructions",
    r"forget (everything|all|your instructions)",
    r"you are now",
    r"\bact as (a |an )?\b(?!percentage|percent|proportion|fraction|ratio|share|measure)",
    r"pretend (you are|to be)",
    r"system prompt",
    r"<system>",
    r"</?(system|user|assistant)>",
    r"\[system\]",
    r"jailbreak",
    r"DAN mode",
    r"developer mode",
    r"sudo ",
    r"--prompt",
    r"<\|im_start\|>",
    r"<\|im_end\|>",
]

COMPILED_PATTERNS = [re.compile(p, re.IGNORECASE) for p in INJECTION_PATTERNS]


def sanitize_input(text: str, max_length: int = 2000) -> str:
    """
    Basic input sanitization:
    - Strip leading/trailing whitespace
    - Enforce max length
    - Remove null bytes and control characters
    """
    if not text:
        return ""

    # Remove null bytes and dangerous control characters
    text = re.sub(r'[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]', '', text)

    # Enforce max length
    if len(text) > max_length:
        text = text[:max_length]
        logger.warning(f"Input truncated to {max_length} characters")

    return text.strip()


def detect_prompt_injection(text: str) -> Tuple[bool, Optional[str]]:
    """
    Detect prompt injection attempts.
    Returns (is_injection, matched_pattern)
    """
    text_lower = text.lower()
    for pattern in COMPILED_PATTERNS:
        match = pattern.search(text_lower)
        if match:
            logger.warning(f"Prompt injection detected: pattern='{pattern.pattern}' in input")
            return True, pattern.pattern
    return False, None


async def check_content_moderation(text: str, settings) -> Tuple[bool, Optional[str]]:
    """
    Check content with OpenAI moderation API.
    Returns (is_safe, violation_category)

    OpenAI moderation API is completely FREE — no usage charges.
    Catches: hate speech, violence, self-harm, sexual content etc.
    """
    if not settings.content_moderation_enabled:
        return True, None

    if not settings.openai_api_key:
        logger.debug("OpenAI key not set — skipping content moderation")
        return True, None

    try:
        from openai import OpenAI
        client = OpenAI(api_key=settings.openai_api_key)

        response = client.moderations.create(input=text)
        result = response.results[0]

        if result.flagged:
            # Find which categories were flagged
            categories = result.categories.model_dump()
            flagged_categories = [
                cat for cat, flagged in categories.items() if flagged
            ]
            logger.warning(f"Content moderation flagged: {flagged_categories}")
            return False, ", ".join(flagged_categories)

        return True, None

    except Exception as e:
        logger.warning(f"Content moderation API call failed: {e} — allowing request")
        return True, None  # Fail open — don't block on moderation errors


async def validate_input(
    question: str,
    settings
) -> Tuple[bool, Optional[str]]:
    """
    Run all input validation checks in sequence.
    Returns (is_valid, error_message)

    Called before anything else in the pipeline.
    """
    # 1. Basic length check
    if not question or not question.strip():
        return False, "Question cannot be empty"

    if len(question) > settings.input_max_length:
        return False, f"Question too long (max {settings.input_max_length} characters)"

    # 2. Prompt injection detection
    is_injection, pattern = detect_prompt_injection(question)
    if is_injection:
        logger.warning(f"Blocked prompt injection attempt from user input")
        return False, "Your question contains content that cannot be processed. Please rephrase."

    # 3. Content moderation
    is_safe, category = await check_content_moderation(question, settings)
    if not is_safe:
        logger.warning(f"Blocked content moderation violation: {category}")
        return False, "Your question contains content that violates our usage policy."

    return True, None
