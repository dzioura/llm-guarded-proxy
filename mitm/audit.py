import hashlib
import json
import logging
import os
from datetime import UTC, datetime

from guard import Verdict

log = logging.getLogger("guard.audit")


class AuditLog:
    def __init__(self, path: str | None, include_content: bool, mode: str):
        self.include_content = include_content
        self.mode = mode
        self._file = None
        if path:
            try:
                os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
                self._file = open(path, "a", encoding="utf-8")
            except OSError as exc:
                # Losing the file copy must not take the proxy down; stdout still has every line.
                log.warning(f"audit file {path} unavailable, logging to stdout only: {exc}")

    def record(self, *, flow_id: str, direction: str, text: str, verdict: Verdict, latency_ms: float) -> dict:
        entry = {
            "ts": datetime.now(UTC).isoformat(timespec="milliseconds"),
            "flow_id": flow_id,
            "direction": direction,
            "sha256": hashlib.sha256(text.encode()).hexdigest(),
            "chars": len(text),
            "verdict": "block" if verdict.blocked else "allow",
            "score": None if verdict.score is None else round(verdict.score, 4),
            "reason": verdict.reason.name.lower() if verdict.reason else None,
            "detail": verdict.detail,
            "latency_ms": round(latency_ms, 1),
            "guardian_mode": self.mode,
        }
        if self.include_content:
            entry["text"] = text
        line = json.dumps(entry, ensure_ascii=False)
        log.info(line)
        if self._file:
            try:
                self._file.write(line + "\n")
                self._file.flush()
            except OSError as exc:
                # Raising here would escape the addon's error handling; stdout already has the line.
                log.warning(f"audit file write failed: {exc}")
        return entry
