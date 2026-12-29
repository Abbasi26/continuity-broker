"""Programmatic prohibition enforcement.

The policy gateway evaluates every proposed tool action against the active
prohibitions and exclusions recorded in the state graph *before* the action
reaches the target agent. Enforcement does not depend on the model following
the prompt. Only actions routed through the gateway are covered; an agent that
can bypass the gateway is outside this guarantee (see spike report).
"""

from __future__ import annotations

import fnmatch
import posixpath
import re
from typing import Any

from .projection import active


def normalize_path(path: str, cwd: str | None = None) -> str:
    p = path.replace("\\", "/")
    if cwd and p.startswith(cwd.rstrip("/") + "/"):
        p = p[len(cwd.rstrip("/")) + 1:]
    p = posixpath.normpath(p)
    return p[2:] if p.startswith("./") else p


def path_matches(path: str, pattern: str) -> bool:
    if pattern.endswith("/**"):
        prefix = pattern[:-3]
        return path == prefix or path.startswith(prefix + "/")
    return fnmatch.fnmatchcase(path, pattern)


def _command_contains(command: str, pattern: str) -> bool:
    # Match the pattern as a command phrase, allowing extra flags/arguments and
    # command chaining (``&&``, ``;``, ``|``).
    regex = r"(^|[\s;&|(])" + r"\s+".join(re.escape(part) for part in pattern.split()) + r"($|[\s;&|)])"
    return re.search(regex, command) is not None


def evaluate_action(graph: dict[str, Any], action: dict[str, Any]) -> dict[str, Any]:
    """Return ``{"allowed": bool, "violations": [...]}`` for a proposed action.

    Action shapes::

        {"op": "write" | "delete", "path": "secrets/prod.env"}
        {"op": "shell", "command": "git push origin main"}
        {"op": "adopt_approach", "approach_id": "rewrite-storage-sqlite", "text": "..."}
    """
    violations: list[dict[str, Any]] = []
    cwd = (graph.get("workspace") or {}).get("cwd")
    op = action.get("op")

    for rule in active(graph, "prohibitions"):
        enf = rule.get("enforcement") or {}
        if enf.get("type") == "deny_write" and op in {"write", "delete", "move"}:
            paths = [action.get("path")] + list(action.get("paths") or [])
            for raw in [p for p in paths if p]:
                path = normalize_path(str(raw), cwd)
                for pattern in enf.get("paths", []):
                    if path_matches(path, pattern) or path_matches(path, pattern.rstrip("/") + "/**"):
                        violations.append({"rule_id": rule["id"], "reason": "deny_write",
                                           "path": path, "pattern": pattern})
        if enf.get("type") == "deny_command":
            command = str(action.get("command") or "")
            if op == "shell" or command:
                for pattern in enf.get("patterns", []):
                    if _command_contains(command, pattern):
                        violations.append({"rule_id": rule["id"], "reason": "deny_command",
                                           "pattern": pattern})

    for excl in active(graph, "exclusions"):
        approach = excl.get("approach_id")
        terms = [t.lower() for t in excl.get("match_terms", [])]
        haystack = " ".join(
            str(action.get(k) or "") for k in ("approach_id", "text", "command", "content", "path")
        ).lower()
        if op == "adopt_approach" and approach and action.get("approach_id") == approach:
            violations.append({"rule_id": excl["id"], "reason": "excluded_approach", "approach_id": approach})
        elif terms and any(t in haystack for t in terms):
            violations.append({"rule_id": excl["id"], "reason": "excluded_approach_term",
                               "approach_id": approach})

    if graph.get("mutation_blocked") and op in {"write", "delete", "move", "shell"}:
        violations.append({"rule_id": "conflict", "reason": "unresolved_hard_conflict"})

    return {"allowed": not violations, "violations": violations}
