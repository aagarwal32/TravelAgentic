import re
from typing import Optional
from pydantic import BaseModel, ConfigDict, EmailStr, Field, SecretStr, field_validator
from pydantic_core import PydanticCustomError


class UserRegisterRequest(BaseModel):
    username: str = Field(min_length=3, max_length=25)
    email: EmailStr
    password: str = Field(min_length=8, max_length=128)
    first_name: Optional[str] = Field(default=None, max_length=25)
    last_name: Optional[str] = Field(default=None, max_length=25)

    @field_validator("username")
    @classmethod
    def reject_email_username(cls, value: str) -> str:
        if re.fullmatch(r"[^\s@]+@[^\s@]+", value.strip()):
            raise PydanticCustomError("email_username", "Choose a username other than an email address.")
        return value


class EmailRequest(BaseModel):
    email: EmailStr


class EmailLinkRequest(BaseModel):
    token: SecretStr
    password: SecretStr


class GoogleSignInRequest(BaseModel):
    credential: str = Field(min_length=1, max_length=16384)
    password: Optional[str] = Field(default=None, max_length=128)


class UserResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    username: str
    email: str
    first_name: Optional[str] = None
    last_name: Optional[str] = None
