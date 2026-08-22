"""ChromaDB-backed runbook and post-mortem knowledge store."""
import chromadb
from chromadb.utils.embedding_functions import DefaultEmbeddingFunction

_client = chromadb.Client()
_collection = _client.get_or_create_collection(
    name="runbooks",
    embedding_function=DefaultEmbeddingFunction(),
)

SEED_RUNBOOKS = [
    {
        "id": "rb-001",
        "title": "OOMKilled Pod Recovery",
        "content": (
            "When a pod is OOMKilled: 1) Check memory requests/limits with kubectl describe pod. "
            "2) Review recent memory usage trends in Grafana. "
            "3) If spike is transient, restart pod: kubectl rollout restart deployment/<name>. "
            "4) If persistent, increase memory limit in deployment spec and redeploy."
        ),
        "tags": "OOMKilled,memory,kubernetes",
    },
    {
        "id": "rb-002",
        "title": "Database Connection Pool Exhaustion",
        "content": (
            "When DB connections are exhausted: 1) Check active connections: SELECT count(*) FROM pg_stat_activity. "
            "2) Kill idle connections older than 10 minutes. "
            "3) Scale connection pooler (PgBouncer) replicas. "
            "4) Review application connection pool settings (max_pool_size)."
        ),
        "tags": "database,postgres,connections",
    },
    {
        "id": "rb-003",
        "title": "CrashLoopBackOff Diagnosis",
        "content": (
            "For CrashLoopBackOff: 1) kubectl logs <pod> --previous to see last crash logs. "
            "2) Check liveness probe configuration. "
            "3) Verify environment variables and secrets are mounted correctly. "
            "4) If config issue, rollback: argocd app rollback <app>."
        ),
        "tags": "CrashLoopBackOff,kubernetes,crash",
    },
    {
        "id": "pm-001",
        "title": "Post-Mortem: Payment Service Outage 2024-03",
        "content": (
            "Root cause: DB connection pool exhausted due to slow query spike after deploy. "
            "Resolution: Rolled back deployment, increased PgBouncer pool size. "
            "Prevention: Added slow query alerting, connection pool monitoring dashboard."
        ),
        "tags": "post-mortem,database,payment",
    },
]


def _seed_if_empty():
    if _collection.count() == 0:
        _collection.add(
            ids=[r["id"] for r in SEED_RUNBOOKS],
            documents=[r["content"] for r in SEED_RUNBOOKS],
            metadatas=[{"title": r["title"], "tags": r["tags"]} for r in SEED_RUNBOOKS],
        )


_seed_if_empty()


def search_runbooks_vector(query: str, top_k: int = 3) -> list[dict]:
    results = _collection.query(query_texts=[query], n_results=min(top_k, _collection.count()))
    output = []
    for i, doc in enumerate(results["documents"][0]):
        output.append({
            "id": results["ids"][0][i],
            "title": results["metadatas"][0][i]["title"],
            "content": doc,
            "score": round(1 - results["distances"][0][i], 3),
        })
    return output
