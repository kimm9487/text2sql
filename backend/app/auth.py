"""
JWT 인증.

- 로그인 성공 시 JWT 발급, 역할(직원/관리자) 구분
- 가입 신청 → 관리자 승인, 비밀번호 10회 실패 잠금은 app_db.login 에서 처리
- 토큰이 살아 있어도 계정이 잠기거나 승인 취소되면 다음 요청부터 막는다
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import jwt
from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from app.config import settings
from app.database import app_db

_bearer = HTTPBearer(auto_error=False)
_ALGORITHM = "HS256"


def create_access_token(user: dict) -> str:
    now = datetime.now(timezone.utc)
    payload = {
        "sub": str(user["id"]),
        "login_id": user["login_id"],
        "role": user["role"],
        "iat": now,
        "exp": now + timedelta(minutes=settings.jwt_expire_minutes),
    }
    return jwt.encode(payload, settings.jwt_secret_key, algorithm=_ALGORITHM)


def get_current_user(credentials: HTTPAuthorizationCredentials | None = Depends(_bearer)) -> dict:
    if credentials is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "로그인이 필요합니다")
    try:
        payload = jwt.decode(credentials.credentials, settings.jwt_secret_key, algorithms=[_ALGORITHM])
    except jwt.ExpiredSignatureError:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "로그인이 만료되었습니다")
    except jwt.InvalidTokenError:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "유효하지 않은 토큰입니다")
    user = app_db.get_user(int(payload["sub"]))
    if not user:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "존재하지 않는 계정입니다")
    if user["status"] != "active":
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "사용할 수 없는 계정입니다 (잠김 또는 승인 전)")
    return user


def require_admin(user: dict = Depends(get_current_user)) -> dict:
    if user["role"] != "admin":
        raise HTTPException(status.HTTP_403_FORBIDDEN, "관리자만 접근할 수 있습니다")
    return user
