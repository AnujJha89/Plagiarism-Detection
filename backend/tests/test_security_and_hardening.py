import io
import sqlite3
from unittest.mock import AsyncMock, patch
import pytest
from fastapi.testclient import TestClient

from app.config import settings
from app.main import app
from app.services.database import DatabaseService
from app.services.security import rate_limiter, sanitize_filename, sanitize_plain_text


def test_security_headers_present(client: TestClient):
    res = client.get("/health")
    assert res.status_code == 200
    assert res.headers.get("x-content-type-options") == "nosniff"
    assert res.headers.get("x-frame-options") == "DENY"
    assert res.headers.get("referrer-policy") == "strict-origin-when-cross-origin"
    assert "content-security-policy" in res.headers
    assert "script-src 'self'" in res.headers["content-security-policy"]


def test_unauthenticated_blocked_on_protected_and_admin_routes(client: TestClient):
    assert client.post("/api/v1/detect_ai", json={"text": "hello"}).status_code == 401
    assert client.post("/api/v1/rewrite", json={"text": "hello"}).status_code == 401
    assert client.get("/api/v1/reports").status_code == 401
    assert client.get("/api/v1/admin/stats").status_code == 401
    assert client.get("/api/v1/admin/prod-check").status_code == 401


def test_rbac_blocks_non_admin_and_allows_admin(client: TestClient, auth_headers, admin_headers):
    res_user = client.get("/api/v1/admin/stats", headers=auth_headers)
    assert res_user.status_code == 403

    res_admin = client.get("/api/v1/admin/stats", headers=admin_headers)
    assert res_admin.status_code == 200
    data = res_admin.json()
    assert "database" in data
    assert data["database"]["foreign_keys_enabled"] is True
    assert "idx_jobs_user_cursor" in data["database"]["indexes"]
    assert "idx_sentences_doc_idx" in data["database"]["indexes"]

    # Ensure API keys are masked / never leaked in plain text
    cfg = data["config_summary"]
    assert cfg["gemini_api_key"] in ("unset", "***") or "***" in cfg["gemini_api_key"]
    assert cfg["semantic_scholar_api_key"] in ("unset", "***") or "***" in cfg["semantic_scholar_api_key"]


def test_resource_ownership_prevents_idor(client: TestClient, auth_headers, other_user_headers):
    files = {"file": ("owned.txt", io.BytesIO(b"Owned research sentence."), "text/plain")}
    res = client.post("/api/v1/analyze", files=files, headers=auth_headers)
    assert res.status_code == 202
    job_id = res.json()["job_id"]

    # Another regular user cannot access this job's status or PDF report
    assert client.get(f"/api/v1/status/{job_id}", headers=other_user_headers).status_code == 403
    assert client.get(f"/api/v1/documents/report/{job_id}", headers=other_user_headers).status_code == 403


def test_cookie_auth_enforces_csrf_double_submit():
    with TestClient(app) as cookie_client:
        reg = cookie_client.post(
            "/api/v1/auth/register",
            json={
                "email": "csrfuser@test.local",
                "name": "CSRF User",
                "password": "StrongPassword123!",
            },
        )
        assert reg.status_code in (201, 409)
        if reg.status_code == 409:
            login = cookie_client.post(
                "/api/v1/auth/login",
                json={"email": "csrfuser@test.local", "password": "StrongPassword123!"},
            )
            assert login.status_code == 200
            csrf_token = login.json()["csrf_token"]
        else:
            csrf_token = reg.json()["csrf_token"]

        # Mutating POST with cookie auth and NO X-CSRF-Token header must fail 403
        blocked = cookie_client.post("/api/v1/detect_ai", json={"text": "Testing CSRF protection."})
        assert blocked.status_code == 403
        assert "CSRF" in blocked.json()["detail"]

        # With valid X-CSRF-Token header it succeeds
        allowed = cookie_client.post(
            "/api/v1/detect_ai",
            json={"text": "Testing CSRF protection."},
            headers={"X-CSRF-Token": csrf_token},
        )
        assert allowed.status_code == 200


def test_input_sanitization_and_sqli_protection(client: TestClient, auth_headers):
    assert sanitize_filename("../../etc/passwd\x00.txt") == "passwd.txt"
    assert "\x00" not in sanitize_plain_text("hello\x00\x07world")

    # SQL injection attempt in search query parameter should not fail or leak rows
    res = client.get("/api/v1/reports?q=' OR '1'='1; DROP TABLE users;--", headers=auth_headers)
    assert res.status_code == 200
    assert res.json()["items"] == []


def test_db_rules_enforce_foreign_key_and_check_constraints():
    DatabaseService.initialize_db()
    with pytest.raises(sqlite3.IntegrityError):
        with DatabaseService.get_connection() as conn:
            conn.execute(
                "INSERT INTO sentences (document_id, sentence_index, text) VALUES (?, ?, ?);",
                ("nonexistent_doc_id", 0, "orphan sentence"),
            )


def test_cursor_pagination_on_reports(client: TestClient, auth_headers):
    # Create 3 distinct jobs
    job_ids = []
    for i in range(3):
        files = {"file": (f"paper_{i}.txt", io.BytesIO(f"Unique paper sentence number {i}.".encode()), "text/plain")}
        res = client.post("/api/v1/analyze", files=files, headers=auth_headers)
        assert res.status_code == 202
        job_ids.append(res.json()["job_id"])

    page1 = client.get("/api/v1/reports?limit=2", headers=auth_headers)
    assert page1.status_code == 200
    d1 = page1.json()
    assert len(d1["items"]) == 2
    assert d1["has_more"] is True
    assert d1["next_cursor"] is not None

    page2 = client.get(f"/api/v1/reports?limit=2&cursor={d1['next_cursor']}", headers=auth_headers)
    assert page2.status_code == 200
    d2 = page2.json()
    assert len(d2["items"]) >= 1
    ids1 = {x["id"] for x in d1["items"]}
    ids2 = {x["id"] for x in d2["items"]}
    assert ids1.isdisjoint(ids2)


def test_rate_limiter_enforces_429():
    rate_limiter.reset()
    for _ in range(3):
        allowed, _, _ = rate_limiter.check("test_scope", "127.0.0.1", limit=3, window_seconds=60)
        assert allowed is True
    allowed, remaining, retry_after = rate_limiter.check("test_scope", "127.0.0.1", limit=3, window_seconds=60)
    assert allowed is False
    assert remaining == 0
    assert retry_after >= 1


def test_spend_cap_blocks_excess_usage(client: TestClient, auth_headers):
    old_cap = settings.USER_DAILY_SPEND_CAP_USD
    settings.USER_DAILY_SPEND_CAP_USD = 0.0001
    try:
        res = client.post(
            "/api/v1/detect_ai",
            json={"text": "Checking spend cap enforcement."},
            headers=auth_headers,
        )
        assert res.status_code == 429
        assert "spend cap" in res.json()["detail"].lower()
    finally:
        settings.USER_DAILY_SPEND_CAP_USD = old_cap


def test_disguised_upload_rejected_at_analyze_endpoint(client: TestClient, auth_headers):
    files = {"file": ("fake.pdf", io.BytesIO(b"MZ_NOT_A_PDF_EXECUTABLE"), "application/pdf")}
    res = client.post("/api/v1/analyze", files=files, headers=auth_headers)
    assert res.status_code == 400
    assert "PDF signature" in res.json()["detail"]


def test_prod_readiness_audit(client: TestClient, admin_headers):
    res = client.get("/api/v1/admin/prod-check", headers=admin_headers)
    assert res.status_code == 200
    body = res.json()
    assert "checks" in body
    assert body["checks"]["debug_disabled"] is True
    assert body["checks"]["api_keys_hidden"] is True
