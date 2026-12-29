"""Secret redaction applied before anything is persisted.

Only a rule id and a hash of the removed value are kept (a redaction receipt);
the secret value itself is never written to the journal, capsule or logs.
"""

from __future__ import annotations

import re
from typing import Any

from .canonical import sha256_hex

# (rule_id, compiled pattern). Patterns are intentionally conservative.
SECRET_RULES: list[tuple[str, re.Pattern[str]]] = [
    ("openai_style_key", re.compile(r"\bsk-[A-Za-z0-9_\-]{16,}\b")),
    ("github_token", re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{20,}\b")),
    ("github_pat", re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,}\b")),
    ("aws_access_key", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("slack_token", re.compile(r"\bxox[abprs]-[A-Za-z0-9\-]{10,}\b")),
    ("google_api_key", re.compile(r"\bAIza[0-9A-Za-z_\-]{30,}\b")),
    (
        "assignment_secret",
        re.compile(
            r"(?i)\b([A-Z0-9_]*(?:api[_-]?key|secret|token|password|passwd)[A-Z0-9_]*)"
            r"(\s*[:=]\s*)([\"']?)([^\s\"']{8,})\3"
        ),
    ),
]


def redact_text(text: str, receipts: list[dict[str, str]] | None = None) -> str:
    """Return *text* with secrets replaced by ``[REDACTED:<rule>]`` markers."""
    if not isinstance(text, str) or not text:
        return text
    for rule_id, pattern in SECRET_RULES:

        def _sub(match: re.Match[str], rule_id: str = rule_id) -> str:
            if rule_id == "assignment_secret":
                value = match.group(4)
                if value.startswith("[REDACTED"):
                    return match.group(0)
                if receipts is not None:
                    receipts.append({"rule_id": rule_id, "value_sha256": sha256_hex(value)})
                return (
                    f"{match.group(1)}{match.group(2)}{match.group(3)}"
                    f"[REDACTED:{rule_id}]{match.group(3)}"
                )
            if receipts is not None:
                receipts.append({"rule_id": rule_id, "value_sha256": sha256_hex(match.group(0))})
            return f"[REDACTED:{rule_id}]"

        text = pattern.sub(_sub, text)
    return text


def redact_value(value: Any, receipts: list[dict[str, str]] | None = None) -> Any:
    """Recursively redact strings inside dicts/lists."""
    if isinstance(value, str):
        return redact_text(value, receipts)
    if isinstance(value, list):
        return [redact_value(v, receipts) for v in value]
    if isinstance(value, dict):
        return {k: redact_value(v, receipts) for k, v in value.items()}
    return value
