"""One public projection for stored Chat replies and streaming readbacks."""
from __future__ import annotations

from copy import deepcopy

PUBLIC_REPLY_FIELDS = frozenset({
    "state", "text", "error", "started_at", "completed_at", "context_truncated", "sources",
})
ROUTING_METADATA_KEY = "_routing"
FREE_CONTEXT_POLICY = "free-current-message-v1"


def public_reply(value: dict | None) -> dict | None:
    """Never expose internal entitlement, provider or context receipts.

    Legacy replies have no mode and remain unchanged. The stored receipt is
    deliberately not mutated, including during a replay after a plan change.
    """
    if value is None:
        return None
    result = {key: deepcopy(item) for key, item in value.items() if key in PUBLIC_REPLY_FIELDS}
    if value.get("reply_mode") in {"free", "premium"}:
        result["reply_mode"] = value["reply_mode"]
    return result
