from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field


class LoginRequest(BaseModel):
    login_id: str = Field(min_length=1, max_length=50)
    password: str = Field(min_length=1, max_length=100)


class RegisterRequest(BaseModel):
    login_id: str = Field(pattern=r"^[A-Za-z0-9_]{4,20}$")
    password: str = Field(min_length=8, max_length=100)
    name: str = Field(min_length=1, max_length=30)
    department: str = Field(min_length=1, max_length=30)
    email: str = Field(pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$", max_length=100)


class QueryRequest(BaseModel):
    question: str = Field(min_length=1, max_length=500)
    country: Literal["ALL", "KR", "JP", "TW"] = "ALL"


class VerifiedQueryRequest(BaseModel):
    question: str = Field(min_length=2, max_length=200)
    sql: str = Field(min_length=10, max_length=4000)
    country: Literal["ALL", "KR", "JP", "TW"] = "ALL"
    note: str | None = Field(default=None, max_length=200)
