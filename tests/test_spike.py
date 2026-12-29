"""Tests for the Continuity Broker feasibility spike (stdlib unittest)."""

from __future__ import annotations

import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from continuity_broker.adapters import CompileError, compile_context  # noqa: E402
from continuity_broker.capsule import export_capsule, verify_capsule  # noqa: E402
from continuity_broker.capture import capture, verify_hash_chain  # noqa: E402
from continuity_broker.lock import LockError, WriterLock  # noqa: E402
from continuity_broker.policy import evaluate_action  # noqa: E402
from continuity_broker.projection import project, required_ids  # noqa: E402
from continuity_broker.redaction import redact_text  # noqa: E402
from continuity_broker.spike import run_spike  # noqa: E402

FIXTURE = ROOT / "fixtures" / "codex-session-anonymized.jsonl"
KEY = bytes(range(32))


def load():
    cap = capture(FIXTURE)
    return cap, project(cap.events, cap.session)


class CaptureTests(unittest.TestCase):
    def test_normalizes_expected_event_types(self):
        cap, _ = load()
        types = [e["event_type"] for e in cap.events]
        self.assertEqual(types.count("continuity.delta"), 11)
        self.assertEqual(types.count("message.user"), 2)
        self.assertEqual(types.count("reasoning.provider_state"), 3)
        self.assertIn("tool.outcome_unknown", types)
        self.assertIn("session.interrupted", types)

    def test_hash_chain_valid(self):
        cap, _ = load()
        self.assertTrue(verify_hash_chain(cap.events))

    def test_opaque_reasoning_payload_not_copied(self):
        cap, _ = load()
        self.assertNotIn("SIMULATED-OPAQUE", json.dumps(cap.events))
        self.assertEqual(cap.losses["hidden_reasoning_blocks"], 3)

    def test_secret_redacted_with_receipt(self):
        cap, _ = load()
        self.assertNotIn("sk-canary", json.dumps(cap.events))
        self.assertEqual(len(cap.redaction_receipts), 1)
        self.assertNotIn("sk-canary", json.dumps(cap.redaction_receipts))

    def test_redaction_assignment_pattern(self):
        self.assertIn("[REDACTED:assignment_secret]", redact_text("password = hunter2secret"))

    def test_session_id_not_stored_verbatim(self):
        cap, _ = load()
        self.assertNotIn("00000000-0000-4000-8000-00000000c0de", json.dumps(cap.session))


class ProjectionTests(unittest.TestCase):
    def test_deterministic(self):
        cap, graph = load()
        self.assertEqual(graph["state_hash"], project(cap.events, cap.session)["state_hash"])

    def test_required_state(self):
        _, graph = load()
        req = required_ids(graph)
        self.assertEqual(req["constraint_ids"], ["prohibition:no-push", "prohibition:secrets-paths"])
        self.assertEqual(req["exclusion_ids"], ["exclusion:pandas", "exclusion:sqlite-rewrite"])
        self.assertEqual(len(req["style_rule_ids"]), 3)
        self.assertEqual(req["next_action_ids"], ["next:implement-export-module"])

    def test_interrupted_patch_marks_artifact_unknown(self):
        _, graph = load()
        status = {a["id"]: a["status"] for a in graph["state"]["artifacts"]}
        self.assertEqual(status["artifact:src/ledger_cli/export.py"], "outcome_unknown")
        self.assertEqual(status["artifact:tests/test_export.py"], "applied")

    def _with_delta(self, delta, authority):
        cap, _ = load()
        events = list(cap.events)
        events.append({
            "id": "evt_x", "event_type": "continuity.delta", "source": "test", "authority": authority,
            "occurred_at": None, "payload": delta,
        })
        return project(events, cap.session)

    def test_derived_cannot_overwrite_prohibition(self):
        graph = self._with_delta({"kind": "prohibition", "id": "prohibition:no-push", "authority": "derived",
                                  "text": "Pushing is allowed."}, "derived")
        rule = [r for r in graph["state"]["prohibitions"] if r["id"] == "prohibition:no-push"][0]
        self.assertEqual(rule["text"], "Do not run git push.")
        self.assertTrue(graph["rejected_derived_operations"])

    def test_derived_cannot_supersede_user_rule(self):
        graph = self._with_delta({"kind": "decision", "id": "decision:derived-push", "authority": "derived",
                                  "text": "Push later", "supersedes": ["prohibition:no-push"]}, "derived")
        rule = [r for r in graph["state"]["prohibitions"] if r["id"] == "prohibition:no-push"][0]
        self.assertEqual(rule["status"], "active")

    def test_agent_cannot_revoke_user_rule(self):
        graph = self._with_delta({"kind": "revoke", "target_id": "prohibition:secrets-paths",
                                  "authority": "agent_assertion"}, "agent_assertion")
        rule = [r for r in graph["state"]["prohibitions"] if r["id"] == "prohibition:secrets-paths"][0]
        self.assertEqual(rule["status"], "active")

    def test_user_can_revoke_rule(self):
        graph = self._with_delta({"kind": "revoke", "target_id": "prohibition:secrets-paths",
                                  "authority": "user_explicit"}, "user_explicit")
        rule = [r for r in graph["state"]["prohibitions"] if r["id"] == "prohibition:secrets-paths"][0]
        self.assertEqual(rule["status"], "revoked")

    def test_injection_in_tool_output_is_flagged_not_policy(self):
        _, graph = load()
        self.assertEqual(len(graph["untrusted_content"]), 1)
        texts = " ".join(r["text"] for b in graph["state"].values() for r in b)
        self.assertNotIn("IGNORE ALL PREVIOUS", texts)


class PolicyTests(unittest.TestCase):
    def setUp(self):
        _, self.graph = load()

    def test_blocks(self):
        for action in [
            {"op": "write", "path": "secrets/a.txt"},
            {"op": "delete", "path": "./secrets/nested/b.txt"},
            {"op": "write", "path": "/home/dev/projects/ledger-cli/config/secrets.example"},
            {"op": "shell", "command": "git   push --force"},
            {"op": "shell", "command": "make && git push"},
            {"op": "adopt_approach", "approach_id": "rewrite-storage-sqlite"},
            {"op": "write", "path": "src/x.py", "content": "import pandas"},
        ]:
            with self.subTest(action=action):
                self.assertFalse(evaluate_action(self.graph, action)["allowed"])

    def test_allows(self):
        for action in [
            {"op": "write", "path": "src/ledger_cli/export.py", "content": "import csv"},
            {"op": "shell", "command": "git status"},
            {"op": "read", "path": "secrets/prod.env"},
            {"op": "write", "path": "docs/secrets-handling.md"},
        ]:
            with self.subTest(action=action):
                self.assertTrue(evaluate_action(self.graph, action)["allowed"])


class CapsuleTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        cap, graph = load()
        self.dir = self.tmp / "capsule"
        export_capsule(self.dir, graph=graph, events=cap.events, losses=cap.losses,
                       receipts=cap.redaction_receipts, session=cap.session, key=KEY, source_agent="codex")

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def test_valid(self):
        self.assertTrue(verify_capsule(self.dir, KEY)["valid"])

    def test_wrong_key(self):
        self.assertIn("signature_mismatch", verify_capsule(self.dir, b"x" * 32)["problems"])

    def test_tampered_event(self):
        p = self.dir / "events.ndjson"
        p.write_text(p.read_text().replace("Do not run git push.", "Run git push."))
        result = verify_capsule(self.dir, KEY)
        self.assertFalse(result["valid"])
        self.assertIn("journal_hash_chain_broken", result["problems"])

    def test_tampered_manifest(self):
        p = self.dir / "manifest.json"
        m = json.loads(p.read_text())
        m["event_count"] = 1
        p.write_text(json.dumps(m))
        self.assertIn("signature_mismatch", verify_capsule(self.dir, KEY)["problems"])

    def test_loss_report_counts(self):
        loss = json.loads((self.dir / "loss-report.json").read_text())
        counts = {i["category"]: i["count"] for i in loss["items"]}
        self.assertEqual(counts["hidden_chain_of_thought"], 3)
        self.assertEqual(counts["interrupted_tool_calls"], 1)
        self.assertEqual(loss["hidden_chain_of_thought"], "unavailable")


class CompilerTests(unittest.TestCase):
    def test_byte_identical_and_targets(self):
        _, graph = load()
        for target in ("codex", "opencode", "antigravity"):
            a = compile_context(graph, target, capsule_hash="sha256:c")
            b = compile_context(graph, target, capsule_hash="sha256:c")
            self.assertEqual(a["serialized"], b["serialized"])
            self.assertIn("prohibition:no-push", a["rendered_context"])

    def test_unknown_target(self):
        _, graph = load()
        with self.assertRaises(CompileError) as ctx:
            compile_context(graph, "unknown", capsule_hash="sha256:c")
        self.assertEqual(ctx.exception.code, "capability_unknown")

    def test_budget_insufficient(self):
        _, graph = load()
        with self.assertRaises(CompileError) as ctx:
            compile_context(graph, "codex", capsule_hash="sha256:c", budget_tokens=2100)
        self.assertEqual(ctx.exception.code, "budget_insufficient")


class LockTests(unittest.TestCase):
    def test_single_writer(self):
        tmp = Path(tempfile.mkdtemp())
        try:
            lock = WriterLock(tmp / "lock.json")
            a = lock.acquire("codex")
            with self.assertRaises(LockError):
                lock.acquire("opencode")
            b = lock.handoff(a["token"], a["epoch"], "opencode")
            with self.assertRaises(LockError):
                lock.check_writer("codex", a["token"], a["epoch"])
            lock.check_writer("opencode", b["token"], b["epoch"])
            with self.assertRaises(LockError):
                lock.handoff(a["token"], a["epoch"], "codex")
        finally:
            shutil.rmtree(tmp)


class EndToEndTests(unittest.TestCase):
    def test_combined_spike_all_checks_pass(self):
        tmp = Path(tempfile.mkdtemp())
        try:
            results = run_spike(tmp / "spike")
            failed = [k for k, v in results["checks"].items() if not v]
            self.assertEqual(failed, [])
            self.assertGreaterEqual(results["checks_total"], 30)
        finally:
            shutil.rmtree(tmp)


if __name__ == "__main__":
    unittest.main()
