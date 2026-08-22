"""
CLI Demo Runner — runs all 4 incident scenarios with colored terminal output.
Usage: python demo/demo_runner.py
"""
import asyncio
import httpx
import json
import sys
import time

BASE_URL = "http://localhost:8000"

# ANSI colors
R = "\033[91m"; G = "\033[92m"; Y = "\033[93m"; B = "\033[94m"; M = "\033[95m"; C = "\033[96m"; W = "\033[0m"; BOLD = "\033[1m"

SCENARIOS = [
    {
        "name": "OOM Kill — Payment Service",
        "alert": {
            "source": "pagerduty",
            "service": "payment-service",
            "severity": "critical",
            "message": "OOMKilled: payment-service pod restarted 5 times in 10 minutes. Memory usage at 98%.",
            "metadata": {"namespace": "production", "pod": "payment-service-7d9f8b-xk2p1"},
        },
        "decision": "approved",
        "notes": "Confirmed OOM — safe to restart with rolling update",
    },
    {
        "name": "CrashLoopBackOff — Auth Service",
        "alert": {
            "source": "datadog",
            "service": "auth-service",
            "severity": "critical",
            "message": "CrashLoopBackOff detected on auth-service. DB connection pool exhausted (500/500 connections).",
            "metadata": {"namespace": "production", "deployment": "auth-service"},
        },
        "decision": "approved",
        "notes": "DB pool exhausted — approved scale + rollback",
    },
    {
        "name": "High Latency — API Gateway",
        "alert": {
            "source": "cloudwatch",
            "service": "api-gateway",
            "severity": "high",
            "message": "P99 latency spiked to 8500ms (threshold: 2000ms). Error rate 12%. Possible downstream dependency failure.",
            "metadata": {"namespace": "production", "region": "us-east-1"},
        },
        "decision": "approved",
        "notes": "Latency spike — approved remediation",
    },
    {
        "name": "Disk Pressure — Order Service (REJECTED)",
        "alert": {
            "source": "pagerduty",
            "service": "order-service",
            "severity": "high",
            "message": "Node disk pressure detected. order-service pods pending. PVC usage at 95%.",
            "metadata": {"namespace": "production", "node": "worker-node-3"},
        },
        "decision": "rejected",
        "notes": "Disk cleanup requires manual verification first — rejecting auto-remediation",
    },
]


def banner(text: str, color: str = B):
    width = 64
    print(f"\n{color}{BOLD}{'═' * width}{W}")
    print(f"{color}{BOLD}  {text}{W}")
    print(f"{color}{BOLD}{'═' * width}{W}")


def section(label: str, value: str, color: str = W):
    print(f"  {BOLD}{label:<20}{W}{color}{value}{W}")


async def check_server(client: httpx.AsyncClient) -> bool:
    try:
        r = await client.get(f"{BASE_URL}/health", timeout=3)
        return r.status_code == 200
    except Exception:
        return False


async def run_scenario(client: httpx.AsyncClient, scenario: dict, index: int):
    banner(f"Scenario {index}: {scenario['name']}", B if scenario['decision'] == 'approved' else Y)

    # Step 1: Trigger alert
    print(f"\n{C}[1/4] Triggering alert...{W}")
    t0 = time.time()
    resp = await client.post(f"{BASE_URL}/api/v1/alert", json=scenario["alert"], timeout=120)
    elapsed = time.time() - t0

    if resp.status_code != 202:
        print(f"{R}  ✗ Alert failed: {resp.status_code} — {resp.text[:200]}{W}")
        return

    data = resp.json()
    thread_id = data["thread_id"]
    incident_id = data["incident_id"]

    print(f"  {G}✓ Incident created in {elapsed:.1f}s{W}")
    section("Incident ID:", incident_id, G)
    section("Severity:", data.get("severity", "?"), R if "P1" in str(data.get("severity")) else Y)
    section("Services:", ", ".join(data.get("affected_services", [])), M)
    section("Status:", data.get("status", ""), Y)

    # Step 2: Fetch full state
    print(f"\n{C}[2/4] Fetching incident state...{W}")
    state_resp = await client.get(f"{BASE_URL}/api/v1/incident/{thread_id}", timeout=10)
    if state_resp.status_code == 200:
        state = state_resp.json()
        summary = state.get("triage_summary", "")
        root_cause = state.get("root_cause", "")[:300]
        blast = state.get("blast_radius", "")
        plan = state.get("remediation_plan", [])

        print(f"  {BOLD}Triage Summary:{W} {summary[:200]}")
        print(f"  {BOLD}Root Cause:{W} {root_cause}")
        print(f"  {BOLD}Blast Radius:{W} {blast}")
        print(f"  {BOLD}Remediation Steps:{W} {len(plan)}")
        for step in plan:
            risk_color = R if step.get("risk_level") == "high" else Y if step.get("risk_level") == "medium" else G
            print(f"    {step['step']}. {BOLD}{step['command_key']}{W} — {step['description']} {risk_color}[{step.get('risk_level','?')}]{W}")

    # Step 3: Submit decision
    decision_color = G if scenario["decision"] == "approved" else R
    decision_icon = "✅" if scenario["decision"] == "approved" else "❌"
    print(f"\n{C}[3/4] Submitting decision: {decision_color}{BOLD}{decision_icon} {scenario['decision'].upper()}{W}")
    print(f"  Notes: {scenario['notes']}")

    t1 = time.time()
    approve_resp = await client.post(f"{BASE_URL}/api/v1/approve", json={
        "incident_id": incident_id,
        "thread_id": thread_id,
        "decision": scenario["decision"],
        "notes": scenario["notes"],
    }, timeout=120)
    elapsed2 = time.time() - t1

    if approve_resp.status_code != 200:
        print(f"{R}  ✗ Approval failed: {approve_resp.status_code} — {approve_resp.text[:200]}{W}")
        return

    result = approve_resp.json()
    exec_status = result.get("execution_status", "")
    exec_steps = result.get("executed_steps", 0)

    print(f"  {G}✓ Workflow completed in {elapsed2:.1f}s{W}")
    section("Execution Status:", exec_status, G if exec_status == "completed" else Y)
    section("Steps Executed:", str(exec_steps))

    # Step 4: Post-mortem preview
    print(f"\n{C}[4/4] Post-Mortem Preview:{W}")
    pm = result.get("post_mortem_preview", "")
    if pm:
        for line in pm.split("\n")[:12]:
            print(f"  {line}")
    else:
        print(f"  {Y}(post-mortem not available in preview){W}")

    print(f"\n  {G}✓ Scenario complete — Incident {incident_id}{W}")


async def main():
    banner("AI Incident Commander — Live Demo", M)
    print(f"\n  {BOLD}4 scenarios · Full workflow · Human-in-the-Loop gates{W}")
    print(f"  API: {BASE_URL}\n")

    async with httpx.AsyncClient() as client:
        # Health check
        if not await check_server(client):
            print(f"{R}{BOLD}✗ Server not reachable at {BASE_URL}{W}")
            print(f"  Start the server first: {BOLD}python main.py{W}")
            sys.exit(1)

        print(f"{G}✓ Server is healthy{W}")

        # Run metrics before
        metrics = (await client.get(f"{BASE_URL}/metrics")).json()
        print(f"  Incidents before demo: {metrics.get('total_incidents', 0)}")

        for i, scenario in enumerate(SCENARIOS, 1):
            await run_scenario(client, scenario, i)
            if i < len(SCENARIOS):
                print(f"\n  {Y}Waiting 2s before next scenario...{W}")
                await asyncio.sleep(2)

        # Final metrics
        print()
        banner("Demo Complete — Summary", G)
        metrics = (await client.get(f"{BASE_URL}/metrics")).json()
        audit = (await client.get(f"{BASE_URL}/api/v1/audit?limit=100")).json()
        incidents = (await client.get(f"{BASE_URL}/api/v1/incidents")).json()

        section("Total Incidents:", str(metrics.get("total_incidents", 0)), G)
        section("Audit Log Entries:", str(metrics.get("total_audit_entries", 0)), G)
        section("Scenarios Run:", str(len(SCENARIOS)), G)

        print(f"\n  {BOLD}Incident Registry:{W}")
        for inc in incidents.get("incidents", []):
            print(f"    • {inc['incident_id']} → thread {inc['thread_id'][:8]}...")

        print(f"\n  {C}View full audit log: curl {BASE_URL}/api/v1/audit{W}")
        print(f"  {C}Interactive docs:    {BASE_URL}/docs{W}")
        print(f"  {C}Demo UI:             http://localhost:8080{W}\n")


if __name__ == "__main__":
    asyncio.run(main())
