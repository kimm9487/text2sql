from fastapi import APIRouter, Depends, HTTPException

from app.auth import create_access_token, get_current_user
from app.database import app_db
from app.schemas import LoginRequest, RegisterRequest

router = APIRouter(prefix="/api/auth", tags=["auth"])


@router.post("/login")
def login(req: LoginRequest):
    try:
        user = app_db.login(req.login_id.strip(), req.password)
    except app_db.AccountError as e:
        raise HTTPException(e.code, e.message)
    return {"access_token": create_access_token(user), "token_type": "bearer", "user": user}


@router.post("/register", status_code=201)
def register(req: RegisterRequest):
    """가입 신청 — 관리자가 승인해야 로그인할 수 있다."""
    try:
        user = app_db.register_user(req.login_id.strip(), req.password, req.name.strip(),
                                    req.department.strip(), req.email.strip())
    except app_db.AccountError as e:
        raise HTTPException(e.code, e.message)
    return {"user": user, "message": "가입 신청이 접수되었습니다. 관리자 승인 후 로그인할 수 있습니다."}


@router.get("/me")
def me(user: dict = Depends(get_current_user)):
    return user
