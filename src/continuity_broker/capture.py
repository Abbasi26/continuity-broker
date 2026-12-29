"""Event capture and normalization.

Two inputs are supported:

* Codex rollout JSONL (``session_meta`` / ``response_item`` / ``event_msg``
  records, legacy and paginated history modes). This is the *inferred* capture
  mode of the RFC: a transcript parser. Structured continuity records are read
  from ``record_continuity_delta`` tool calls when the agent emitted them.
* Broker journal NDJSON: canonical events previously written by the broker,
  used when a session continues in another agent (OpenCode, Antigravity).

Every normalized event carries provenance (source, native record index,
capture mode) and passes through secret redaction before it is returned.
Provider-native reasoning items are counted but their opaque payload is never
copied into the journal.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable

from .canonical import canonical_json, sha256_hex, sha256_json
from .redaction import redact_value

CONTINUITY_TOOL = "record_continuity_delta"


@dataclass
class CaptureResult:
    events: list[dict[str, Any]]
    session: dict[str, Any]
    losses: dict[str, int] = field(default_factory=dict)
    redaction_receipts: list[dict[str, str]] = field(default_factory=list)
    duplicates_skipped: int = 0
    source_format: str = "unknown"

    def loss(self, key: str, n: int = 1) -> None:
        self.losses[key] = self.losses.get(key, 0) + n


def _read_jsonl(path: Path) -> list[dict[str, Any]]:
    records = []
    with path.open(encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if line:
                records.append(json.loads(line))
    return records


def detect_format(path: Path) -> str:
    records = _read_jsonl(path)
    if not records:
        return "empty"
    first = records[0]
    if first.get("type") in {"session_meta", "response_item", "event_msg", "turn_context"}:
        return "codex_rollout"
    if first.get("journal") == "continuity-broker":
        return "broker_journal"
    if "event_type" in first and "seq" in first:
        return "broker_journal"
    return "unknown"


def _text_blocks(content: Any) -> str:
    if isinstance(content, str):
        return content
    parts: list[str] = []
    if isinstance(content, list):
        for block in content:
            if isinstance(block, dict):
                text = block.get("text")
                if isinstance(text, str):
                    parts.append(text)
            elif isinstance(block, str):
                parts.append(block)
    return "\n".join(parts)


def _output_text(output: Any) -> str:
    if isinstance(output, str):
        return output
    if isinstance(output, list):
        return _text_blocks(output)
    if output is None:
        return ""
    return canonical_json(output)


class _Builder:
    def __init__(self, source: str) -> None:
        self.source = source
        self.events: list[dict[str, Any]] = []
        self.seen_native: set[str] = set()
        self.duplicates = 0

    def add(
        self,
        event_type: str,
        payload: dict[str, Any],
        *,
        native_id: str,
        occurred_at: str | None,
        actor: str,
        authority: str,
        capture_mode: str,
        record_index: int | None,
        record_type: str | None,
    ) -> dict[str, Any] | None:
        dedupe_key = f"{self.source}:{native_id}"
        if dedupe_key in self.seen_native:
            self.duplicates += 1
            return None
        self.seen_native.add(dedupe_key)
        event = {
            "event_type": event_type,
            "source": self.source,
            "native_id": native_id,
            "occurred_at": occurred_at,
            "actor": actor,
            "authority": authority,
            "capture_mode": capture_mode,
            "provenance": {"record_index": record_index, "record_type": record_type},
            "payload": payload,
        }
        self.events.append(event)
        return event


def _finalize(builder: _Builder, receipts: list[dict[str, str]]) -> list[dict[str, Any]]:
    """Assign sequence numbers and hash-chain the events."""
    previous = "sha256:" + "0" * 64
    out = []
    for seq, event in enumerate(builder.events, start=1):
        event = dict(event)
        event["seq"] = seq
        event["id"] = f"evt_{seq:04d}"
        event["previous_hash"] = previous
        event["event_hash"] = sha256_json(event)
        previous = event["event_hash"]
        out.append(event)
    return out


def verify_hash_chain(events: Iterable[dict[str, Any]]) -> bool:
    previous = "sha256:" + "0" * 64
    for seq, event in enumerate(events, start=1):
        if event.get("seq") != seq or event.get("previous_hash") != previous:
            return False
        body = {k: v for k, v in event.items() if k != "event_hash"}
        if sha256_json(body) != event.get("event_hash"):
            return False
        previous = event["event_hash"]
    return True


def capture_codex_rollout(path: Path) -> CaptureResult:
    records = _read_jsonl(path)
    builder = _Builder("codex")
    receipts: list[dict[str, str]] = []
    session: dict[str, Any] = {"agent": "codex"}
    result = CaptureResult(events=[], session=session, source_format="codex_rollout")

    history_mode = "legacy"
    for rec in records:
        if rec.get("type") == "session_meta":
            payload = rec.get("payload") or {}
            history_mode = payload.get("history_mode") or "legacy"
            break
    session["history_mode"] = history_mode

    calls: dict[str, dict[str, Any]] = {}
    completed_calls: set[str] = set()
    pending_continuity: dict[str, dict[str, Any]] = {}
    seen_user_texts: list[str] = []
    seen_assistant_texts: list[str] = []
    last_ts: str | None = None
    interrupted = False

    for index, rec in enumerate(records):
        rtype = rec.get("type")
        ts = rec.get("timestamp")
        last_ts = ts or last_ts
        payload = rec.get("payload") if isinstance(rec.get("payload"), dict) else {}

        if rtype == "session_meta":
            session.update(
                {
                    "session_ref": "sha256:" + sha256_hex(str(payload.get("id", "")))[:16],
                    "cwd": payload.get("cwd"),
                    "cli_version": payload.get("cli_version"),
                    "model_provider": payload.get("model_provider"),
                    "started_at": payload.get("timestamp") or ts,
                }
            )
            git = payload.get("git")
            if isinstance(git, dict):
                session["git"] = {
                    k: git.get(k) for k in ("branch", "commit_hash") if git.get(k) is not None
                }
            builder.add(
                "session.started",
                {"agent": "codex", "history_mode": history_mode},
                native_id=f"rec{index}",
                occurred_at=ts,
                actor="system",
                authority="tool_observation",
                capture_mode="inferred",
                record_index=index,
                record_type=rtype,
            )
            continue

        if rtype == "turn_context":
            if payload.get("model"):
                session.setdefault("model", payload.get("model"))
            continue

        if rtype == "response_item":
            itype = payload.get("type")
            if itype == "message":
                role = payload.get("role")
                text = _text_blocks(payload.get("content"))
                if role in {"developer", "system"}:
                    # Platform / system instructions are not portable user policy.
                    result.loss("platform_instruction_messages_excluded")
                    continue
                if history_mode == "paginated":
                    # Canonical messages come from item_completed records.
                    continue
                if role == "user":
                    builder.add(
                        "message.user", {"text": text}, native_id=f"rec{index}", occurred_at=ts,
                        actor="user", authority="user_explicit", capture_mode="inferred",
                        record_index=index, record_type="response_item/message",
                    )
                elif role == "assistant":
                    builder.add(
                        "message.assistant", {"text": text}, native_id=f"rec{index}", occurred_at=ts,
                        actor="agent", authority="agent_assertion", capture_mode="inferred",
                        record_index=index, record_type="response_item/message",
                    )
                continue
            if itype in {"function_call", "custom_tool_call"}:
                call_id = str(payload.get("call_id") or payload.get("id") or f"rec{index}")
                name = payload.get("name")
                raw_input = payload.get("arguments", payload.get("input"))
                if name == CONTINUITY_TOOL:
                    delta = raw_input
                    if isinstance(delta, str):
                        try:
                            delta = json.loads(delta)
                        except json.JSONDecodeError:
                            delta = None
                    if isinstance(delta, dict):
                        pending_continuity[call_id] = {"delta": delta, "index": index, "ts": ts}
                    else:
                        result.loss("unparseable_continuity_delta")
                    calls[call_id] = {"name": name, "index": index, "continuity": True}
                    continue
                calls[call_id] = {"name": name, "index": index}
                builder.add(
                    "tool.requested",
                    {"call_id": call_id, "tool": name, "input": raw_input},
                    native_id=f"call:{call_id}",
                    occurred_at=ts,
                    actor="agent",
                    authority="agent_assertion",
                    capture_mode="inferred",
                    record_index=index,
                    record_type=f"response_item/{itype}",
                )
                continue
            if itype in {"function_call_output", "custom_tool_call_output"}:
                call_id = str(payload.get("call_id") or "")
                completed_calls.add(call_id)
                call = calls.get(call_id, {})
                if call.get("continuity"):
                    pending = pending_continuity.pop(call_id, None)
                    if pending is not None:
                        delta = pending["delta"]
                        builder.add(
                            "continuity.delta",
                            delta,
                            native_id=f"delta:{call_id}",
                            occurred_at=pending["ts"],
                            actor="agent",
                            authority=str(delta.get("authority") or "agent_assertion"),
                            capture_mode="cooperative",
                            record_index=pending["index"],
                            record_type="response_item/continuity_delta",
                        )
                    continue
                output = _output_text(payload.get("output"))
                failed = _looks_failed(output)
                builder.add(
                    "tool.failed" if failed else "tool.completed",
                    {"call_id": call_id, "tool": call.get("name"), "output": output},
                    native_id=f"result:{call_id}",
                    occurred_at=ts,
                    actor="tool",
                    authority="tool_observation",
                    capture_mode="inferred",
                    record_index=index,
                    record_type=f"response_item/{itype}",
                )
                continue
            if itype == "reasoning":
                # Opaque provider-native reasoning. Count it; never copy the ciphertext.
                result.loss("hidden_reasoning_blocks")
                if payload.get("encrypted_content"):
                    result.loss("provider_native_opaque_dropped")
                summary = payload.get("summary")
                if summary:
                    result.loss("reasoning_summaries_not_imported")
                builder.add(
                    "reasoning.provider_state",
                    {
                        "availability": "unavailable",
                        "portability": "same_provider_only",
                        "provider": session.get("model_provider", "unknown"),
                        "has_encrypted_content": bool(payload.get("encrypted_content")),
                    },
                    native_id=f"reasoning:{payload.get('id') or index}",
                    occurred_at=ts,
                    actor="provider",
                    authority="provider",
                    capture_mode="inferred",
                    record_index=index,
                    record_type="response_item/reasoning",
                )
                continue
            if itype == "additional_tools":
                result.loss("tool_catalog_records_excluded")
                continue
            result.loss(f"unmapped_response_item:{itype}")
            continue

        if rtype == "event_msg":
            etype = payload.get("type")
            if etype == "item_completed":
                item = payload.get("item") if isinstance(payload.get("item"), dict) else {}
                item_type = item.get("type")
                if item_type == "UserMessage":
                    text = _text_blocks(item.get("content"))
                    seen_user_texts.append(text)
                    builder.add(
                        "message.user", {"text": text}, native_id=f"item:{item.get('id') or index}",
                        occurred_at=ts, actor="user", authority="user_explicit", capture_mode="native",
                        record_index=index, record_type="event_msg/item_completed/UserMessage",
                    )
                elif item_type == "AgentMessage":
                    text = _text_blocks(item.get("content"))
                    seen_assistant_texts.append(text)
                    builder.add(
                        "message.assistant", {"text": text, "phase": item.get("phase")},
                        native_id=f"item:{item.get('id') or index}", occurred_at=ts, actor="agent",
                        authority="agent_assertion", capture_mode="native", record_index=index,
                        record_type="event_msg/item_completed/AgentMessage",
                    )
                elif item_type == "Reasoning":
                    # Already counted through the paired response_item reasoning record.
                    pass
                elif item_type in {"CommandExecution", "FileChange", "McpToolCall"}:
                    # Execution metadata duplicates the tool call/output pair; the
                    # exit status is folded into the tool result when available.
                    pass
                else:
                    result.loss(f"unmapped_completed_item:{item_type}")
                continue
            if etype in {"error", "stream_error"}:
                interrupted = True
                builder.add(
                    "session.interrupted",
                    {"reason": payload.get("message") or payload.get("reason") or "error"},
                    native_id=f"rec{index}", occurred_at=ts, actor="system",
                    authority="tool_observation", capture_mode="native", record_index=index,
                    record_type=f"event_msg/{etype}",
                )
                continue
            if etype == "turn_aborted":
                interrupted = True
                builder.add(
                    "message.aborted", {"reason": payload.get("reason")},
                    native_id=f"rec{index}", occurred_at=ts, actor="system",
                    authority="tool_observation", capture_mode="native", record_index=index,
                    record_type="event_msg/turn_aborted",
                )
                continue
            if etype in {"token_count", "task_started", "task_complete", "thread_settings_applied",
                         "user_message", "agent_message"}:
                # Runtime bookkeeping or duplicates of canonical items.
                continue
            result.loss(f"unmapped_event_msg:{etype}")
            continue

        if rtype in {"world_state", "token_usage_record", "compacted"}:
            if rtype == "compacted":
                result.loss("compaction_records")
            continue
        result.loss(f"unmapped_record:{rtype}")

    # Tool calls without a result are incomplete: mark them unknown, never replay.
    for call_id, call in calls.items():
        if call.get("continuity"):
            continue
        if call_id not in completed_calls:
            result.loss("interrupted_tool_calls")
            builder.add(
                "tool.outcome_unknown",
                {"call_id": call_id, "tool": call.get("name"), "replay": "never_automatic"},
                native_id=f"unknown:{call_id}",
                occurred_at=last_ts,
                actor="system",
                authority="tool_observation",
                capture_mode="inferred",
                record_index=call.get("index"),
                record_type="derived/incomplete_tool_call",
            )
    for call_id in pending_continuity:
        result.loss("unacknowledged_continuity_delta")

    session["interrupted"] = interrupted
    events = _finalize(builder, receipts)
    events = _redact_events(events, receipts)
    result.events = events
    result.redaction_receipts = receipts
    result.duplicates_skipped = builder.duplicates
    if result.losses.get("hidden_reasoning_blocks", 0) == 0:
        result.losses["hidden_reasoning_blocks_unavailable"] = 1
    return result


def _looks_failed(output: str) -> bool:
    lowered = output.lower()
    return (
        "exit code: 1" in lowered
        or "exit_code: 1" in lowered
        or lowered.startswith("error")
        or "\nfailed" in lowered
        or "traceback (most recent call last)" in lowered
    )


def _redact_events(events: list[dict[str, Any]], receipts: list[dict[str, str]]) -> list[dict[str, Any]]:
    """Redact secrets, then rebuild the hash chain over the redacted content."""
    cleaned = []
    previous = "sha256:" + "0" * 64
    for event in events:
        event = dict(event)
        event["payload"] = redact_value(event["payload"], receipts)
        event["previous_hash"] = previous
        body = {k: v for k, v in event.items() if k != "event_hash"}
        event["event_hash"] = sha256_json(body)
        previous = event["event_hash"]
        cleaned.append(event)
    return cleaned


def load_broker_journal(path: Path) -> CaptureResult:
    """Load a broker journal (header line followed by canonical events)."""
    records = _read_jsonl(path)
    header = records[0] if records and records[0].get("journal") == "continuity-broker" else {}
    events = [r for r in records if "event_type" in r]
    session = dict(header.get("session") or {})
    result = CaptureResult(
        events=events,
        session=session,
        losses=dict(header.get("losses") or {}),
        redaction_receipts=list(header.get("redaction_receipts") or []),
        source_format="broker_journal",
    )
    return result


def write_broker_journal(
    path: Path,
    events: list[dict[str, Any]],
    session: dict[str, Any],
    losses: dict[str, int],
    receipts: list[dict[str, str]],
) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as fh:
        fh.write(
            canonical_json(
                {
                    "journal": "continuity-broker",
                    "journal_version": "0.1.0",
                    "session": session,
                    "losses": losses,
                    "redaction_receipts": receipts,
                }
            )
            + "\n"
        )
        for event in events:
            fh.write(canonical_json(event) + "\n")


def capture(path: Path) -> CaptureResult:
    fmt = detect_format(path)
    if fmt == "codex_rollout":
        return capture_codex_rollout(path)
    if fmt == "broker_journal":
        return load_broker_journal(path)
    raise ValueError(f"unsupported session format: {fmt}")


def rechain(events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Re-number and re-hash a list of events (used after appending new events)."""
    previous = "sha256:" + "0" * 64
    out = []
    for seq, event in enumerate(events, start=1):
        event = {k: v for k, v in event.items() if k not in {"event_hash"}}
        event["seq"] = seq
        event["id"] = f"evt_{seq:04d}"
        event["previous_hash"] = previous
        event["event_hash"] = sha256_json(event)
        previous = event["event_hash"]
        out.append(event)
    return out
