"""Tests for aios.logging.audit."""

from pathlib import Path

from aios.logging.audit import AuditLogger, read_audit_log


class TestAuditLogger:
    def test_log_writes_to_file(self, tmp_path):
        logger = AuditLogger("test_domain", run_date="2026-06-09", base_path=tmp_path)
        logger.log("job_start", {"input_hash": "abc123"})
        entries = read_audit_log(logger.get_log_path())
        assert len(entries) == 1
        assert entries[0]["event"] == "job_start"
        assert entries[0]["domain"] == "test_domain"

    def test_multiple_entries_append_only(self, tmp_path):
        logger = AuditLogger("test_domain", run_date="2026-06-09", base_path=tmp_path)
        logger.log("step_a")
        logger.log("step_b")
        logger.log("step_c")
        entries = read_audit_log(logger.get_log_path())
        assert [e["event"] for e in entries] == ["step_a", "step_b", "step_c"]

    def test_sensitive_keys_redacted(self, tmp_path):
        logger = AuditLogger("test_domain", run_date="2026-06-09", base_path=tmp_path)
        entry = logger.log("auth", {"api_key": "super_secret", "user": "alice"})
        assert entry["data"]["api_key"] == "[REDACTED]"
        assert entry["data"]["user"] == "alice"

    def test_save_input_creates_file(self, tmp_path):
        logger = AuditLogger("test_domain", run_date="2026-06-09", base_path=tmp_path)
        path = logger.save_input({"symbol": "TSLA"}, "deadbeef1234")
        assert path.exists()

    def test_read_empty_log(self, tmp_path):
        assert read_audit_log(tmp_path / "nonexistent.jsonl") == []
