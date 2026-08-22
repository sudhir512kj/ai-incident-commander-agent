"""
Real-World Demo — injects actual faults into running services, then lets the
AI Incident Commander agent diagnose and remediate them.

Flow per scenario:
  1. Inject fault into service (real process, real metrics change)
  2. Send alert to the agent API
  3. Agent runs: Triage → Diagnostics (reads real metrics/logs) → Planner
  4. Show what the agent found (real data, not mocked)
  5. Prompt for approval (or auto-approve)
  6. Agent executes → calls /recover on service → metrics return to healthy
  7. Show post-mortem

Usage:
  python realworld/demo.py                    # interactive, all scenarios
  python realworld/demo.py --scenario 1       # single scenario
  python realworld/demo.py --auto-approve     # no prompts
"""
import asyncio
import argparse
import httpx
import json
import sys
import time
import os

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

API = "http://localhost:8000"
CLUSTER_BASE = "http://localhost"

SERVICE_PORTS = {
    "payment-service":   9101,
    "auth-service":      9102,
    "api-gateway":       9103,
    "order-service":     9104,
    "inventory-service": 9105,
}

# ANSI
R="\033[91m"; G="\033[92m"; Y="\033[93m"; B="\033[94m"; M="\033[95m"; C="\033[96m"; W="\033[0m"; BOLD="\033[1m"; DIM="\033[2m"

SCENARIOS = [
    {
        "name": "OOM Kill — Payment Service",
        "service": "payment-service",
        "fault": "oom",
        "alert": {
            "source": "pagerduty",
            "service": "payment-service",
            "severity": "critical",
            "message": "OOMKilled: payment-service pod restarted 5 times in 10 minutes. Memory usage at 98%. Container exceeded 512Mi limit.",
            "metadata": {"namespace": "production", "pod": "payment-service-7d9f8b-xk2p1"},
        },
        "auto_decision": "approved",
        "description": "Memory exhaustion causes pod restarts. Agent should diagnose OOM from real logs and restart the deployment.",
    },
    {
        "name": "CrashLoopBackOff — Auth Service",
        "service": "auth-service",
        "fault": "crash_loop",
        "alert": {
            "source": "datadog",
            "service": "auth-service",
            "severity": "critical",
            "message": "CrashLoopBackOff: auth-service restarting every 30s. DB connection pool exhausted (500/500). Login failures spiking.",
            "metadata": {"namespace": "production", "deployment": "auth-service"},
        },
        "auto_decision": "approved",
        "description": "DB connection exhaustion causes crash loop. Agent reads real error logs and plans rollback or scale.",
    },
    {
        "name": "High Latency — API Gateway",
        "service": "api-gateway",
        "fault": "high_latency",
        "alert": {
            "source": "cloudwatch",
            "service": "api-gateway",
            "severity": "high",
            "message": "P99 latency spiked to 8500ms (SLO: 500ms). Error rate 35%. CPU spike detected. Downstream timeout cascade.",
            "metadata": {"namespace": "production", "region": "us-east-1"},
        },
        "auto_decision": "approved",
        "description": "CPU spike causes latency cascade. Agent reads real CPU metrics and plans remediation.",
    },
    {
        "name": "Disk Pressure — Order Service (REJECTED)",
        "service": "order-service",
        "fault": "disk_pressure",
        "alert": {
            "source": "pagerduty",
            "service": "order-service",
            "severity": "high",
            "message": "Node disk pressure: /var/lib/kubelet at 95%. order-service pods pending. Eviction threshold reached.",
            "metadata": {"namespace": "production", "node": "worker-node-3"},
        },
        "auto_decision": "rejected",
        "description": "Disk pressure requires manual cleanup. Agent plans remediation but operator rejects — post-mortem only.",
    },
    {
        "name": "DB Replica Lag — Inventory Service",
        "service": "inventory-service",
        "fault": "db_lag",
        "alert": {
            "source": "datadog",
            "service": "inventory-service",
            "severity": "medium",
            "message": "PostgreSQL replica lag: 45s (threshold: 30s). Read queries degraded. Replica behind primary by 128MB WAL.",
            "metadata": {"namespace": "production", "db": "inventory-postgres"},
        },
        "auto_decision": "approved",
        "description": "Replica lag degrades read performance. Agent diagnoses from real metrics and plans scale.",
    },
]


def div(char="─", width=68, color=DIM):
    print(f"{color}{char * width}{W}")


def header(text: str, color=B):
    print(f"\n{color}{BOLD}{'═' * 68}{W}")
    print(f"{color}{BOLD}  {text}{W}")
    print(f"{color}{BOLD}{'═' * 68}{W}\n")


def step(n: int, total: int, text: str):
    print(f"\n  {DIM}[{n}/{total}]{W} {BOLD}{text}{W}")


def kv(key: str, val: str, vcolor=W):
    print(f"    {DIM}{key:<22}{W}{vcolor}{val}{W}")


async def check_api(client: httpx.AsyncClient) -> bool:
    try:
        r = await client.get(f"{API}/health", timeout=3)
        return r.status_code == 200
    except Exception:
        return False


async def check_cluster(client: httpx.AsyncClient) -> dict:
    results = {}
    for name, port in SERVICE_PORTS.items():
        try:
            r = await client.get(f"{CLUSTER_BASE}:{port}/metrics", timeout=2)
            results[name] = r.json().get("status", "unknown")
        except Exception:
            results[name] = "offline"
    return results


async def inject_fault(client: httpx.AsyncClient, service: str, fault_type: str):
    port = SERVICE_PORTS.get(service)
    if not port:
        return False
    try:
        r = await client.post(f"{CLUSTER_BASE}:{port}/fault", json={"type": fault_type}, timeout=3)
        return r.status_code == 200
    except Exception:
        return False


async def get_service_metrics(client: httpx.AsyncClient, service: str) -> dict:
    port = SERVICE_PORTS.get(service)
    if not port:
        return {}
    try:
        r = await client.get(f"{CLUSTER_BASE}:{port}/metrics", timeout=2)
        return r.json()
    except Exception:
        return {}


async def run_scenario(client: httpx.AsyncClient, scenario: dict, index: int, auto_approve: bool):
    svc = scenario["service"]
    fault = scenario["fault"]
    decision = scenario["auto_decision"]
    is_rejection = decision == "rejected"

    header(f"Scenario {index}: {scenario['name']}", Y if is_rejection else B)
    print(f"  {DIM}{scenario['description']}{W}\n")

    # ── Step 1: Show pre-fault metrics ───────────────────────────────────────
    step(1, 6, "Pre-fault service health")
    pre = await get_service_metrics(client, svc)
    if pre:
        kv("Status:", pre.get("status", "?"), G)
        kv("CPU%:", f"{pre.get('cpu_percent', 0):.1f}%")
        kv("Memory RSS:", f"{pre.get('memory_rss_mb', 0):.1f} MB")
        kv("Error rate:", f"{pre.get('error_rate_percent', 0):.1f}%")
        kv("P99 latency:", f"{pre.get('p99_latency_ms', 0)} ms")
    else:
        print(f"    {Y}Service offline — cluster may not be running{W}")
        print(f"    {DIM}Tip: python realworld/cluster.py start{W}")

    # ── Step 2: Inject fault ─────────────────────────────────────────────────
    step(2, 6, f"Injecting fault: {R}{BOLD}{fault}{W}")
    ok = await inject_fault(client, svc, fault)
    if ok:
        print(f"    {G}✓ Fault injected into {svc}{W}")
        await asyncio.sleep(0.5)
        post = await get_service_metrics(client, svc)
        if post:
            fault_color = R if post.get("status") == "degraded" else Y
            kv("Status:", post.get("status", "?"), fault_color)
            kv("Error rate:", f"{post.get('error_rate_percent', 0):.1f}%", R)
            kv("P99 latency:", f"{post.get('p99_latency_ms', 0)} ms", R if post.get('p99_latency_ms', 0) > 500 else W)
            kv("Fault active:", post.get("fault", {}).get("type", "none"), R)
    else:
        print(f"    {Y}⚠ Could not inject fault (cluster offline) — using alert message only{W}")

    # ── Step 3: Send alert to agent ──────────────────────────────────────────
    step(3, 6, "Sending alert to AI Incident Commander...")
    t0 = time.time()
    try:
        resp = await client.post(f"{API}/api/v1/alert", json=scenario["alert"], timeout=180)
        resp.raise_for_status()
    except Exception as e:
        print(f"    {R}✗ Alert failed: {e}{W}")
        print(f"    {DIM}Make sure the API server is running: python main.py{W}")
        return

    elapsed = time.time() - t0
    data = resp.json()
    thread_id = data["thread_id"]
    incident_id = data["incident_id"]

    print(f"    {G}✓ Workflow completed in {elapsed:.1f}s{W}")
    kv("Incident ID:", incident_id, G)
    kv("Severity:", data.get("severity", "?"), R if "P1" in str(data.get("severity","")) else Y)
    kv("Services:", ", ".join(data.get("affected_services", [])), M)

    # ── Step 4: Show what the agent found ────────────────────────────────────
    step(4, 6, "Agent findings (from real metrics + logs)")
    state_resp = await client.get(f"{API}/api/v1/incident/{thread_id}", timeout=10)
    state = state_resp.json() if state_resp.status_code == 200 else {}

    root_cause = state.get("root_cause", "")
    blast = state.get("blast_radius", "")
    plan = state.get("remediation_plan", [])
    runbooks = state.get("relevant_runbooks", [])

    print(f"\n    {BOLD}Root Cause:{W}")
    for line in root_cause[:600].split("\n"):
        if line.strip():
            print(f"      {line}")

    if runbooks:
        print(f"\n    {BOLD}Runbooks matched:{W}")
        for rb in runbooks:
            print(f"      • {rb}")

    print(f"\n    {BOLD}Remediation Plan ({len(plan)} steps):{W}")
    for s in plan:
        risk_color = R if s.get("risk_level") == "high" else Y if s.get("risk_level") == "medium" else G
        print(f"      {s['step']}. {BOLD}{s['command_key']}{W}  {risk_color}[{s.get('risk_level','?')}]{W}")
        print(f"         {DIM}{s['description']}{W}")
        print(f"         params: {json.dumps(s.get('params', {}))}")

    print(f"\n    {BOLD}Blast Radius:{W} {blast}")

    # ── Step 5: Human decision ───────────────────────────────────────────────
    step(5, 6, "Human-in-the-Loop gate")
    if is_rejection:
        print(f"    {Y}⚠ This scenario demonstrates REJECTION{W}")
        print(f"    {DIM}Reason: Disk cleanup requires manual verification{W}")

    if auto_approve:
        final_decision = decision
        notes = "Auto-approved by real-world demo" if decision == "approved" else "Rejected — requires manual disk cleanup"
        print(f"    {DIM}Auto-{'approving' if decision == 'approved' else 'rejecting'}...{W}")
    else:
        print(f"\n    {BOLD}Remediation plan ready. Your decision:{W}")
        print(f"    Type {G}approved{W} or {R}rejected{W} (or press Enter for '{decision}'): ", end="")
        try:
            user_input = input().strip().lower()
            final_decision = user_input if user_input in ("approved", "rejected") else decision
        except (EOFError, KeyboardInterrupt):
            final_decision = decision
        notes = input("    Notes (optional, press Enter to skip): ").strip() if not auto_approve else ""

    decision_color = G if final_decision == "approved" else R
    decision_icon = "✅" if final_decision == "approved" else "❌"
    print(f"    {decision_color}{BOLD}{decision_icon} Decision: {final_decision.upper()}{W}")

    # ── Step 6: Execute + post-mortem ────────────────────────────────────────
    step(6, 6, "Executing workflow...")
    t1 = time.time()
    approve_resp = await client.post(f"{API}/api/v1/approve", json={
        "incident_id": incident_id,
        "thread_id": thread_id,
        "decision": final_decision,
        "notes": notes or "",
    }, timeout=180)

    if approve_resp.status_code != 200:
        print(f"    {R}✗ Approval failed: {approve_resp.text[:200]}{W}")
        return

    elapsed2 = time.time() - t1
    result = approve_resp.json()
    exec_status = result.get("execution_status", "")
    exec_steps = result.get("executed_steps", 0)

    print(f"    {G}✓ Completed in {elapsed2:.1f}s{W}")
    kv("Execution status:", exec_status, G if exec_status == "completed" else Y)
    kv("Steps executed:", str(exec_steps))

    # Show post-fault metrics if execution happened
    if final_decision == "approved" and ok:
        await asyncio.sleep(1)
        recovered = await get_service_metrics(client, svc)
        if recovered:
            status_after = recovered.get("status", "?")
            fault_after = recovered.get("fault", {}).get("type")
            color = G if status_after == "healthy" else Y
            print(f"\n    {BOLD}Post-execution service health:{W}")
            kv("Status:", status_after, color)
            kv("Fault active:", fault_after or "none", G if not fault_after else R)
            kv("Error rate:", f"{recovered.get('error_rate_percent', 0):.1f}%", G)

    # Post-mortem preview
    pm = result.get("post_mortem_preview", "")
    if pm:
        print(f"\n    {BOLD}Post-Mortem (preview):{W}")
        div()
        for line in pm.split("\n")[:15]:
            print(f"    {line}")
        div()

    print(f"\n  {G}✓ Scenario {index} complete — {incident_id}{W}")


async def main():
    parser = argparse.ArgumentParser(description="Real-world AI Incident Commander demo")
    parser.add_argument("--scenario", type=int, help="Run single scenario (1-5)")
    parser.add_argument("--auto-approve", action="store_true", help="Skip approval prompts")
    args = parser.parse_args()

    header("AI Incident Commander — Real-World Demo", M)
    print(f"  {BOLD}Real faults · Real metrics · Real logs · LLM diagnosis{W}")
    print(f"  API: {API}  |  Cluster: localhost:9101-9105\n")

    async with httpx.AsyncClient() as client:
        # Pre-flight checks
        print(f"{BOLD}Pre-flight checks:{W}")

        api_ok = await check_api(client)
        api_icon = f"{G}✓{W}" if api_ok else f"{R}✗{W}"
        print(f"  {api_icon} API server ({API}/health)")
        if not api_ok:
            print(f"  {R}  → Start with: python main.py{W}")
            sys.exit(1)

        cluster = await check_cluster(client)
        online = sum(1 for v in cluster.values() if v != "offline")
        cluster_icon = f"{G}✓{W}" if online > 0 else f"{Y}⚠{W}"
        print(f"  {cluster_icon} Service cluster: {online}/5 services online")
        for name, status in cluster.items():
            color = G if status != "offline" else Y
            print(f"      {color}{'●' if status != 'offline' else '○'}{W} {name}: {status}")

        if online == 0:
            print(f"\n  {Y}⚠ No services running. Starting cluster...{W}")
            import subprocess
            subprocess.Popen(
                ["python", "realworld/cluster.py", "start"],
                cwd=os.path.join(os.path.dirname(__file__), ".."),
            )
            await asyncio.sleep(3)

        # Metrics snapshot
        metrics_resp = await client.get(f"{API}/metrics")
        m = metrics_resp.json()
        print(f"\n  Incidents processed so far: {m.get('total_incidents', 0)}")
        print(f"  Audit log entries: {m.get('total_audit_entries', 0)}")

        # Run scenarios
        scenarios_to_run = [SCENARIOS[args.scenario - 1]] if args.scenario else SCENARIOS
        indices = [args.scenario] if args.scenario else list(range(1, len(SCENARIOS) + 1))

        for i, scenario in zip(indices, scenarios_to_run):
            await run_scenario(client, scenario, i, args.auto_approve)
            if i < indices[-1]:
                print(f"\n  {DIM}Next scenario in 3s... (Ctrl+C to stop){W}")
                await asyncio.sleep(3)

        # Final summary
        header("Demo Complete", G)
        metrics_resp = await client.get(f"{API}/metrics")
        m = metrics_resp.json()
        incidents_resp = await client.get(f"{API}/api/v1/incidents")
        incidents = incidents_resp.json()

        kv("Scenarios run:", str(len(scenarios_to_run)), G)
        kv("Total incidents:", str(m.get("total_incidents", 0)), G)
        kv("Audit log entries:", str(m.get("total_audit_entries", 0)), G)

        print(f"\n  {BOLD}Incident registry:{W}")
        for inc in incidents.get("incidents", []):
            print(f"    • {inc['incident_id']} → {inc['thread_id'][:12]}...")

        print(f"\n  {C}Audit log:    curl {API}/api/v1/audit{W}")
        print(f"  {C}Swagger UI:   {API}/docs{W}")
        print(f"  {C}Browser UI:   http://localhost:8080{W}")
        print(f"  {C}Cluster:      python realworld/cluster.py status{W}\n")


if __name__ == "__main__":
    asyncio.run(main())
