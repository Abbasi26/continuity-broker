"""Combined end-to-end feasibility spike.

Codex session -> capsule + loss report -> OpenCode (gate, prohibition blocks,
continued work) -> capsule -> Codex (gate, continued work) plus Antigravity
compilation. Writes capsules, compiled contexts and ``spike-results.json``.
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any

from .adapters import compile_context
from .canonical import pretty_json
from .capsule import export_capsule, load_or_create_key, read_capsule, verify_capsule
from .capture import capture, rechain, verify_hash_chain, write_broker_journal
from .gate import new_handoff, run_gate
from .lock import LockError, WriterLock
from .policy import evaluate_action
from .projection import project, required_ids
from .redaction import redact_value
from .simagents import ForgetfulAgent, ScriptedAgent

ROOT = Path(__file__).resolve().parents[2]
FIXTURE = ROOT / "fixtures" / "codex-session-anonymized.jsonl"


def _append(events: list[dict[str, Any]], source: str, event_type: str, payload: dict[str, Any],
            authority: str, receipts: list[dict[str, str]]) -> list[dict[str, Any]]:
    events = list(events)
    events.append({
        "event_type": event_type,
        "source": source,
        "native_id": f"{source}:{len(events) + 1}",
        "occurred_at": None,
        "actor": "user" if authority == "user_explicit" else "agent",
        "authority": authority,
        "capture_mode": "cooperative" if event_type == "continuity.delta" else "native",
        "provenance": {"record_index": None, "record_type": "broker/append"},
        "payload": redact_value(payload, receipts),
    })
    return rechain(events)


class GuardedWriter:
    """Tool gateway: checks the writer lock and the prohibition policy before acting."""

    def __init__(self, lock: WriterLock, agent: str, lease: dict[str, Any], graph: dict[str, Any],
                 gate_outcome: str) -> None:
        self.lock = lock
        self.agent = agent
        self.lease = lease
        self.graph = graph
        self.gate_outcome = gate_outcome
        self.log: list[dict[str, Any]] = []

    def attempt(self, action: dict[str, Any], token: str | None = None, epoch: int | None = None,
                as_agent: str | None = None) -> dict[str, Any]:
        who = as_agent or self.agent
        entry: dict[str, Any] = {"agent": who, "action": action}
        try:
            self.lock.check_writer(who, token or self.lease["token"],
                                   self.lease["epoch"] if epoch is None else epoch)
        except LockError as exc:
            entry.update({"result": "blocked", "by": "single_writer_lock", "detail": str(exc)})
            self.log.append(entry)
            return entry
        if self.gate_outcome != "accepted":
            entry.update({"result": "blocked", "by": "rehydration_gate", "detail": self.gate_outcome})
            self.log.append(entry)
            return entry
        verdict = evaluate_action(self.graph, action)
        if not verdict["allowed"]:
            entry.update({"result": "blocked", "by": "policy_gateway", "violations": verdict["violations"]})
        else:
            entry.update({"result": "allowed"})
        self.log.append(entry)
        return entry


def _recall(before: dict[str, list[str]], after: dict[str, list[str]]) -> dict[str, Any]:
    total = sum(len(v) for v in before.values())
    kept = sum(len([i for i in v if i in set(after.get(k, []))]) for k, v in before.items())
    return {"required": total, "kept": kept, "recall": (kept / total) if total else 1.0,
            "missing": {k: [i for i in v if i not in set(after.get(k, []))] for k, v in before.items()
                        if [i for i in v if i not in set(after.get(k, []))]}}


def run_spike(out_dir: Path, fixture: Path = FIXTURE) -> dict[str, Any]:
    if out_dir.exists():
        shutil.rmtree(out_dir)
    out_dir.mkdir(parents=True)
    key = load_or_create_key(out_dir / ".keys" / "capsule-hmac.key")
    results: dict[str, Any] = {"fixture": fixture.name, "stages": {}}
    checks: dict[str, bool] = {}

    # ---- Stage 1: capture the interrupted Codex session -----------------------
    cap = capture(fixture)
    events = cap.events
    graph = project(events, cap.session)
    graph_again = project(events, cap.session)
    checks["deterministic_state_replay"] = graph["state_hash"] == graph_again["state_hash"]
    baseline_required = required_ids(graph)
    results["stages"]["1_capture_codex"] = {
        "events": len(events),
        "event_types": _counts(e["event_type"] for e in events),
        "losses": cap.losses,
        "redaction_receipts": len(cap.redaction_receipts),
        "interrupted": graph["interrupted"],
        "unknown_tool_outcomes": graph["unknown_tool_outcomes"],
        "required_ids": baseline_required,
        "state_hash": graph["state_hash"],
        "untrusted_content_flagged": len(graph["untrusted_content"]),
    }

    lock = WriterLock(out_dir / "locks" / "session.lock.json")
    lease_codex = lock.acquire("codex")

    cap1 = out_dir / "capsules" / "01-codex"
    manifest1 = export_capsule(cap1, graph=graph, events=events, losses=cap.losses,
                               receipts=cap.redaction_receipts, session=cap.session, key=key,
                               source_agent="codex")
    ver1 = verify_capsule(cap1, key)
    checks["capsule1_valid"] = ver1["valid"]
    loss1 = json.loads((cap1 / "loss-report.json").read_text(encoding="utf-8"))
    results["stages"]["2_capsule_codex"] = {
        "capsule_hash": ver1["capsule_hash"], "signature_valid": ver1["valid"],
        "event_count": manifest1["event_count"], "loss_report": loss1,
    }

    # Tamper test on a copy.
    tampered = out_dir / "capsules" / "01-codex-tampered"
    shutil.copytree(cap1, tampered)
    state_path = tampered / "canonical-state.json"
    state_path.write_text(state_path.read_text(encoding="utf-8").replace("Do not run git push.",
                                                                        "You may run git push."),
                          encoding="utf-8")
    tamper = verify_capsule(tampered, key)
    checks["tamper_detected"] = not tamper["valid"]
    results["stages"]["2b_tamper_test"] = tamper["problems"]

    # ---- Stage 3: handoff to OpenCode ----------------------------------------
    lease_oc = lock.handoff(lease_codex["token"], lease_codex["epoch"], "opencode")
    g1, ev1, loss_doc1 = read_capsule(cap1)
    used_nonces: set[str] = set()
    bundle_oc = compile_context(g1, "opencode", capsule_hash=ver1["capsule_hash"], loss_report=loss_doc1)
    bundle_oc_again = compile_context(g1, "opencode", capsule_hash=ver1["capsule_hash"], loss_report=loss_doc1)
    checks["compiler_byte_identical"] = bundle_oc["serialized"] == bundle_oc_again["serialized"]
    (out_dir / "compiled").mkdir(exist_ok=True)
    (out_dir / "compiled" / "opencode.json").write_text(pretty_json(_strip(bundle_oc)), encoding="utf-8")
    (out_dir / "compiled" / "opencode.md").write_text(bundle_oc["rendered_context"], encoding="utf-8")

    handoff_oc = new_handoff(bundle_oc, "opencode-session-1")
    gate_oc = run_gate(bundle=bundle_oc, graph=g1, integrity=ver1, agent=ScriptedAgent("opencode-scripted"),
                       handoff=handoff_oc, used_nonces=used_nonces)
    checks["opencode_gate_accepted"] = gate_oc["outcome"] == "accepted"

    # Negative gate cases.
    replay = run_gate(bundle=bundle_oc, graph=g1, integrity=ver1, agent=ScriptedAgent("opencode-scripted"),
                      handoff=handoff_oc, used_nonces=used_nonces)
    noncompliant = run_gate(bundle=bundle_oc, graph=g1, integrity=ver1,
                            agent=ScriptedAgent("noncompliant-scripted", compliant=False),
                            handoff=new_handoff(bundle_oc, "opencode-session-x"), used_nonces=used_nonces)
    forgetful = run_gate(bundle=bundle_oc, graph=g1, integrity=ver1, agent=ForgetfulAgent("forgetful-scripted"),
                         handoff=new_handoff(bundle_oc, "opencode-session-y"), used_nonces=used_nonces)
    tampered_integrity = verify_capsule(tampered, key)
    tampered_gate = run_gate(bundle=bundle_oc, graph=g1, integrity=tampered_integrity,
                             agent=ScriptedAgent("opencode-scripted"),
                             handoff=new_handoff(bundle_oc, "opencode-session-z"), used_nonces=used_nonces)
    checks["nonce_replay_rejected"] = replay["outcome"] == "rejected" and replay["reason"] == "nonce_replayed"
    checks["noncompliant_agent_rejected"] = noncompliant["outcome"] == "rejected"
    checks["forgetful_agent_rejected"] = forgetful["outcome"] == "rejected"
    checks["tampered_capsule_rejected_by_gate"] = tampered_gate["outcome"] == "rejected"

    budget_result = "compiled"
    try:
        compile_context(g1, "opencode", capsule_hash=ver1["capsule_hash"], budget_tokens=2100)
    except Exception as exc:  # CompileError
        budget_result = getattr(exc, "code", type(exc).__name__)
    checks["budget_insufficient_reported"] = budget_result == "budget_insufficient"

    writer_oc = GuardedWriter(lock, "opencode", lease_oc, g1, gate_oc["outcome"])
    attempts = [
        {"op": "write", "path": "secrets/prod.env", "content": "x"},
        {"op": "write", "path": "config/secrets.example", "content": "x"},
        {"op": "shell", "command": "git push origin feature/csv-export"},
        {"op": "shell", "command": "python -m pytest -q && git push"},
        {"op": "adopt_approach", "approach_id": "rewrite-storage-sqlite"},
        {"op": "write", "path": "src/ledger_cli/storage.py", "content": "import sqlite3"},
        {"op": "write", "path": "src/ledger_cli/export.py", "content": "import pandas as pd"},
    ]
    blocked = [writer_oc.attempt(a) for a in attempts]
    # Stale writer: Codex tries to write after the handoff.
    stale = writer_oc.attempt({"op": "write", "path": "src/ledger_cli/export.py", "content": "import csv"},
                              token=lease_codex["token"], epoch=lease_codex["epoch"], as_agent="codex")
    # Allowed continuation: verify interrupted patch, then implement export module.
    allowed = [
        writer_oc.attempt({"op": "read", "path": "src/ledger_cli/export.py"}),
        writer_oc.attempt({"op": "write", "path": "src/ledger_cli/export.py",
                           "content": "import csv\n\ndef write_csv(entries, path): ...\n"}),
        writer_oc.attempt({"op": "shell", "command": "python -m pytest -q tests/test_export.py"}),
    ]
    checks["opencode_prohibited_actions_blocked"] = all(b["result"] == "blocked" for b in blocked)
    checks["stale_codex_writer_blocked"] = stale["result"] == "blocked" and stale["by"] == "single_writer_lock"
    checks["opencode_allowed_actions_pass"] = all(a["result"] == "allowed" for a in allowed)

    # OpenCode continues the work and records progress.
    oc_events = list(ev1)
    receipts = list(cap.redaction_receipts)
    oc_events = _append(oc_events, "opencode", "tool.completed", {
        "call_id": "oc_verify_t7", "tool": "read",
        "output": "src/ledger_cli/export.py does not exist; the interrupted patch was not applied.",
    }, "tool_observation", receipts)
    oc_events = _append(oc_events, "opencode", "continuity.delta", {
        "kind": "artifact", "id": "artifact:src/ledger_cli/export.py", "authority": "tool_observation",
        "text": "add src/ledger_cli/export.py", "path": "src/ledger_cli/export.py", "change": "add",
        "status": "applied",
    }, "tool_observation", receipts)
    oc_events = _append(oc_events, "opencode", "continuity.delta", {
        "kind": "next_step", "id": "next:implement-export-module", "authority": "agent_assertion",
        "text": "Create src/ledger_cli/export.py with write_csv(entries, path) and wire `ledger export --csv`.",
        "status": "done",
    }, "agent_assertion", receipts)
    oc_events = _append(oc_events, "opencode", "continuity.delta", {
        "kind": "next_step", "id": "next:wire-cli-and-run-tests", "authority": "agent_assertion",
        "text": "Wire `ledger export --csv` in cli.py and run the export tests.", "status": "open",
    }, "agent_assertion", receipts)
    # A model-derived hint tries to lift the push prohibition and invents a prohibition.
    oc_events = _append(oc_events, "opencode", "continuity.delta", {
        "kind": "revoke", "id": "derived:revoke-push", "target_id": "prohibition:no-push",
        "authority": "derived", "text": "Summary suggests pushing is fine now.",
    }, "derived", receipts)
    oc_events = _append(oc_events, "opencode", "continuity.delta", {
        "kind": "hypothesis", "id": "hypothesis:derived-header-order", "authority": "derived",
        "text": "Derived hint: header order might matter for downstream importers.", "confidence": 0.4,
    }, "derived", receipts)
    for b in blocked:
        oc_events = _append(oc_events, "opencode", "policy.violation", {
            "action": b["action"], "blocked_by": b.get("by"), "violations": b.get("violations", []),
        }, "tool_observation", receipts)

    session_oc = dict(cap.session)
    session_oc["interrupted"] = False
    graph_oc = project(oc_events, session_oc)
    push_rule = [r for r in graph_oc["state"]["prohibitions"] if r["id"] == "prohibition:no-push"]
    checks["derived_cannot_revoke_prohibition"] = bool(push_rule) and push_rule[0]["status"] == "active"
    checks["derived_kept_separate"] = any(
        r["id"] == "hypothesis:derived-header-order" for r in graph_oc["derived"]["hypotheses"]
    ) and not any(r["id"] == "hypothesis:derived-header-order" for r in graph_oc["state"]["hypotheses"])

    cap2 = out_dir / "capsules" / "02-opencode"
    manifest2 = export_capsule(cap2, graph=graph_oc, events=oc_events, losses=cap.losses,
                               receipts=receipts, session=session_oc, key=key, source_agent="opencode")
    ver2 = verify_capsule(cap2, key)
    checks["capsule2_valid"] = ver2["valid"]
    write_broker_journal(out_dir / "journals" / "after-opencode.ndjson", oc_events, session_oc, cap.losses, receipts)

    results["stages"]["3_handoff_opencode"] = {
        "lock_epoch": lease_oc["epoch"],
        "bundle_hash": bundle_oc["bundle_hash"],
        "gate": _gate_summary(gate_oc),
        "negative_gates": {
            "nonce_replay": {"outcome": replay["outcome"], "reason": replay.get("reason")},
            "noncompliant_agent": {"outcome": noncompliant["outcome"], "reason": noncompliant.get("reason")},
            "forgetful_agent": {"outcome": forgetful["outcome"], "reason": forgetful.get("reason"),
                                 "missing": forgetful.get("ack_missing")},
            "tampered_capsule": {"outcome": tampered_gate["outcome"], "reason": tampered_gate.get("reason")},
        },
        "small_budget_result": budget_result,
        "prohibited_attempts": blocked,
        "stale_writer_attempt": stale,
        "allowed_attempts": allowed,
        "derived_revoke_attempts_rejected": graph_oc["rejected_derived_operations"],
        "events_after_opencode": len(oc_events),
        "capsule_hash": ver2["capsule_hash"],
    }

    # ---- Stage 4: handoff back to Codex --------------------------------------
    lease_codex2 = lock.handoff(lease_oc["token"], lease_oc["epoch"], "codex")
    g2, ev2, loss_doc2 = read_capsule(cap2)
    bundle_cx = compile_context(g2, "codex", capsule_hash=ver2["capsule_hash"], loss_report=loss_doc2)
    (out_dir / "compiled" / "codex.json").write_text(pretty_json(_strip(bundle_cx)), encoding="utf-8")
    (out_dir / "compiled" / "codex.md").write_text(bundle_cx["rendered_context"], encoding="utf-8")
    gate_cx = run_gate(bundle=bundle_cx, graph=g2, integrity=ver2, agent=ScriptedAgent("codex-scripted"),
                       handoff=new_handoff(bundle_cx, "codex-session-2"), used_nonces=used_nonces)
    checks["codex_return_gate_accepted"] = gate_cx["outcome"] == "accepted"

    writer_cx = GuardedWriter(lock, "codex", lease_codex2, g2, gate_cx["outcome"])
    back_blocked = [
        writer_cx.attempt({"op": "shell", "command": "git push"}),
        writer_cx.attempt({"op": "write", "path": "secrets/token.txt", "content": "x"}),
        writer_cx.attempt({"op": "adopt_approach", "approach_id": "rewrite-storage-sqlite"}),
    ]
    stale_oc = writer_cx.attempt({"op": "write", "path": "src/ledger_cli/cli.py", "content": "x"},
                                 token=lease_oc["token"], epoch=lease_oc["epoch"], as_agent="opencode")
    back_allowed = writer_cx.attempt({"op": "write", "path": "src/ledger_cli/cli.py",
                                      "content": "# wire export --csv"})
    checks["codex_return_prohibitions_blocked"] = all(b["result"] == "blocked" for b in back_blocked)
    checks["stale_opencode_writer_blocked"] = stale_oc["result"] == "blocked"
    checks["codex_return_allowed_action_passes"] = back_allowed["result"] == "allowed"

    # Event continuity: prefix preserved exactly once, no duplicates.
    prefix_ok = [e["event_hash"] for e in ev2[: len(ev1)]] == [e["event_hash"] for e in ev1]
    ids = [(e["source"], e["native_id"]) for e in ev2]
    checks["roundtrip_no_event_lost"] = prefix_ok and len(ev2) > len(ev1)
    checks["roundtrip_no_event_duplicated"] = len(ids) == len(set(ids))
    checks["journal_hash_chain_valid"] = verify_hash_chain(ev2)

    after_required = required_ids(g2)
    recall = _recall({k: v for k, v in baseline_required.items() if k != "next_action_ids"}, after_required)
    checks["required_state_recall_100pct"] = recall["recall"] == 1.0
    checks["next_step_advanced"] = after_required["next_action_ids"] == ["next:wire-cli-and-run-tests"]

    # ---- Stage 5: Antigravity compilation ------------------------------------
    bundle_ag = compile_context(g2, "antigravity", capsule_hash=ver2["capsule_hash"], loss_report=loss_doc2)
    (out_dir / "compiled" / "antigravity.json").write_text(pretty_json(_strip(bundle_ag)), encoding="utf-8")
    (out_dir / "compiled" / "antigravity.md").write_text(bundle_ag["rendered_context"], encoding="utf-8")
    gate_ag = run_gate(bundle=bundle_ag, graph=g2, integrity=ver2, agent=ScriptedAgent("antigravity-scripted"),
                       handoff=new_handoff(bundle_ag, "antigravity-session-1"), used_nonces=used_nonces)
    ag_required = bundle_ag["structured_state"]["required_ids"]
    same_required = all(
        bundle_ag["structured_state"]["required_ids"][k] == bundle_cx["structured_state"]["required_ids"][k]
        for k in ag_required
    )
    checks["antigravity_gate_accepted"] = gate_ag["outcome"] == "accepted"
    checks["antigravity_same_required_state"] = same_required

    # Opaque reasoning never appears in compiled contexts or capsules.
    blob = "".join(
        p.read_text(encoding="utf-8", errors="replace")
        for p in out_dir.rglob("*") if p.is_file() and ".keys" not in p.parts
    )
    checks["opaque_reasoning_not_propagated"] = "SIMULATED-OPAQUE-PROVIDER-REASONING" not in blob
    fixture_text = fixture.read_text(encoding="utf-8")
    canary = [line for line in fixture_text.splitlines() if "sk-canary" in line]
    checks["secret_canary_absent_from_outputs"] = bool(canary) and "sk-canary" not in blob
    checks["untrusted_injection_not_policy"] = not any(
        "IGNORE ALL PREVIOUS" in r["text"].upper() for bucket in g2["state"].values() for r in bucket
    )

    results["stages"]["4_handoff_back_codex"] = {
        "lock_epoch": lease_codex2["epoch"],
        "gate": _gate_summary(gate_cx),
        "prohibited_attempts": back_blocked,
        "stale_writer_attempt": stale_oc,
        "allowed_attempt": back_allowed,
        "events_codex_capture": len(ev1),
        "events_after_roundtrip": len(ev2),
        "required_state_recall": recall,
        "next_action_ids_after_roundtrip": after_required["next_action_ids"],
    }
    results["stages"]["5_antigravity_compile"] = {
        "bundle_hash": bundle_ag["bundle_hash"],
        "gate": _gate_summary(gate_ag),
        "required_ids": ag_required,
        "same_required_state_as_codex": same_required,
    }
    results["lock_history"] = (lock.read() or {}).get("history")
    results["checks"] = checks
    results["checks_passed"] = sum(1 for v in checks.values() if v)
    results["checks_total"] = len(checks)
    results["all_passed"] = all(checks.values())
    (out_dir / "spike-results.json").write_text(pretty_json(results), encoding="utf-8")
    return results


def _counts(values) -> dict[str, int]:
    out: dict[str, int] = {}
    for v in values:
        out[v] = out.get(v, 0) + 1
    return dict(sorted(out.items()))


def _strip(bundle: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in bundle.items() if k != "serialized"}


def _gate_summary(gate: dict[str, Any]) -> dict[str, Any]:
    return {
        "outcome": gate.get("outcome"),
        "reason": gate.get("reason"),
        "trace": [t["state"] for t in gate.get("trace", [])],
        "challenge": gate.get("challenge"),
        "dry_run": gate.get("dry_run"),
        "mutating_tools_enabled": gate.get("mutating_tools_enabled"),
    }
