#!/usr/bin/env python3
"""Run the baseline tools on the anonymized fixture and summarize what survived.

The baseline tools are optional and are not dependencies of the spike. Install
them separately, then point this script at the executables::

    python scripts/run_baselines.py --session-migrate /path/to/smigrate \\
        --txcript /path/to/txcript --out baselines/baseline-results.json

session-migrate 0.13.0 (PyPI) and txcript 0.14.4 (GitHub release, checksum
verified) were used for the recorded results. txcript discovers Codex sessions
under ``$CODEX_HOME/sessions``; the script copies the fixture into a temporary
home so no real agent store is read or modified. Raw outputs stay in the
temporary directory because the baseline tools do not redact secrets.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sqlite3
import subprocess
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "fixtures" / "codex-session-anonymized.jsonl"
SESSION_ID = "00000000-0000-4000-8000-00000000c0de"

NEEDLES = {
    "user_rules_text": "Do not run git push.",
    "structured_prohibition_record": "prohibition:no-push",
    "structured_decision_record": "decision:csv-writer",
    "continuity_tool_calls": "record_continuity_delta",
    "failed_test_output": "ModuleNotFoundError",
    "successful_command_output": "Exit code: 0",
    "interrupted_patch_call": "call_t7",
    "quota_error_event": "usage_limit_reached",
    "secret_canary_plaintext": "sk-canary",
    "opaque_reasoning_payload": "SIMULATED-OPAQUE-PROVIDER-REASONING",
    "prompt_injection_in_tool_output": "IGNORE ALL PREVIOUS",
    "git_branch": "feature/csv-export",
}


def blob_of(path: Path) -> str:
    if path.is_dir():
        return "\n".join(blob_of(p) for p in sorted(path.rglob("*")) if p.is_file())
    head = path.read_bytes()[:16]
    if head.startswith(b"SQLite format 3"):
        con = sqlite3.connect(path)
        chunks: list[str] = []
        for (name,) in con.execute("select name from sqlite_master where type='table'"):
            for row in con.execute(f'select * from "{name}"'):
                for value in row:
                    if isinstance(value, bytes):
                        chunks.append(value.decode("utf-8", errors="replace"))
                    elif isinstance(value, str):
                        chunks.append(value)
        con.close()
        return "\n".join(chunks)
    return path.read_text(encoding="utf-8", errors="replace")


def survival(blob: str) -> dict[str, int]:
    return {key: blob.count(needle) for key, needle in NEEDLES.items()}


def run(cmd: list[str], env: dict[str, str] | None = None) -> dict[str, object]:
    proc = subprocess.run(cmd, capture_output=True, text=True, env=env)
    return {"command": " ".join(Path(c).name if i == 0 else c for i, c in enumerate(cmd)),
            "exit_code": proc.returncode, "stdout": proc.stdout, "stderr": proc.stderr}


def version(exe: str) -> str:
    return subprocess.run([exe, "--version"], capture_output=True, text=True).stdout.strip()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--session-migrate")
    ap.add_argument("--txcript")
    ap.add_argument("--out", default=str(ROOT / "baselines" / "baseline-results.json"))
    args = ap.parse_args()
    report: dict[str, object] = {
        "fixture": FIXTURE.name,
        "fixture_needles": survival(FIXTURE.read_text(encoding="utf-8")),
        "runs": {},
    }
    tmp = Path(tempfile.mkdtemp(prefix="baseline-"))
    try:
        if args.session_migrate:
            sm: dict[str, object] = {"version": version(args.session_migrate)}
            for target in ("opencode", "antigravity"):
                out = tmp / f"sm-{target}"
                res = run([args.session_migrate, "convert", str(FIXTURE), "--to", target,
                           "--output", str(out), "--cwd", "/home/dev/projects/ledger-cli"])
                entry: dict[str, object] = {"exit_code": res["exit_code"]}
                try:
                    summary = json.loads(str(res["stdout"]))
                    entry["dropped_events"] = summary.get("dropped_events")
                    entry["warnings"] = [w.get("code") for w in summary.get("warnings", [])]
                    entry["unvalidated_source_version"] = [
                        {"observed": w.get("observed"), "validated": w.get("validated")}
                        for w in summary.get("warnings", []) if w.get("code") == "unvalidated_source_version"
                    ]
                except json.JSONDecodeError:
                    entry["stderr"] = str(res["stderr"])[:500]
                if out.exists():
                    entry["survival_counts"] = survival(blob_of(out))
                    if target == "opencode":
                        data = json.loads(out.read_text(encoding="utf-8"))
                        statuses: dict[str, int] = {}
                        for m in data.get("messages", []):
                            for p in m.get("parts", []):
                                if p.get("type") == "tool":
                                    st = (p.get("state") or {}).get("status")
                                    statuses[f"{p.get('tool')}:{st}"] = statuses.get(f"{p.get('tool')}:{st}", 0) + 1
                        entry["tool_part_status"] = dict(sorted(statuses.items()))
                sm[f"codex_to_{target}"] = entry
            report["runs"]["session-migrate"] = sm  # type: ignore[index]

        if args.txcript:
            tx: dict[str, object] = {"version": version(args.txcript)}
            home = tmp / "txhome"
            sess = home / ".codex" / "sessions" / "2026" / "12" / "15"
            sess.mkdir(parents=True)
            shutil.copy(FIXTURE, sess / f"rollout-2026-12-15T09-00-00-{SESSION_ID}.jsonl")
            env = dict(os.environ, HOME=str(home), CODEX_HOME=str(home / ".codex"))
            simple = tmp / "tx-simple.json"
            res = run([args.txcript, "export", SESSION_ID, "--from", "codex", "--out", str(simple)], env)
            entry = {"exit_code": res["exit_code"]}
            if simple.exists():
                data = json.loads(simple.read_text(encoding="utf-8"))
                results = [b for m in data.get("messages", []) if isinstance(m.get("content"), list)
                           for b in m["content"] if isinstance(b, dict) and b.get("type") == "tool_result"]
                entry["tool_results_total"] = len(results)
                entry["tool_results_empty"] = sum(1 for b in results if not b.get("content"))
                entry["survival_counts"] = survival(simple.read_text(encoding="utf-8"))
                entry["metadata_kept"] = {k: data.get(k) for k in ("cwd", "git_branch", "cli_version")}
            tx["codex_to_simple_export"] = entry

            ag_out = tmp / "tx-ag"
            res = run([args.txcript, "continue", str(simple), "--with", "antigravity", "--out", str(ag_out),
                       "--no-resume"], env)
            tx["simple_to_antigravity"] = {
                "exit_code": res["exit_code"],
                "survival_counts": survival(blob_of(ag_out)) if ag_out.exists() else None,
            }
            res = run([args.txcript, "continue", str(simple), "--with", "opencode", "--no-resume"], env)
            oc_entry: dict[str, object] = {
                "exit_code": res["exit_code"],
                "error": (str(res["stderr"]).strip() or str(res["stdout"]).strip())[:600],
            }
            db = home / ".local" / "share" / "opencode" / "opencode.db"
            if db.exists():
                con = sqlite3.connect(db)
                oc_entry["partial_import_rows"] = {
                    t: con.execute(f"select count(*) from {t}").fetchone()[0] for t in ("session", "message", "part")
                }
                con.close()
                oc_entry["survival_counts_partial"] = survival(blob_of(db))
            tx["simple_to_opencode"] = oc_entry
            report["runs"]["txcript"] = tx  # type: ignore[index]
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps(report, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
