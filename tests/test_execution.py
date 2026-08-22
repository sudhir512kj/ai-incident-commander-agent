"""Unit tests: execution/engine.py"""
import os
import json
import pytest
from tests.conftest import make_approved_state, make_planned_state


class TestExecutionEngine:
    @pytest.mark.asyncio
    async def test_approved_executes_steps(self, tmp_path, monkeypatch):
        monkeypatch.chdir(tmp_path)
        from execution.engine import execution_engine
        result = await execution_engine(make_approved_state())
        assert result["execution_status"] == "completed"
        assert len(result["executed_steps"]) == 1
        assert result["executed_steps"][0]["result"]["status"] == "success"

    @pytest.mark.asyncio
    async def test_rejected_skips_execution(self, tmp_path, monkeypatch):
        monkeypatch.chdir(tmp_path)
        from execution.engine import execution_engine
        state = make_planned_state().model_copy(update={"human_decision": "rejected"})
        result = await execution_engine(state)
        assert result["execution_status"] == "skipped:rejected"
        assert result["executed_steps"] == []

    @pytest.mark.asyncio
    async def test_audit_log_written(self, tmp_path, monkeypatch):
        monkeypatch.chdir(tmp_path)
        from execution.engine import execution_engine
        await execution_engine(make_approved_state())
        audit_file = tmp_path / "audit_log.jsonl"
        assert audit_file.exists()
        entries = [json.loads(l) for l in audit_file.read_text().splitlines()]
        assert any(e["event"] == "step_executed" for e in entries)

    @pytest.mark.asyncio
    async def test_audit_log_redacts_pii(self, tmp_path, monkeypatch):
        monkeypatch.chdir(tmp_path)
        from execution.engine import execution_engine
        state = make_approved_state()
        # Inject a fake email into params
        state.remediation_plan[0]["params"]["note"] = "admin@company.com"
        await execution_engine(state)
        audit_file = (tmp_path / "audit_log.jsonl").read_text()
        assert "admin@company.com" not in audit_file
        assert "<EMAIL>" in audit_file

    @pytest.mark.asyncio
    async def test_blocked_command_stops_execution(self, tmp_path, monkeypatch):
        monkeypatch.chdir(tmp_path)
        from execution.engine import execution_engine
        state = make_approved_state()
        state.remediation_plan[0]["command_key"] = "rm_rf_everything"
        result = await execution_engine(state)
        assert result["execution_status"] == "partial_failure"
