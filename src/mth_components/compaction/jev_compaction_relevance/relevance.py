"""Jev relevance scoring for tool-result compaction.

Consumes ``ctx.jev`` via ``ctx.compaction.register_pruner``. For each
over-budget tool result on the current surface, one ``Score`` question asks how
relevant the result is to the task. Results scoring below the threshold with
sufficient confidence are replaced with a short marker, with the same
``compaction/prune`` + surface-replacement event pattern as the deterministic
tool-result pruner -- so replay stays lossless.

Low-confidence answers and Jev failures leave results untouched. Every call is
audited by ``ctx.jev`` as a ``plugin:jev_service/decision`` record.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from typing import Any

DEFAULT_MIN_CHARS = 2000
DEFAULT_MAX_CANDIDATES = 6
DEFAULT_SCORE_THRESHOLD = 1.0
DEFAULT_CONFIDENCE_FLOOR = 0.6
MAX_STATE_CHARS = 4000
PRUNE_MARKER = "\n\n[tool result pruned by Jev relevance scoring]\n\n"

INSTRUCTIONS = "How relevant is this tool result to the current task?"
CRITERIA = [
    "irrelevant to the task -- none of the text helps answer or advance it",
    "somewhat relevant -- useful background but not needed for the task",
    "essential -- the task cannot be completed without this result",
]


def text_of(content: Any) -> str:
    """Join text blocks from a message's content."""
    if not isinstance(content, Sequence) or isinstance(content, (str, bytes)):
        return ""
    return " ".join(
        str(block.get("text", ""))
        for block in content
        if isinstance(block, Mapping) and block.get("type") == "text"
    )


def task_of(session: Any) -> str:
    """Use the latest user message as a proxy for the current task."""
    events = getattr(session, "events", None) or []
    for event in reversed(list(events)):
        if getattr(event, "type", None) != "user/message":
            continue
        text = text_of(event.payload.get("message", {}).get("content"))
        if text:
            return text[:MAX_STATE_CHARS]
    return "the agent's current task"


class RelevancePruner:
    """Async compaction pruner backed by ``ctx.jev``."""

    def __init__(
        self,
        ctx: Any,
        *,
        min_chars: int = DEFAULT_MIN_CHARS,
        max_candidates: int = DEFAULT_MAX_CANDIDATES,
        score_threshold: float = DEFAULT_SCORE_THRESHOLD,
        confidence_floor: float = DEFAULT_CONFIDENCE_FLOOR,
    ) -> None:
        self.ctx = ctx
        self.min_chars = min_chars
        self.max_candidates = max_candidates
        self.score_threshold = score_threshold
        self.confidence_floor = confidence_floor

    async def prune_session(self, session: Any) -> dict[str, Any]:
        """Score and prune over-budget tool results on the current surface."""
        candidates: list[tuple[int, Any, dict[str, Any], str]] = []
        for seq in list(session.surface_nodes()):
            event = session.event_at(seq)
            if event is None or event.type != "tool/result":
                continue
            message = event.payload.get("message")
            if not isinstance(message, dict):
                continue
            text = text_of(message.get("content"))
            if len(text) < self.min_chars:
                continue
            candidates.append((seq, event, message, text))
            if len(candidates) >= self.max_candidates:
                break
        if not candidates:
            return {"pruned": False, "entries": [], "charsRemoved": 0}
        task = task_of(session)
        jev = self.ctx.get("jev", None, strict=True)
        entries: list[dict[str, Any]] = []
        for seq, event, message, text in candidates:
            try:
                answers = await jev.system_one(
                    {"task": task, "tool_result": text[:MAX_STATE_CHARS]},
                    {
                        "relevance": {
                            "type": "score",
                            "instructions": INSTRUCTIONS,
                            "criteria": list(CRITERIA),
                        }
                    },
                    session=session,
                    source="jev-compaction-relevance",
                )
                score = float(answers["relevance"]["score"])
                confidence = float(answers["relevance"]["confidence"])
            except Exception:
                continue
            if score >= self.score_threshold or confidence < self.confidence_floor:
                continue
            chars_before = len(text)
            session.append(
                "compaction/prune",
                {
                    "shadowedRange": {"start": seq, "end": seq},
                    "shadowedSeqs": [seq],
                    "shadowedTokenCount": math.ceil(chars_before / 4),
                },
            )
            replacement = {
                **message,
                "content": [{"type": "text", "text": PRUNE_MARKER}],
            }
            new_event = session.append(
                "tool/result",
                {**event.payload, "message": replacement},
                surface_op={"op": "replace", "startSeq": seq, "endSeq": seq},
                source_event_seqs=[seq],
            )
            entries.append(
                {
                    "originalSeq": seq,
                    "replacementSeq": new_event.seq,
                    "charsBefore": chars_before,
                    "charsAfter": len(PRUNE_MARKER),
                }
            )
        return {
            "pruned": bool(entries),
            "entries": entries,
            "charsRemoved": sum(
                entry["charsBefore"] - entry["charsAfter"] for entry in entries
            ),
        }


__all__ = [
    "CRITERIA",
    "DEFAULT_CONFIDENCE_FLOOR",
    "DEFAULT_MAX_CANDIDATES",
    "DEFAULT_MIN_CHARS",
    "DEFAULT_SCORE_THRESHOLD",
    "INSTRUCTIONS",
    "PRUNE_MARKER",
    "RelevancePruner",
    "task_of",
    "text_of",
]
