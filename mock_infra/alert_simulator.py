"""Mock alert simulator — sends test alerts to the local API for POC testing."""
import asyncio
import httpx

BASE_URL = "http://localhost:8000"

MOCK_ALERTS = [
    {
        "source": "pagerduty",
        "service": "payment-service",
        "severity": "critical",
        "message": "OOMKilled: payment-service pod restarted 5 times in 10 minutes. Memory usage at 98%.",
        "metadata": {"namespace": "production", "pod": "payment-service-7d9f8b-xk2p1"},
    },
    {
        "source": "datadog",
        "service": "auth-service",
        "severity": "high",
        "message": "CrashLoopBackOff detected on auth-service. DB connection pool exhausted (500/500 connections).",
        "metadata": {"namespace": "production", "deployment": "auth-service"},
    },
]


async def simulate_incident(alert: dict):
    async with httpx.AsyncClient(timeout=120) as client:
        print(f"\n{'='*60}")
        print(f"[SIMULATOR] Sending alert: {alert['message'][:80]}...")

        # Step 1: Trigger alert
        resp = await client.post(f"{BASE_URL}/api/v1/alert", json=alert)
        resp.raise_for_status()
        data = resp.json()
        thread_id = data["thread_id"]
        incident_id = data["incident_id"]
        print(f"[SIMULATOR] Incident created: {incident_id} | Thread: {thread_id}")
        print(f"[SIMULATOR] Status: {data['status']}")

        # Step 2: Check state
        state_resp = await client.get(f"{BASE_URL}/api/v1/incident/{thread_id}")
        state = state_resp.json()
        print(f"\n[SIMULATOR] Root Cause Preview: {state.get('root_cause', 'N/A')[:200]}")
        print(f"[SIMULATOR] Blast Radius: {state.get('blast_radius', 'N/A')}")
        print(f"[SIMULATOR] Remediation Steps: {len(state.get('remediation_plan', []))}")

        # Step 3: Auto-approve for simulation
        print(f"\n[SIMULATOR] Auto-approving remediation for {incident_id}...")
        approve_resp = await client.post(f"{BASE_URL}/api/v1/approve", json={
            "incident_id": incident_id,
            "thread_id": thread_id,
            "decision": "approved",
            "notes": "Auto-approved by simulator",
        })
        approve_resp.raise_for_status()
        result = approve_resp.json()
        print(f"[SIMULATOR] Execution Status: {result.get('execution_status')}")
        print(f"\n[SIMULATOR] Post-Mortem Preview:\n{result.get('post_mortem_preview', 'N/A')}")


async def main():
    print("AI Incident Commander — Mock Alert Simulator")
    print("Make sure the API server is running: python main.py\n")
    for alert in MOCK_ALERTS[:1]:  # Run first alert by default
        await simulate_incident(alert)


if __name__ == "__main__":
    asyncio.run(main())
