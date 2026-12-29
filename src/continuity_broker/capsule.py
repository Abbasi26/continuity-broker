"""Agent Execution Capsule export, signing and verification.

Capsule layout::

    capsule/
      manifest.json          file list with SHA-256 digests
      canonical-state.json   typed state graph
      events.ndjson          redacted, hash-chained journal
      loss-report.json       what was not portable, counted exactly
      signatures/capsule.sig.json

Signing uses HMAC-SHA256 (stdlib ``hmac``) over the canonical manifest with a
local symmetric key. HMAC proves integrity and possession of the local key; it
is not a public-key signature. The RFC's Ed25519 profile is listed as follow-up
work in the spike report.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
from pathlib import Path
from typing import Any

from . import SPIKE_VERSION
from .canonical import canonical_json, pretty_json, sha256_hex
from .capture import verify_hash_chain

CAPSULE_FILES = ("canonical-state.json", "events.ndjson", "loss-report.json")


def load_or_create_key(path: Path) -> bytes:
    """Load a local HMAC key, creating it with restrictive permissions if missing."""
    if path.exists():
        return bytes.fromhex(path.read_text(encoding="utf-8").strip())
    path.parent.mkdir(parents=True, exist_ok=True)
    key = secrets.token_bytes(32)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write(key.hex() + "\n")
    return key


def build_loss_report(
    losses: dict[str, int],
    receipts: list[dict[str, str]],
    graph: dict[str, Any],
    target: str | None = None,
) -> dict[str, Any]:
    items = []

    def item(category: str, count: int, disposition: str, note: str) -> None:
        items.append({"category": category, "count": count, "disposition": disposition, "note": note})

    hidden = losses.get("hidden_reasoning_blocks", 0)
    item(
        "hidden_chain_of_thought",
        hidden,
        "unavailable" if hidden else "not_observed",
        "Provider reasoning items are opaque; their content is not exportable and is not reconstructed.",
    )
    item(
        "provider_native_opaque_state",
        losses.get("provider_native_opaque_dropped", 0),
        "dropped_cross_provider",
        "Encrypted provider reasoning is same-provider only and is never compiled into another provider's context.",
    )
    item(
        "platform_instructions",
        losses.get("platform_instruction_messages_excluded", 0),
        "excluded",
        "Platform/developer messages are not user policy and are not ported.",
    )
    item(
        "secrets_redacted",
        len(receipts),
        "redacted",
        "Secret values were replaced before persistence; receipts keep rule id and hash only.",
    )
    item(
        "interrupted_tool_calls",
        len(graph.get("unknown_tool_outcomes", [])),
        "outcome_unknown",
        "Tool calls without a recorded result are marked unknown and are never replayed automatically.",
    )
    item(
        "derived_records",
        sum(len(v) for v in graph.get("derived", {}).values()),
        "kept_separate",
        "Model-derived records are stored separately and never become hard rules.",
    )
    other = {
        k: v for k, v in sorted(losses.items())
        if k not in {"hidden_reasoning_blocks", "provider_native_opaque_dropped",
                     "platform_instruction_messages_excluded", "interrupted_tool_calls"}
    }
    for k, v in other.items():
        item(k, v, "classified", "See capture classification.")
    return {
        "loss_report_version": "0.1.0",
        "target": target,
        "hidden_chain_of_thought": "unavailable" if hidden else "not_observed",
        "items": items,
        "total_non_portable_items": sum(
            i["count"] for i in items
            if i["category"] in {"hidden_chain_of_thought", "provider_native_opaque_state",
                                 "platform_instructions"}
        ),
        "redaction_receipts": receipts,
    }


def export_capsule(
    out_dir: Path,
    *,
    graph: dict[str, Any],
    events: list[dict[str, Any]],
    losses: dict[str, int],
    receipts: list[dict[str, str]],
    session: dict[str, Any],
    key: bytes,
    source_agent: str,
) -> dict[str, Any]:
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "signatures").mkdir(exist_ok=True)

    (out_dir / "canonical-state.json").write_text(pretty_json(graph), encoding="utf-8")
    with (out_dir / "events.ndjson").open("w", encoding="utf-8") as fh:
        for event in events:
            fh.write(canonical_json(event) + "\n")
    loss_report = build_loss_report(losses, receipts, graph)
    (out_dir / "loss-report.json").write_text(pretty_json(loss_report), encoding="utf-8")

    files = []
    for name in CAPSULE_FILES:
        data = (out_dir / name).read_bytes()
        files.append({"path": name, "sha256": sha256_hex(data), "bytes": len(data)})
    manifest = {
        "capsule_version": "0.1.0",
        "producer": f"continuity-broker-spike/{SPIKE_VERSION}",
        "source_agent": source_agent,
        "session_ref": session.get("session_ref"),
        "event_count": len(events),
        "state_hash": graph["state_hash"],
        "journal_head": events[-1]["event_hash"] if events else None,
        "files": files,
    }
    manifest_bytes = pretty_json(manifest).encode("utf-8")
    (out_dir / "manifest.json").write_bytes(manifest_bytes)
    signature = hmac.new(key, canonical_json(manifest).encode("utf-8"), hashlib.sha256).hexdigest()
    sig_doc = {
        "algorithm": "HMAC-SHA256",
        "key_id": "local-spike-key",
        "signed": "canonical_json(manifest.json)",
        "manifest_sha256": sha256_hex(manifest_bytes),
        "signature": signature,
    }
    (out_dir / "signatures" / "capsule.sig.json").write_text(pretty_json(sig_doc), encoding="utf-8")
    manifest["capsule_hash"] = "sha256:" + sha256_hex(manifest_bytes)
    return manifest


def verify_capsule(capsule_dir: Path, key: bytes) -> dict[str, Any]:
    """Verify signature, file digests, state hash and journal hash chain."""
    problems: list[str] = []
    try:
        manifest = json.loads((capsule_dir / "manifest.json").read_text(encoding="utf-8"))
        sig_doc = json.loads((capsule_dir / "signatures" / "capsule.sig.json").read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        return {"valid": False, "problems": [f"unreadable capsule: {exc}"]}

    expected = hmac.new(key, canonical_json(manifest).encode("utf-8"), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected, str(sig_doc.get("signature", ""))):
        problems.append("signature_mismatch")
    for entry in manifest.get("files", []):
        path = capsule_dir / entry["path"]
        if not path.exists():
            problems.append(f"missing_file:{entry['path']}")
        elif sha256_hex(path.read_bytes()) != entry["sha256"]:
            problems.append(f"digest_mismatch:{entry['path']}")
    try:
        graph = json.loads((capsule_dir / "canonical-state.json").read_text(encoding="utf-8"))
        body = {k: v for k, v in graph.items() if k != "state_hash"}
        from .canonical import sha256_json

        if sha256_json(body) != graph.get("state_hash") or graph.get("state_hash") != manifest.get("state_hash"):
            problems.append("state_hash_mismatch")
    except (OSError, json.JSONDecodeError):
        problems.append("unreadable_state")
    try:
        events = [
            json.loads(line)
            for line in (capsule_dir / "events.ndjson").read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
        if not verify_hash_chain(events):
            problems.append("journal_hash_chain_broken")
        if len(events) != manifest.get("event_count"):
            problems.append("event_count_mismatch")
    except (OSError, json.JSONDecodeError):
        problems.append("unreadable_events")
    return {
        "valid": not problems,
        "problems": problems,
        "capsule_hash": "sha256:" + sha256_hex((capsule_dir / "manifest.json").read_bytes()),
        "manifest": manifest,
    }


def read_capsule(capsule_dir: Path) -> tuple[dict[str, Any], list[dict[str, Any]], dict[str, Any]]:
    graph = json.loads((capsule_dir / "canonical-state.json").read_text(encoding="utf-8"))
    events = [
        json.loads(line)
        for line in (capsule_dir / "events.ndjson").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    loss = json.loads((capsule_dir / "loss-report.json").read_text(encoding="utf-8"))
    return graph, events, loss
