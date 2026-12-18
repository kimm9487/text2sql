import sqlite3
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query

from app.auth import require_admin
from app.database import app_db
from app.database.sqlite_client import execute_select
from app.pipeline.sql_validator import validate_sql
from app.schemas import VerifiedQueryRequest

router = APIRouter(prefix="/api/admin", tags=["admin"])


@router.get("/logs")
def logs(
    status: Literal["success", "blocked", "error", "chat"] | None = None,
    limit: int = Query(100, ge=1, le=500),
    admin: dict = Depends(require_admin),
):
    return {"stats": app_db.query_log_stats(), "items": app_db.list_query_logs(limit, status)}


@router.get("/audit/verify")
def verify_audit(admin: dict = Depends(require_admin)):
    """조회 로그 해시 체인 무결성 검증."""
    return app_db.verify_log_chain()


# ── 계정 승인 · 잠금 해제 ───────────────────────────────────────────────

@router.get("/users")
def users(admin: dict = Depends(require_admin)):
    return {"items": app_db.list_users()}


@router.post("/users/{user_id}/{action}")
def review_user(user_id: int, action: Literal["approve", "reject", "unlock"], admin: dict = Depends(require_admin)):
    try:
        return {"user": app_db.review_user(user_id, action, admin["login_id"])}
    except app_db.AccountError as e:
        raise HTTPException(e.code, e.message)


# ── 검증된 정답 쿼리 ────────────────────────────────────────────────────

@router.get("/verified-queries")
def verified_queries(admin: dict = Depends(require_admin)):
    return {"items": app_db.list_verified_queries()}


@router.post("/verified-queries", status_code=201)
def add_verified_query(req: VerifiedQueryRequest, admin: dict = Depends(require_admin)):
    """등록 전에 검증기 통과 + 실제 실행까지 확인한다 (틀린 SQL 이 정답으로 쌓이지 않게)."""
    v = validate_sql(req.sql)
    if not v.ok:
        raise HTTPException(400, "SQL 검증 실패: " + " / ".join(v.errors))
    try:
        execute_select(v.sql, max_rows=5)
    except sqlite3.Error as e:
        raise HTTPException(400, f"SQL 실행 실패: {e}")
    except Exception as e:  # ReadOnlyViolation, QueryTimeout
        raise HTTPException(400, str(e))
    item = app_db.add_verified_query(req.question.strip(), req.sql.strip().rstrip(";"), req.country,
                                     req.note, admin["login_id"])
    return {"item": item}


@router.delete("/verified-queries/{query_id}")
def delete_verified_query(query_id: int, admin: dict = Depends(require_admin)):
    if not app_db.delete_verified_query(query_id):
        raise HTTPException(404, "없는 정답 쿼리입니다")
    return {"ok": True}
