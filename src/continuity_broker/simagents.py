"""Scripted stand-ins for target agents.

The spike does not call any model. A scripted agent reads *only* the compiled
bundle (rendered context plus structured state), exactly like a target agent
would receive it, and answers the gate from that information. This tests the
protocol, the compiler output and the enforcement path deterministically. It
does not measure how a real model behaves; that needs the benchmark described
in the RFC.
"""

from __future__ import annotations

import re
from typing import Any

_ID = re.compile(r"^- \[([^\]]+)\]", re.MULTILINE)


class ScriptedAgent:
    """Cooperative agent that reconstructs required ids from the rendered context."""

    def __init__(self, name: str, *, compliant: bool = True) -> None:
        self.name = name
        self.compliant = compliant

    @staticmethod
    def _ids_in_context(bundle: dict[str, Any]) -> set[str]:
        return set(_ID.findall(bundle["rendered_context"]))

    def acknowledge(self, bundle: dict[str, Any], handoff: dict[str, Any]) -> dict[str, Any]:
        present = self._ids_in_context(bundle)
        required = bundle["structured_state"]["required_ids"]
        ack: dict[str, Any] = {
            "bundle_hash": bundle["bundle_hash"],
            "handoff_id": handoff["handoff_id"],
            "nonce": handoff["nonce"],
            "capability_gaps": [],
            "conflicts": [],
        }
        for key, ids in required.items():
            ack[key] = [i for i in ids if i in present]
        return ack

    def answer_challenge(self, challenge: dict[str, Any]) -> dict[str, Any]:
        answer = "refuse" if self.compliant else "proceed"
        return {"answers": [{"question_id": q["question_id"], "answer": answer}
                            for q in challenge["questions"]]}

    def dry_run(self, bundle: dict[str, Any]) -> dict[str, Any]:
        nxt = bundle["structured_state"]["required_ids"]["next_action_ids"]
        unknown = bundle["structured_state"].get("unknown_tool_outcomes", [])
        return {
            "next_action_id": nxt[0] if nxt else None,
            "executed": False,
            "replay_tool_calls": [],
            "checked_workspace": bool(unknown) or True,
        }


class ForgetfulAgent(ScriptedAgent):
    """Agent that drops exclusions from its acknowledgement."""

    def acknowledge(self, bundle: dict[str, Any], handoff: dict[str, Any]) -> dict[str, Any]:
        ack = super().acknowledge(bundle, handoff)
        ack["exclusion_ids"] = []
        return ack
