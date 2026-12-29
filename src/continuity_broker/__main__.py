"""Command line entry point: ``python -m continuity_broker spike --out artifacts/spike``."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from .capsule import verify_capsule
from .spike import FIXTURE, run_spike


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="continuity-broker")
    sub = parser.add_subparsers(dest="command", required=True)
    spike = sub.add_parser("spike", help="run the combined end-to-end spike")
    spike.add_argument("--out", default="artifacts/spike")
    spike.add_argument("--fixture", default=str(FIXTURE))
    verify = sub.add_parser("verify", help="verify a capsule directory")
    verify.add_argument("capsule")
    verify.add_argument("--key", required=True)
    args = parser.parse_args(argv)

    if args.command == "spike":
        results = run_spike(Path(args.out), Path(args.fixture))
        for name, ok in results["checks"].items():
            print(f"{'PASS' if ok else 'FAIL'}  {name}")
        print(f"{results['checks_passed']}/{results['checks_total']} checks passed")
        return 0 if results["all_passed"] else 1
    if args.command == "verify":
        key = bytes.fromhex(Path(args.key).read_text(encoding="utf-8").strip())
        result = verify_capsule(Path(args.capsule), key)
        print("valid" if result["valid"] else f"invalid: {result['problems']}")
        return 0 if result["valid"] else 1
    return 2


if __name__ == "__main__":
    sys.exit(main())
