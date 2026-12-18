"""
앱 DB (SQLite) — 계정 · 조회 로그(감사) · 검증된 정답 쿼리 · 채팅 기록.

조회 대상 DB(content_platform.db)와 파일을 분리해서, 조회 대상 DB 는 항상 읽기전용으로만 연다.

계정
  - 가입 신청 → status='pending' → 관리자가 승인해야 로그인 가능
  - 비밀번호 10회 연속 실패 → status='locked' → 관리자가 잠금 해제
조회 로그 (감사 로그)
  - 해시 체인: 각 기록의 hash = SHA-256(이전 기록의 hash + 이 기록 내용)
    → 중간 기록을 고치거나 지우면 verify_log_chain() 에서 그 위치가 드러난다
  - 트리거로 UPDATE/DELETE 자체를 막아 앱 코드로는 수정 불가 (파일을 직접 고친 경우는 해시 체인으로 검출)
검증된 정답 쿼리
  - 관리자가 확인한 질문 + SQL. RAG 예시로 쓰이고, 거의 같은 질문은 LLM 없이 재사용
채팅 기록
  - 사용자별 질문·결과를 서버에 저장하고 30일이 지나면 자동 삭제
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import sqlite3
from datetime import datetime, timedelta

from app.config import settings

MAX_LOGIN_FAILURES = 10
HISTORY_KEEP_DAYS = 30
HISTORY_MAX_ROWS = 500          # 기록 하나에 저장하는 결과 행 수 상한
GENESIS_HASH = "0" * 64

_SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id             INTEGER PRIMARY KEY,
    login_id       TEXT NOT NULL UNIQUE,
    name           TEXT NOT NULL,
    department     TEXT NOT NULL,
    role           TEXT NOT NULL,          -- employee / admin
    password_salt  TEXT NOT NULL,
    password_hash  TEXT NOT NULL,
    created_at     TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS query_logs (
    id            INTEGER PRIMARY KEY,
    created_at    TEXT NOT NULL,
    login_id      TEXT,
    country       TEXT NOT NULL,
    question      TEXT NOT NULL,
    intent        TEXT,
    sql_source    TEXT,                    -- template / verified / llm / none
    status        TEXT NOT NULL,           -- success / blocked / error / chat
    block_reason  TEXT,
    sql           TEXT,
    row_count     INTEGER,
    elapsed_ms    INTEGER
);

CREATE TABLE IF NOT EXISTS verified_queries (
    id          INTEGER PRIMARY KEY,
    question    TEXT NOT NULL,
    sql         TEXT NOT NULL,
    country     TEXT NOT NULL DEFAULT 'ALL',
    note        TEXT,
    created_by  TEXT NOT NULL,
    created_at  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS chat_history (
    id            INTEGER PRIMARY KEY,
    login_id      TEXT NOT NULL,
    created_at    TEXT NOT NULL,
    question      TEXT NOT NULL,
    country       TEXT NOT NULL,
    response_json TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_history_user ON chat_history(login_id, created_at);
"""

# 중간 버전 app.db 에 없던 컬럼 — 서버 시작 시 없으면 추가
_USER_COLUMNS = {
    "email": "TEXT",
    "status": "TEXT NOT NULL DEFAULT 'active'",   # pending / active / rejected / locked
    "failed_count": "INTEGER NOT NULL DEFAULT 0",
    "locked_at": "TEXT",
    "reviewed_by": "TEXT",
    "reviewed_at": "TEXT",
}
_LOG_COLUMNS = {"prev_hash": "TEXT", "hash": "TEXT"}

_APPEND_ONLY_TRIGGERS = """
CREATE TRIGGER IF NOT EXISTS query_logs_no_update BEFORE UPDATE ON query_logs
BEGIN SELECT RAISE(ABORT, '감사 로그는 수정할 수 없습니다'); END;
CREATE TRIGGER IF NOT EXISTS query_logs_no_delete BEFORE DELETE ON query_logs
BEGIN SELECT RAISE(ABORT, '감사 로그는 삭제할 수 없습니다'); END;
"""

# 해시에 넣는 필드 (저장되는 값 그대로)
_CHAIN_FIELDS = ("id", "created_at", "login_id", "country", "question", "intent", "sql_source",
                 "status", "block_reason", "sql", "row_count", "elapsed_ms")

# 시연용 데모 계정 (README 에 안내)
DEMO_USERS = [
    ("demo", "demo1234", "김직원", "마케팅팀", "employee"),
    ("admin", "admin1234", "박관리", "데이터팀", "admin"),
]

# 처음 실행 시 넣어 두는 검증된 정답 쿼리 — 템플릿에 없는 질문 유형
SEED_VERIFIED_QUERIES: list[tuple[str, str, str]] = [
    ("결제수단별 매출",
     "SELECT p.method AS 결제수단, SUM(p.amount) AS 매출\nFROM payments p\nWHERE p.status = 'paid'\n"
     "GROUP BY p.method\nORDER BY 매출 DESC",
     "결제 완료 금액 기준"),
    ("성별 회원 수",
     "SELECT m.gender AS 성별, COUNT(*) AS 회원수\nFROM members m\nGROUP BY m.gender\nORDER BY 회원수 DESC",
     "탈퇴 회원 포함 전체"),
    ("가입 경로별 회원 수",
     "SELECT m.signup_channel AS 가입경로, COUNT(*) AS 회원수\nFROM members m\nGROUP BY m.signup_channel\n"
     "ORDER BY 회원수 DESC",
     "organic/google/kakao/line/apple/ad"),
    ("기기별 로그인 수",
     "SELECT l.device AS 기기, COUNT(*) AS 로그인수, COUNT(DISTINCT l.member_id) AS 회원수\nFROM login_logs l\n"
     "GROUP BY l.device\nORDER BY 로그인수 DESC",
     "android/ios/web"),
    ("작가별 매출 TOP 10",
     "SELECT a.pen_name AS 작가, SUM(u.coins) * 100 AS 매출\nFROM coin_usages u\n"
     "JOIN contents c ON c.content_id = u.content_id\nJOIN authors a ON a.author_id = c.author_id\n"
     "GROUP BY a.author_id, a.pen_name\nORDER BY 매출 DESC\nLIMIT 10",
     "코인 사용 × 100원 기준"),
    ("환불 건수와 환불 금액",
     "SELECT COUNT(*) AS 환불건수, SUM(p.amount) AS 환불금액\nFROM payments p\nWHERE p.status = 'refunded'",
     "status = 'refunded'"),
    ("회원 상태별 회원 수",
     "SELECT m.status AS 상태, COUNT(*) AS 회원수\nFROM members m\nGROUP BY m.status\nORDER BY 회원수 DESC",
     "active=활성, dormant=휴면, withdrawn=탈퇴"),
    ("완결 작품과 연재 작품 수",
     "SELECT CASE WHEN c.is_completed = 1 THEN '완결' ELSE '연재중' END AS 상태, COUNT(*) AS 작품수\n"
     "FROM contents c\nGROUP BY 상태",
     "is_completed 기준"),
    ("국가별 평균 결제 금액",
     "SELECT p.country AS 국가, COUNT(*) AS 결제건수, ROUND(AVG(p.amount)) AS 평균결제금액\nFROM payments p\n"
     "WHERE p.status = 'paid'\nGROUP BY p.country\nORDER BY 평균결제금액 DESC",
     "결제 완료 건 평균"),
    ("요일별 매출",
     "SELECT CASE strftime('%w', p.paid_at) WHEN '0' THEN '일' WHEN '1' THEN '월' WHEN '2' THEN '화'\n"
     "  WHEN '3' THEN '수' WHEN '4' THEN '목' WHEN '5' THEN '금' ELSE '토' END AS 요일,\n"
     "  SUM(p.amount) AS 매출\nFROM payments p\nWHERE p.status = 'paid'\n"
     "GROUP BY strftime('%w', p.paid_at)\nORDER BY strftime('%w', p.paid_at)",
     "결제 완료 금액, 일요일부터"),
    ("시간대별 로그인 수",
     "SELECT CAST(strftime('%H', l.login_at) AS INTEGER) AS 시간대, COUNT(*) AS 로그인수\nFROM login_logs l\n"
     "GROUP BY 시간대\nORDER BY 시간대",
     "0~23시"),
    ("계약 형태별 작품 수",
     "SELECT pa.contract_type AS 계약형태, COUNT(c.content_id) AS 작품수\nFROM partners pa\n"
     "JOIN contents c ON c.partner_id = pa.partner_id\nGROUP BY pa.contract_type",
     "exclusive=독점, non_exclusive=비독점"),
]


class AccountError(Exception):
    """로그인·가입 처리 중 사용자에게 보여줄 오류. code 는 HTTP 상태 코드."""

    def __init__(self, code: int, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


def _connect() -> sqlite3.Connection:
    settings.app_db_file.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(settings.app_db_file)
    conn.row_factory = sqlite3.Row
    return conn


def hash_password(password: str, salt: str) -> str:
    return hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt), 120_000).hex()


def _add_missing_columns(conn: sqlite3.Connection, table: str, columns: dict[str, str]) -> list[str]:
    have = {r["name"] for r in conn.execute(f"PRAGMA table_info({table})")}
    added = []
    for name, ddl in columns.items():
        if name not in have:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {name} {ddl}")
            added.append(name)
    return added


def init_app_db() -> None:
    with _connect() as conn:
        conn.executescript(_SCHEMA)
        _add_missing_columns(conn, "users", _USER_COLUMNS)
        _add_missing_columns(conn, "query_logs", _LOG_COLUMNS)
        _backfill_log_chain(conn)          # 중간 버전에서 쌓인 기록에 해시를 채운 뒤
        conn.executescript(_APPEND_ONLY_TRIGGERS)  # 수정·삭제 금지 트리거를 건다
        for login_id, password, name, dept, role in DEMO_USERS:
            exists = conn.execute("SELECT 1 FROM users WHERE login_id = ?", (login_id,)).fetchone()
            if exists:
                continue
            salt = os.urandom(16).hex()
            conn.execute(
                "INSERT INTO users (login_id, name, department, role, password_salt, password_hash, created_at, status)"
                " VALUES (?,?,?,?,?,?,?, 'active')",
                (login_id, name, dept, role, salt, hash_password(password, salt), _now()),
            )
        if not conn.execute("SELECT 1 FROM verified_queries LIMIT 1").fetchone():
            for q, sql, note in SEED_VERIFIED_QUERIES:
                conn.execute(
                    "INSERT INTO verified_queries (question, sql, country, note, created_by, created_at)"
                    " VALUES (?, ?, 'ALL', ?, 'system', ?)", (q, sql, note, _now()))
    purge_old_history()


# ── 계정 ────────────────────────────────────────────────────────────────

_PUBLIC_USER_COLS = ("id", "login_id", "name", "department", "role", "email", "status")


def _public(row: sqlite3.Row) -> dict:
    return {k: row[k] for k in _PUBLIC_USER_COLS}


def register_user(login_id: str, password: str, name: str, department: str, email: str) -> dict:
    salt = os.urandom(16).hex()
    try:
        with _connect() as conn:
            conn.execute(
                "INSERT INTO users (login_id, name, department, role, password_salt, password_hash, created_at,"
                " email, status) VALUES (?,?,?,'employee',?,?,?,?, 'pending')",
                (login_id, name, department, salt, hash_password(password, salt), _now(), email),
            )
            row = conn.execute("SELECT * FROM users WHERE login_id = ?", (login_id,)).fetchone()
    except sqlite3.IntegrityError:
        raise AccountError(409, "이미 사용 중인 아이디입니다")
    return _public(row)


def login(login_id: str, password: str) -> dict:
    """성공하면 사용자 정보, 실패하면 AccountError. 비밀번호 10회 연속 실패 시 잠금."""
    error: AccountError | None = None
    with _connect() as conn:
        # 실패 횟수 UPDATE 가 롤백되지 않도록 with 블록 안에서는 예외를 던지지 않고, 커밋한 뒤에 던진다
        row = conn.execute("SELECT * FROM users WHERE login_id = ?", (login_id,)).fetchone()
        if not row:
            error = AccountError(401, "아이디 또는 비밀번호가 올바르지 않습니다")
        elif row["status"] == "locked":
            error = AccountError(423, f"비밀번호를 {MAX_LOGIN_FAILURES}회 틀려 잠긴 계정입니다. 관리자에게 잠금 해제를 요청하세요")
        elif not hmac.compare_digest(row["password_hash"], hash_password(password, row["password_salt"])):
            if row["status"] != "active":
                error = AccountError(401, "아이디 또는 비밀번호가 올바르지 않습니다")
            else:
                failed = row["failed_count"] + 1
                if failed >= MAX_LOGIN_FAILURES:
                    conn.execute("UPDATE users SET failed_count = ?, status = 'locked', locked_at = ? WHERE id = ?",
                                 (failed, _now(), row["id"]))
                    error = AccountError(423, f"비밀번호를 {MAX_LOGIN_FAILURES}회 틀려 계정이 잠겼습니다. "
                                              "관리자에게 잠금 해제를 요청하세요")
                else:
                    conn.execute("UPDATE users SET failed_count = ? WHERE id = ?", (failed, row["id"]))
                    error = AccountError(401, f"아이디 또는 비밀번호가 올바르지 않습니다 ({failed}/{MAX_LOGIN_FAILURES}회 실패)")
        elif row["status"] == "pending":
            error = AccountError(403, "관리자 승인 대기 중인 계정입니다")
        elif row["status"] == "rejected":
            error = AccountError(403, "가입 신청이 거절된 계정입니다")
        elif row["failed_count"]:
            conn.execute("UPDATE users SET failed_count = 0 WHERE id = ?", (row["id"],))
    if error:
        raise error
    return _public(row)


def get_user(user_id: int) -> dict | None:
    with _connect() as conn:
        row = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
    return _public(row) if row else None


def list_users() -> list[dict]:
    with _connect() as conn:
        rows = conn.execute(
            "SELECT id, login_id, name, department, role, email, status, failed_count, locked_at, created_at,"
            " reviewed_by, reviewed_at FROM users"
            " ORDER BY CASE status WHEN 'pending' THEN 0 WHEN 'locked' THEN 1 ELSE 2 END, id"
        ).fetchall()
    return [dict(r) for r in rows]


def review_user(user_id: int, action: str, admin_login_id: str) -> dict:
    """action: approve(pending→active) / reject(pending→rejected) / unlock(locked→active)."""
    allowed = {"approve": ("pending", "active"), "reject": ("pending", "rejected"), "unlock": ("locked", "active")}
    before, after = allowed[action]
    with _connect() as conn:
        row = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
        if not row:
            raise AccountError(404, "없는 계정입니다")
        if row["status"] != before:
            raise AccountError(409, f"현재 상태({row['status']})에서는 할 수 없는 작업입니다")
        conn.execute(
            "UPDATE users SET status = ?, failed_count = 0, locked_at = NULL, reviewed_by = ?, reviewed_at = ?"
            " WHERE id = ?", (after, admin_login_id, _now(), user_id))
        row = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
    return _public(row)


# ── 조회 로그 (해시 체인) ───────────────────────────────────────────────

def compute_log_hash(prev_hash: str, record: dict) -> str:
    payload = json.dumps({k: record.get(k) for k in _CHAIN_FIELDS}, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256((prev_hash + payload).encode("utf-8")).hexdigest()


def _backfill_log_chain(conn: sqlite3.Connection) -> None:
    """해시가 비어 있는 기록(중간 버전 데이터)에 체인을 이어 붙인다. 트리거를 걸기 전에만 호출."""
    missing = conn.execute("SELECT COUNT(*) FROM query_logs WHERE hash IS NULL").fetchone()[0]
    if not missing:
        return
    conn.execute("DROP TRIGGER IF EXISTS query_logs_no_update")
    prev = GENESIS_HASH
    for row in conn.execute("SELECT * FROM query_logs ORDER BY id").fetchall():
        rec = dict(row)
        if rec["hash"] is None:
            h = compute_log_hash(prev, rec)
            conn.execute("UPDATE query_logs SET prev_hash = ?, hash = ? WHERE id = ?", (prev, h, rec["id"]))
            prev = h
        else:
            prev = rec["hash"]


def add_query_log(entry: dict) -> dict:
    cols = ["login_id", "country", "question", "intent", "sql_source", "status",
            "block_reason", "sql", "row_count", "elapsed_ms"]
    conn = _connect()
    conn.isolation_level = None
    try:
        # 마지막 해시를 읽고 쓰는 사이에 다른 요청이 끼어들지 않게 쓰기 잠금을 먼저 잡는다
        conn.execute("BEGIN IMMEDIATE")
        last = conn.execute("SELECT id, hash FROM query_logs ORDER BY id DESC LIMIT 1").fetchone()
        rec = {c: entry.get(c) for c in cols}
        rec["id"] = (last["id"] + 1) if last else 1
        rec["created_at"] = _now()
        prev = last["hash"] if last else GENESIS_HASH
        rec["prev_hash"] = prev
        rec["hash"] = compute_log_hash(prev, rec)
        names = ["id", "created_at", *cols, "prev_hash", "hash"]
        conn.execute(f"INSERT INTO query_logs ({', '.join(names)}) VALUES ({', '.join('?' * len(names))})",
                     [rec[n] for n in names])
        conn.execute("COMMIT")
        return rec
    except Exception:
        conn.execute("ROLLBACK")
        raise
    finally:
        conn.close()


def verify_log_chain() -> dict:
    """처음 기록부터 해시를 다시 계산해서 저장된 값·연결과 비교한다."""
    with _connect() as conn:
        rows = [dict(r) for r in conn.execute("SELECT * FROM query_logs ORDER BY id").fetchall()]
    prev = GENESIS_HASH
    for i, rec in enumerate(rows):
        if rec["prev_hash"] != prev:
            return {"ok": False, "checked": i, "total": len(rows), "broken_id": rec["id"],
                    "reason": "이전 기록과 연결이 끊김 (앞 기록이 삭제·수정됐거나 순서가 바뀜)", "last_hash": None}
        if compute_log_hash(prev, rec) != rec["hash"]:
            return {"ok": False, "checked": i, "total": len(rows), "broken_id": rec["id"],
                    "reason": "기록 내용이 저장 당시와 다름 (내용 변조)", "last_hash": None}
        prev = rec["hash"]
    return {"ok": True, "checked": len(rows), "total": len(rows), "broken_id": None, "reason": None,
            "last_hash": prev if rows else None}


def list_query_logs(limit: int = 100, status: str | None = None) -> list[dict]:
    sql = "SELECT * FROM query_logs"
    params: list = []
    if status:
        sql += " WHERE status = ?"
        params.append(status)
    sql += " ORDER BY id DESC LIMIT ?"
    params.append(limit)
    with _connect() as conn:
        return [dict(r) for r in conn.execute(sql, params).fetchall()]


def query_log_stats() -> dict:
    with _connect() as conn:
        row = conn.execute(
            """
            SELECT COUNT(*) AS total,
                   SUM(status = 'success') AS success,
                   SUM(status = 'blocked') AS blocked,
                   SUM(status = 'error') AS error,
                   SUM(sql_source = 'template') AS template,
                   SUM(sql_source = 'verified') AS verified,
                   SUM(sql_source = 'llm') AS llm,
                   SUM(date(created_at) = date('now', 'localtime')) AS today
            FROM query_logs
            """
        ).fetchone()
        pending = conn.execute("SELECT COUNT(*) FROM users WHERE status = 'pending'").fetchone()[0]
        locked = conn.execute("SELECT COUNT(*) FROM users WHERE status = 'locked'").fetchone()[0]
    stats = {k: (row[k] or 0) for k in row.keys()}
    stats.update(pending_users=pending, locked_users=locked)
    return stats


# ── 검증된 정답 쿼리 ────────────────────────────────────────────────────

def list_verified_queries() -> list[dict]:
    with _connect() as conn:
        return [dict(r) for r in conn.execute("SELECT * FROM verified_queries ORDER BY id").fetchall()]


def add_verified_query(question: str, sql: str, country: str, note: str | None, created_by: str) -> dict:
    with _connect() as conn:
        cur = conn.execute(
            "INSERT INTO verified_queries (question, sql, country, note, created_by, created_at)"
            " VALUES (?,?,?,?,?,?)", (question, sql, country, note, created_by, _now()))
        return dict(conn.execute("SELECT * FROM verified_queries WHERE id = ?", (cur.lastrowid,)).fetchone())


def delete_verified_query(query_id: int) -> bool:
    with _connect() as conn:
        return conn.execute("DELETE FROM verified_queries WHERE id = ?", (query_id,)).rowcount > 0


# ── 채팅 기록 (30일 보관) ───────────────────────────────────────────────

def purge_old_history(days: int = HISTORY_KEEP_DAYS) -> int:
    cutoff = (datetime.now() - timedelta(days=days)).strftime("%Y-%m-%d %H:%M:%S")
    with _connect() as conn:
        return conn.execute("DELETE FROM chat_history WHERE created_at < ?", (cutoff,)).rowcount


def add_history(login_id: str, question: str, country: str, response: dict) -> int:
    stored = dict(response)
    if len(stored.get("rows") or []) > HISTORY_MAX_ROWS:
        stored["rows"] = stored["rows"][:HISTORY_MAX_ROWS]
        stored["truncated"] = True
    with _connect() as conn:
        cur = conn.execute(
            "INSERT INTO chat_history (login_id, created_at, question, country, response_json) VALUES (?,?,?,?,?)",
            (login_id, _now(), question, country, json.dumps(stored, ensure_ascii=False, default=str)))
        return cur.lastrowid


def list_history(login_id: str, limit: int = 30) -> list[dict]:
    purge_old_history()
    with _connect() as conn:
        rows = conn.execute(
            "SELECT id, created_at, question, country, response_json FROM chat_history"
            " WHERE login_id = ? ORDER BY id DESC LIMIT ?", (login_id, limit)).fetchall()
    return [{"id": r["id"], "created_at": r["created_at"], "question": r["question"], "country": r["country"],
             "response": json.loads(r["response_json"])} for r in reversed(rows)]


def clear_history(login_id: str) -> int:
    with _connect() as conn:
        return conn.execute("DELETE FROM chat_history WHERE login_id = ?", (login_id,)).rowcount


def _now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")
