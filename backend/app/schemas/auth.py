import uuid

from pydantic import BaseModel, EmailStr

from app.core.permissions import Role


class LoginRequest(BaseModel):
    email: EmailStr
    password: str


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"


class MeResponse(BaseModel):
    id: uuid.UUID
    email: str
    full_name: str
    role: Role
    org_id: uuid.UUID | None
    org_name: str | None
    permissions: list[str]
