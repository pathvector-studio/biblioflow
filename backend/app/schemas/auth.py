from typing import Literal

from pydantic import BaseModel, EmailStr, Field, field_validator

from app.core.security import validate_password
from app.schemas.paper import reject_nul
from app.schemas.user import UserOut


class LoginRequest(BaseModel):
    email: EmailStr
    password: str = Field(min_length=1, max_length=1024)


class RegisterRequest(BaseModel):
    email: EmailStr
    password: str
    display_name: str | None = Field(default=None, min_length=1, max_length=100)

    _no_nul = field_validator("display_name")(reject_nul)

    @field_validator("password")
    @classmethod
    def _pw(cls, v: str) -> str:
        return validate_password(v)


class MeResponse(BaseModel):
    user: UserOut
    auth_method: Literal["session", "pat"]
    scopes: list[str]


class PasswordChangeRequest(BaseModel):
    current_password: str = Field(min_length=1, max_length=1024)
    new_password: str

    @field_validator("new_password")
    @classmethod
    def _pw(cls, v: str) -> str:
        return validate_password(v)
