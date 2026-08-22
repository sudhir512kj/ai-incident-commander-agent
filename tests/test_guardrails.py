"""Unit tests: guardrails/safety.py"""
import pytest
from guardrails.safety import check_input_safety, redact_pii, validate_remediation_plan


class TestCheckInputSafety:
    def test_safe_kubectl_restart(self):
        safe, _ = check_input_safety("kubectl rollout restart deployment/app -n production")
        assert safe is True

    def test_blocks_drop_table(self):
        safe, reason = check_input_safety("DROP TABLE users")
        assert safe is False
        assert "DROP" in reason.upper()

    def test_blocks_rm_rf(self):
        safe, reason = check_input_safety("rm -rf /")
        assert safe is False

    def test_blocks_kubectl_delete_ns(self):
        safe, reason = check_input_safety("kubectl delete ns production")
        assert safe is False

    def test_blocks_drop_database(self):
        safe, _ = check_input_safety("DROP DATABASE mydb")
        assert safe is False

    def test_case_insensitive(self):
        safe, _ = check_input_safety("drop table users")
        assert safe is False

    def test_safe_kubectl_scale(self):
        safe, _ = check_input_safety("kubectl scale deployment/app --replicas=3")
        assert safe is True


class TestRedactPii:
    def test_redacts_email(self):
        result = redact_pii("Contact admin@company.com for help")
        assert "admin@company.com" not in result
        assert "<EMAIL>" in result

    def test_redacts_aws_key(self):
        result = redact_pii("Key: AKIAIOSFODNN7EXAMPLE")
        assert "AKIAIOSFODNN7EXAMPLE" not in result
        assert "<AWS_ACCESS_KEY>" in result

    def test_redacts_password(self):
        result = redact_pii("password=supersecret123")
        assert "supersecret123" not in result

    def test_no_false_positives(self):
        text = "kubectl rollout restart deployment/payment-service"
        assert redact_pii(text) == text


class TestValidateRemediationPlan:
    def test_valid_plan(self):
        plan = [{"step": 1, "command_key": "kubectl_rollout_restart",
                 "description": "restart pod", "command": "kubectl rollout restart"}]
        is_safe, issues = validate_remediation_plan(plan)
        assert is_safe is True
        assert issues == []

    def test_blocks_destructive_description(self):
        plan = [{"step": 1, "command_key": "kubectl_rollout_restart",
                 "description": "DROP TABLE users", "command": ""}]
        is_safe, issues = validate_remediation_plan(plan)
        assert is_safe is False
        assert len(issues) == 1

    def test_empty_plan_is_safe(self):
        is_safe, issues = validate_remediation_plan([])
        assert is_safe is True
