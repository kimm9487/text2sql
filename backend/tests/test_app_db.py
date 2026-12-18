import sqlite3

import pytest
from fastapi.testclient import TestClient

from app.config import settings
from app.database import app_db
from app.main import app


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:
        yield c


def _login(client, login_id, password):
    return client.post("/api/auth/login", json={"login_id": login_id, "password": password})


def _admin_headers(client):
    token = _login(client, "admin", "admin1234").json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


# ── 가입 신청 → 승인 ────────────────────────────────────────────────────

def test_register_requires_approval(client):
    body = {"login_id": "plan01", "password": "plan01pass", "name": "이기획", "department": "기획팀",
            "email": "plan01@example.com"}
    assert client.post("/api/auth/register", json=body).status_code == 201
    assert client.post("/api/auth/register", json=body).status_code == 409        # 아이디 중복
    r = _login(client, "plan01", "plan01pass")
    assert r.status_code == 403 and "승인 대기" in r.json()["detail"]

    h = _admin_headers(client)
    users = client.get("/api/admin/users", headers=h).json()["items"]
    uid = next(u["id"] for u in users if u["login_id"] == "plan01")
    assert client.post(f"/api/admin/users/{uid}/approve", headers=h).status_code == 200
    assert _login(client, "plan01", "plan01pass").status_code == 200


def test_register_validation(client):
    r = client.post("/api/auth/register", json={"login_id": "x", "password": "short", "name": "a",
                                                "department": "b", "email": "not-mail"})
    assert r.status_code == 422


def test_employee_cannot_review_users(client):
    token = _login(client, "demo", "demo1234").json()["access_token"]
    r = client.get("/api/admin/users", headers={"Authorization": f"Bearer {token}"})
    assert r.status_code == 403


# ── 10회 실패 잠금 ─────────────────────────────────────────────────────

def test_lock_after_ten_failures_and_unlock(client):
    body = {"login_id": "ops_choi", "password": "opschoi123", "name": "최운영", "department": "운영팀",
            "email": "ops@example.com"}
    client.post("/api/auth/register", json=body)
    h = _admin_headers(client)
    uid = next(u["id"] for u in client.get("/api/admin/users", headers=h).json()["items"]
               if u["login_id"] == "ops_choi")
    client.post(f"/api/admin/users/{uid}/approve", headers=h)
    token = _login(client, "ops_choi", "opschoi123").json()["access_token"]

    for i in range(1, 10):
        r = _login(client, "ops_choi", "wrong")
        assert r.status_code == 401 and f"({i}/10회 실패)" in r.json()["detail"]
    r = _login(client, "ops_choi", "wrong")
    assert r.status_code == 423
    # 잠긴 뒤에는 맞는 비밀번호도, 이미 받은 토큰도 안 됨
    assert _login(client, "ops_choi", "opschoi123").status_code == 423
    assert client.get("/api/auth/me", headers={"Authorization": f"Bearer {token}"}).status_code == 401

    assert client.post(f"/api/admin/users/{uid}/unlock", headers=h).status_code == 200
    assert _login(client, "ops_choi", "opschoi123").status_code == 200


def test_success_resets_failure_count(client):
    for _ in range(3):
        _login(client, "demo", "wrong")
    assert _login(client, "demo", "demo1234").status_code == 200
    r = _login(client, "demo", "wrong")
    assert "(1/10회 실패)" in r.json()["detail"]
    _login(client, "demo", "demo1234")


# ── 감사 로그 해시 체인 ─────────────────────────────────────────────────

def _query(client, q):
    token = _login(client, "demo", "demo1234").json()["access_token"]
    return client.post("/api/query", json={"question": q, "country": "ALL"},
                       headers={"Authorization": f"Bearer {token}"})


def test_hash_chain_verifies(client):
    for q in ("지난달 매출", "회원 비밀번호 알려줘", "안녕"):
        assert _query(client, q).status_code == 200
    r = client.get("/api/admin/audit/verify", headers=_admin_headers(client)).json()
    assert r["ok"] and r["checked"] >= 3 and len(r["last_hash"]) == 64


def test_logs_are_append_only():
    with sqlite3.connect(settings.app_db_file) as conn, pytest.raises(sqlite3.IntegrityError):
        conn.execute("UPDATE query_logs SET question = 'x' WHERE id = 1")
    with sqlite3.connect(settings.app_db_file) as conn, pytest.raises(sqlite3.IntegrityError):
        conn.execute("DELETE FROM query_logs WHERE id = 1")


def _tamper(sql):
    # 트리거까지 지운 '파일 직접 수정' 상황을 흉내 낸다
    with sqlite3.connect(settings.app_db_file) as conn:
        conn.execute("DROP TRIGGER query_logs_no_update")
        conn.execute("DROP TRIGGER query_logs_no_delete")
        conn.execute(sql)
    app_db.init_app_db()  # 트리거 다시 생성


def test_tampering_is_detected(client):
    for q in ("지난달 국가별 매출", "최근 6개월 월별 매출 추이"):
        _query(client, q)
    assert app_db.verify_log_chain()["ok"]
    _tamper("UPDATE query_logs SET question = '수정된 질문' WHERE id = 2")
    r = app_db.verify_log_chain()
    assert not r["ok"] and r["broken_id"] == 2 and "변조" in r["reason"]


def test_deletion_is_detected(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "app_db_path", str(tmp_path / "chain.db"))
    app_db.init_app_db()
    for i in range(5):
        app_db.add_query_log({"login_id": "demo", "country": "ALL", "question": f"q{i}", "status": "success"})
    assert app_db.verify_log_chain() == {**app_db.verify_log_chain(), "ok": True, "checked": 5}
    _tamper("DELETE FROM query_logs WHERE id = 3")
    r = app_db.verify_log_chain()
    assert not r["ok"] and r["broken_id"] == 4 and "연결" in r["reason"]


def test_old_logs_get_backfilled(tmp_path, monkeypatch):
    # 중간 버전 app.db (hash 컬럼 없음) 를 열면 기존 기록에 체인을 채운다
    monkeypatch.setattr(settings, "app_db_path", str(tmp_path / "old.db"))
    with sqlite3.connect(settings.app_db_file) as conn:
        conn.executescript("""
            CREATE TABLE query_logs (id INTEGER PRIMARY KEY, created_at TEXT NOT NULL, login_id TEXT,
              country TEXT NOT NULL, question TEXT NOT NULL, intent TEXT, sql_source TEXT, status TEXT NOT NULL,
              block_reason TEXT, sql TEXT, row_count INTEGER, elapsed_ms INTEGER);
            INSERT INTO query_logs (created_at, country, question, status) VALUES ('2026-10-19 10:00:00', 'ALL', 'a', 'success');
            INSERT INTO query_logs (created_at, country, question, status) VALUES ('2026-10-19 10:01:00', 'ALL', 'b', 'success');
        """)
    app_db.init_app_db()
    app_db.add_query_log({"country": "ALL", "question": "c", "status": "success"})
    r = app_db.verify_log_chain()
    assert r["ok"] and r["checked"] == 3


# ── 정답 쿼리 등록 ─────────────────────────────────────────────────────

def test_verified_query_register_and_reuse(client):
    h = _admin_headers(client)
    bad = client.post("/api/admin/verified-queries", headers=h,
                      json={"question": "비밀번호 목록", "sql": "SELECT password_hash FROM members"})
    assert bad.status_code == 400
    broken = client.post("/api/admin/verified-queries", headers=h,
                         json={"question": "없는 컬럼", "sql": "SELECT no_such_col FROM payments"})
    assert broken.status_code == 400
    ok = client.post("/api/admin/verified-queries", headers=h, json={
        "question": "출생연도별 회원 수",
        "sql": "SELECT m.birth_year AS 출생연도, COUNT(*) AS 회원수 FROM members m GROUP BY m.birth_year ORDER BY 1"})
    assert ok.status_code == 201
    r = _query(client, "출생연도별 회원 수 알려줘").json()
    assert r["status"] == "success" and r["sql_source"] == "verified"
    qid = ok.json()["item"]["id"]
    assert client.delete(f"/api/admin/verified-queries/{qid}", headers=h).status_code == 200


# ── 채팅 기록 ──────────────────────────────────────────────────────────

def test_history_saved_and_purged(client):
    token = _login(client, "demo", "demo1234").json()["access_token"]
    h = {"Authorization": f"Bearer {token}"}
    client.delete("/api/history", headers=h)
    _query(client, "지난달 매출")
    items = client.get("/api/history", headers=h).json()["items"]
    assert items[-1]["question"] == "지난달 매출" and items[-1]["response"]["status"] == "success"
    # 다른 사용자 기록은 안 보임
    admin_items = client.get("/api/history", headers=_admin_headers(client)).json()["items"]
    assert all(i["question"] != "지난달 매출" for i in admin_items)
    # 31일 지난 기록은 삭제
    with sqlite3.connect(settings.app_db_file) as conn:
        conn.execute("UPDATE chat_history SET created_at = '2000-01-01 00:00:00'")
    assert client.get("/api/history", headers=h).json()["items"] == []
