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

    @field_validator("display_name", mode="before")
    @classmethod
    def _strip_name(cls, v: object) -> object:
        # Strip before the length check so a blank name is a 422, not a whitespace-only display name.
        return v.strip() if isinstance(v, str) else v

    @field_validator("password")
    @classmethod
    def _pw(cls, v: str) -> str:
        return validate_password(v)


class MeResponse(BaseModel):
    user: UserOut
    auth_method: Literal["session", "pat"]
    scopes: list[str]


class SetupStatus(BaseModel):
    # True only while the instance has no user at all (fresh install, before `app.cli create-user`).
    needs_first_user: bool


class PasswordChangeRequest(BaseModel):
    current_password: str = Field(min_length=1, max_length=1024)
    new_password: str

    @field_validator("new_password")
    @classmethod
    def _pw(cls, v: str) -> str:
        return validate_password(v)
