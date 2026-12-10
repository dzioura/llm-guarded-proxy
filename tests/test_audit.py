import hashlib
import json

from audit import AuditLog
from categories import Reason
from guard import Verdict


def test_record_hashes_text_and_omits_content_by_default(tmp_path):
    path = tmp_path / "audit.jsonl"
    audit = AuditLog(str(path), include_content=False, mode="mock")
    audit.record(flow_id="f1", direction="prompt", text="secret prompt",
                 verdict=Verdict(blocked=True, score=0.99, reason=Reason.VIOLENCE), latency_ms=1.23)

    entry = json.loads(path.read_text().strip())
    assert entry["sha256"] == hashlib.sha256(b"secret prompt").hexdigest()
    assert entry["verdict"] == "block"
    assert entry["reason"] == "violence"
    assert entry["guardian_mode"] == "mock"
    assert "text" not in entry
    assert "secret prompt" not in path.read_text()


def test_record_includes_content_when_enabled(tmp_path):
    path = tmp_path / "audit.jsonl"
    AuditLog(str(path), include_content=True, mode="mock").record(
        flow_id="f1", direction="response", text="hello", verdict=Verdict(blocked=False, score=0.01), latency_ms=0)
    assert json.loads(path.read_text())["text"] == "hello"


def test_unwritable_path_falls_back_to_stdout_only():
    audit = AuditLog("/proc/nope/audit.jsonl", include_content=False, mode="mock")
    entry = audit.record(flow_id="f1", direction="prompt", text="x", verdict=Verdict(blocked=False), latency_ms=0)
    assert entry["verdict"] == "allow"


def test_policy_block_is_recorded_without_score(tmp_path):
    path = tmp_path / "audit.jsonl"
    AuditLog(str(path), include_content=False, mode="mock").record(
        flow_id="f1", direction="prompt", text="{}",
        verdict=Verdict(blocked=True, reason=Reason.UNSUPPORTED, detail="tool definitions in request"), latency_ms=0)
    entry = json.loads(path.read_text())
    assert (entry["verdict"], entry["score"], entry["reason"]) == ("block", None, "unsupported")
    assert entry["detail"] == "tool definitions in request"


class FullDisk:
    def write(self, _):
        raise OSError(28, "No space left on device")

    def flush(self):
        pass


def test_failed_file_write_does_not_raise():
    # A raise here would escape the addon's fail-closed handling.
    audit = AuditLog(None, include_content=False, mode="mock")
    audit._file = FullDisk()
    entry = audit.record(flow_id="f1", direction="prompt", text="x", verdict=Verdict(blocked=False), latency_ms=0)
    assert entry["verdict"] == "allow"
