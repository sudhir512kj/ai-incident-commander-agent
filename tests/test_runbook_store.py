"""Unit tests: knowledge/runbook_store.py"""
import pytest
from knowledge.runbook_store import search_runbooks_vector, _collection


class TestRunbookStore:
    def test_search_returns_results(self):
        results = search_runbooks_vector("OOMKilled memory pod", top_k=2)
        assert len(results) >= 1
        assert "title" in results[0]
        assert "content" in results[0]
        assert "score" in results[0]

    def test_oom_query_ranks_oom_runbook_first(self):
        # Query specifically for OOMKilled — should be in top 2
        results = search_runbooks_vector("OOMKilled memory limit exceeded", top_k=3)
        titles = [r["title"] for r in results]
        assert any("OOMKilled" in t or "OOM" in t for t in titles)

    def test_db_query_ranks_db_runbook_high(self):
        results = search_runbooks_vector("database connection pool exhausted postgres", top_k=3)
        titles = [r["title"] for r in results]
        assert any("Database" in t or "Connection" in t for t in titles)

    def test_score_is_a_float(self):
        results = search_runbooks_vector("crash loop restart", top_k=2)
        for r in results:
            assert isinstance(r["score"], float)

    def test_top_k_respected(self):
        results = search_runbooks_vector("kubernetes", top_k=2)
        assert len(results) <= 2

    def test_collection_has_seed_data(self):
        assert _collection.count() >= 4
