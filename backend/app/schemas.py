
from pydantic import BaseModel, ConfigDict, EmailStr, Field


class MatchResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    team_a: str
    team_b: str
    status: str
    is_demo: bool


class SignupRequest(BaseModel):
    name: str = Field(min_length=2, max_length=100)
    email: EmailStr
    password: str = Field(min_length=8, max_length=128)


class LoginRequest(BaseModel):
    email: EmailStr
    password: str = Field(min_length=1, max_length=128)


class UserResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    email: EmailStr
    role: str

class AuthResponse(BaseModel):
    token: str
    user: UserResponse

class SimulateRequest(BaseModel):
    action: str = Field(pattern="^(start|stop)$")