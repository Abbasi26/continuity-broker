"""Single-writer lock with monotonically increasing epochs.

Only one agent may write to a session at a time. A handoff increments the
epoch and issues a new token; any write presenting an older epoch or a
different token is rejected, so a previous agent cannot keep writing after the
session moved on. The lock file is updated atomically under ``fcntl.flock``.
"""

from __future__ import annotations

import fcntl
import json
import os
import secrets
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator


class LockError(RuntimeError):
    pass


class WriterLock:
    def __init__(self, path: Path) -> None:
        self.path = path
        self.path.parent.mkdir(parents=True, exist_ok=True)

    @contextmanager
    def _locked(self) -> Iterator[None]:
        guard = self.path.with_suffix(self.path.suffix + ".guard")
        fd = os.open(guard, os.O_RDWR | os.O_CREAT, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            yield
        finally:
            fcntl.flock(fd, fcntl.LOCK_UN)
            os.close(fd)

    def read(self) -> dict[str, Any] | None:
        if not self.path.exists():
            return None
        return json.loads(self.path.read_text(encoding="utf-8"))

    def _write(self, state: dict[str, Any]) -> None:
        tmp = self.path.with_suffix(self.path.suffix + ".tmp")
        tmp.write_text(json.dumps(state, sort_keys=True, indent=2) + "\n", encoding="utf-8")
        os.replace(tmp, self.path)

    def acquire(self, owner: str) -> dict[str, Any]:
        with self._locked():
            state = self.read()
            if state and state.get("holder") is not None:
                raise LockError(f"session is held by {state['holder']} (epoch {state['epoch']})")
            epoch = (state or {}).get("epoch", 0) + 1
            new = {"holder": owner, "epoch": epoch, "token": secrets.token_hex(16),
                   "history": (state or {}).get("history", []) + [{"epoch": epoch, "holder": owner}]}
            self._write(new)
            return new

    def handoff(self, token: str, epoch: int, new_owner: str) -> dict[str, Any]:
        """Transfer the write lock to *new_owner*; the old token becomes invalid."""
        with self._locked():
            state = self.read()
            if not state or state.get("token") != token or state.get("epoch") != epoch:
                raise LockError("handoff rejected: caller does not hold the current lock")
            new = {"holder": new_owner, "epoch": epoch + 1, "token": secrets.token_hex(16),
                   "history": state.get("history", []) + [{"epoch": epoch + 1, "holder": new_owner}]}
            self._write(new)
            return new

    def check_writer(self, owner: str, token: str, epoch: int) -> None:
        state = self.read()
        if (
            not state
            or state.get("holder") != owner
            or state.get("token") != token
            or state.get("epoch") != epoch
        ):
            raise LockError(f"write rejected: {owner} is not the active writer")
