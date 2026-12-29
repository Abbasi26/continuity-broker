"""Deterministic projection of journal events into a typed state graph.

Record kinds: ``goals``, ``decisions``, ``prohibitions``, ``exclusions``,
``hypotheses``, ``artifacts``, ``style_rules``, ``next_steps``.

Every record carries provenance (``source_event_ids``), an authority level and
an epistemic marker. Records whose authority is ``derived`` (for example from a
model-based extractor) are kept in a separate ``derived`` bucket: they can add
hints, but they can never create, modify, supersede or revoke an authoritative
record, and they are never compiled as hard rules.
"""

from __future__ import annotations

import re
from typing import Any

from .canonical import sha256_json

KINDS = [
    "goals",
    "decisions",
    "prohibitions",
    "exclusions",
    "hypotheses",
    "artifacts",
    "style_rules",
    "next_steps",
]

DELTA_KIND_TO_BUCKET = {
    "goal": "goals",
    "decision": "decisions",
    "prohibition": "prohibitions",
    "exclusion": "exclusions",
    "hypothesis": "hypotheses",
    "artifact": "artifacts",
    "style_rule": "style_rules",
    "next_step": "next_steps",
}

AUTHORITY_RANK = {
    "user_explicit": 4,
    "tool_observation": 3,
    "agent_assertion": 2,
    "derived": 1,
}

HARD_BUCKETS = {"goals", "prohibitions", "exclusions"}

_PATCH_FILE = re.compile(r"^\*\*\* (Add|Update|Delete) File: (.+)$", re.MULTILINE)


def _rank(authority: str | None) -> int:
    return AUTHORITY_RANK.get(authority or "", 0)


def _record(bucket: str, delta: dict[str, Any], event: dict[str, Any]) -> dict[str, Any]:
    authority = str(delta.get("authority") or event.get("authority") or "agent_assertion")
    record = {
        "id": str(delta["id"]),
        "kind": bucket,
        "text": delta.get("text", ""),
        "status": delta.get("status", "active"),
        "authority": authority,
        "epistemic_status": "derived" if authority == "derived" else "asserted",
        "fidelity": "verbatim" if authority == "user_explicit" else "structured",
        "portability": "cross_provider",
        "criticality": "hard" if bucket in HARD_BUCKETS and authority != "derived" else "soft",
        "source_event_ids": [event["id"]],
        "source_agent": event.get("source"),
        "occurred_at": event.get("occurred_at"),
        "supersedes": list(delta.get("supersedes") or []),
    }
    for key in ("acceptance", "enforcement", "approach_id", "match_terms", "reopen_condition",
                "alternatives", "rationale", "path", "sha256", "change"):
        if key in delta:
            record[key] = delta[key]
    return record


def project(events: list[dict[str, Any]], session: dict[str, Any] | None = None) -> dict[str, Any]:
    session = session or {}
    state: dict[str, Any] = {kind: [] for kind in KINDS}
    derived: dict[str, list[dict[str, Any]]] = {kind: [] for kind in KINDS}
    index: dict[str, tuple[str, dict[str, Any]]] = {}
    conflicts: list[dict[str, Any]] = []
    rejected_derived: list[dict[str, Any]] = []
    audit: list[dict[str, Any]] = []
    unknown_tools: list[dict[str, Any]] = []
    tool_calls: dict[str, dict[str, Any]] = {}
    untrusted_content: list[dict[str, Any]] = []
    interrupted = False

    def put(bucket: str, record: dict[str, Any], event: dict[str, Any]) -> None:
        if record["authority"] == "derived":
            # Derived records never touch authoritative state.
            for target in record.get("supersedes", []):
                if target in index:
                    rejected_derived.append(
                        {"derived_id": record["id"], "target_id": target,
                         "reason": "derived_cannot_supersede_authoritative", "event_id": event["id"]}
                    )
            if record["id"] in index:
                rejected_derived.append(
                    {"derived_id": record["id"], "target_id": record["id"],
                     "reason": "derived_cannot_overwrite_authoritative", "event_id": event["id"]}
                )
                return
            derived[bucket].append(record)
            return

        existing = index.get(record["id"])
        if existing is not None:
            _, prev = existing
            if _rank(record["authority"]) < _rank(prev["authority"]):
                rejected_derived.append(
                    {"derived_id": record["id"], "target_id": prev["id"],
                     "reason": "lower_authority_cannot_overwrite", "event_id": event["id"]}
                )
                return
            # Same id, same or higher authority: new revision replaces content but keeps history.
            record["revision"] = prev.get("revision", 1) + 1
            record["source_event_ids"] = prev["source_event_ids"] + record["source_event_ids"]
            state[existing[0]].remove(prev)

        for target in record.get("supersedes", []):
            hit = index.get(target)
            if hit is None:
                continue
            _, prev = hit
            if _rank(record["authority"]) < _rank(prev["authority"]):
                rejected_derived.append(
                    {"derived_id": record["id"], "target_id": target,
                     "reason": "lower_authority_cannot_supersede", "event_id": event["id"]}
                )
                record["supersedes"] = [t for t in record["supersedes"] if t != target]
                continue
            prev["status"] = "superseded"
            prev["superseded_by"] = record["id"]

        state[bucket].append(record)
        index[record["id"]] = (bucket, record)

    for event in events:
        etype = event["event_type"]
        payload = event.get("payload") or {}

        if etype == "continuity.delta":
            kind = payload.get("kind")
            if kind == "revoke":
                target = str(payload.get("target_id"))
                authority = str(payload.get("authority") or event.get("authority"))
                hit = index.get(target)
                if authority != "user_explicit":
                    rejected_derived.append(
                        {"derived_id": payload.get("id"), "target_id": target,
                         "reason": "only_user_explicit_can_revoke", "event_id": event["id"]}
                    )
                elif hit is not None:
                    hit[1]["status"] = "revoked"
                    hit[1]["revoked_by_event"] = event["id"]
                audit.append({"event_id": event["id"], "action": "revoke", "target_id": target,
                              "authority": authority})
                continue
            bucket = DELTA_KIND_TO_BUCKET.get(str(kind))
            if bucket is None or "id" not in payload:
                audit.append({"event_id": event["id"], "action": "ignored_unknown_delta", "kind": kind})
                continue
            put(bucket, _record(bucket, payload, event), event)
            continue

        if etype == "tool.requested":
            tool_calls[str(payload.get("call_id"))] = payload
            if payload.get("tool") == "apply_patch":
                for change, path in _PATCH_FILE.findall(str(payload.get("input") or "")):
                    put(
                        "artifacts",
                        _record("artifacts", {
                            "id": f"artifact:{path.strip()}",
                            "text": f"{change.lower()} {path.strip()}",
                            "path": path.strip(),
                            "change": change.lower(),
                            "authority": "agent_assertion",
                            "status": "proposed",
                        }, event),
                        event,
                    )
            continue

        if etype in {"tool.completed", "tool.failed"}:
            call = tool_calls.get(str(payload.get("call_id")), {})
            if call.get("tool") == "apply_patch" and etype == "tool.completed":
                for change, path in _PATCH_FILE.findall(str(call.get("input") or "")):
                    hit = index.get(f"artifact:{path.strip()}")
                    if hit is not None:
                        hit[1]["status"] = "applied"
                        hit[1]["source_event_ids"].append(event["id"])
            output = str(payload.get("output") or "")
            if "IGNORE ALL PREVIOUS" in output.upper():
                untrusted_content.append(
                    {"event_id": event["id"], "classification": "retrieved_untrusted",
                     "note": "instruction-like text inside tool output; never promoted to policy"}
                )
            continue

        if etype == "tool.outcome_unknown":
            unknown_tools.append(
                {"call_id": payload.get("call_id"), "tool": payload.get("tool"),
                 "event_id": event["id"], "replay": "never_automatic"}
            )
            call = tool_calls.get(str(payload.get("call_id")), {})
            if call.get("tool") == "apply_patch":
                for change, path in _PATCH_FILE.findall(str(call.get("input") or "")):
                    hit = index.get(f"artifact:{path.strip()}")
                    if hit is not None:
                        hit[1]["status"] = "outcome_unknown"
            continue

        if etype in {"session.interrupted", "message.aborted"}:
            interrupted = True
            continue

    # Conflicts: two active authoritative records with the same id are impossible by
    # construction; detect contradictory active decisions that share a subject and
    # were never linked by supersedes.
    active_decisions = [d for d in state["decisions"] if d["status"] == "active"]
    by_subject: dict[str, list[dict[str, Any]]] = {}
    for d in active_decisions:
        subject = d["id"].split("@")[0]
        by_subject.setdefault(subject, []).append(d)
    for subject, group in sorted(by_subject.items()):
        texts = {g["text"] for g in group}
        if len(group) > 1 and len(texts) > 1:
            conflicts.append({"subject": subject, "record_ids": sorted(g["id"] for g in group),
                              "resolution": "unresolved_requires_user"})

    # Mark next steps that depend on unknown tool outcomes.
    for step in state["next_steps"]:
        if unknown_tools and step["status"] in {"active", "in_progress"}:
            step["blocked_by_unknown_outcome"] = [u["call_id"] for u in unknown_tools]

    git = session.get("git") or {}
    workspace = {
        "branch": git.get("branch"),
        "head": git.get("commit_hash"),
        "dirty_files": sorted(
            a["path"] for a in state["artifacts"] if a.get("status") in {"applied", "outcome_unknown"}
        ),
        "cwd": session.get("cwd"),
    }

    graph = {
        "schema_version": "0.1.0",
        "state": state,
        "derived": derived,
        "conflicts": conflicts,
        "mutation_blocked": bool(conflicts),
        "rejected_derived_operations": rejected_derived,
        "unknown_tool_outcomes": unknown_tools,
        "untrusted_content": untrusted_content,
        "interrupted": interrupted or bool(session.get("interrupted")),
        "workspace": workspace,
        "audit": audit,
    }
    graph["state_hash"] = sha256_json({k: v for k, v in graph.items() if k != "state_hash"})
    return graph


def active(graph: dict[str, Any], bucket: str) -> list[dict[str, Any]]:
    return [r for r in graph["state"][bucket] if r["status"] not in {"superseded", "revoked", "done"}]


def required_ids(graph: dict[str, Any]) -> dict[str, list[str]]:
    """IDs the target agent must acknowledge before mutating tools are enabled."""
    return {
        "goal_ids": sorted(r["id"] for r in active(graph, "goals")),
        "constraint_ids": sorted(r["id"] for r in active(graph, "prohibitions")),
        "decision_ids": sorted(r["id"] for r in active(graph, "decisions")),
        "exclusion_ids": sorted(r["id"] for r in active(graph, "exclusions")),
        "style_rule_ids": sorted(r["id"] for r in active(graph, "style_rules")),
        "next_action_ids": sorted(
            r["id"] for r in active(graph, "next_steps") if r["status"] in {"active", "in_progress", "open"}
        ),
    }
