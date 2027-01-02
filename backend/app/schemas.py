from pydantic import BaseModel, EmailStr, Field

class RegisterIn(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    email: EmailStr
    password: str = Field(min_length=8, max_length=200)
class LoginIn(BaseModel):
    email: EmailStr
    password: str
    totp_code: str | None = None
class UserOut(BaseModel):
    id: str; name: str; email: str; is_active: bool
    role_key: str = "viewer"; business_access_all: bool = False
    must_change_password: bool = False
    permissions: list[str] = []
    model_config = {"from_attributes": True}
class MembershipOut(BaseModel):
    business_id: str; business_name: str; business_slug: str; role: str; color: str; currency: str
    permissions: list[str] = []
class MeOut(BaseModel):
    user: UserOut; memberships: list[MembershipOut]
class BusinessIn(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    slug: str | None = Field(default=None, max_length=100, pattern=r"^[a-z0-9-]+$")
    color: str = Field(default="#00B14F", pattern=r"^#[0-9A-Fa-f]{6}$")
    currency: str = Field(default="EUR", min_length=3, max_length=3)
    timezone: str = Field(default="Europe/Budapest", max_length=64)
class BusinessPatch(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    color: str | None = Field(default=None, pattern=r"^#[0-9A-Fa-f]{6}$")
    currency: str | None = Field(default=None, min_length=3, max_length=3)
    timezone: str | None = Field(default=None, max_length=64)
    status: str | None = Field(default=None, pattern=r"^(active|archived)$")
class BusinessOut(BaseModel):
    id: str; name: str; slug: str; color: str; currency: str; timezone: str; status: str; role: str
class InviteIn(BaseModel):
    email: EmailStr
    role: str = Field(default="viewer", max_length=50)
class RolePatch(BaseModel):
    role: str = Field(max_length=50)
class MemberOut(BaseModel):
    membership_id: str; user_id: str; name: str; email: str; role: str
class ResetRequestIn(BaseModel): email: EmailStr
class ResetIn(BaseModel):
    token: str; password: str = Field(min_length=8, max_length=200)
class InviteAcceptIn(BaseModel):
    token: str; name: str = Field(min_length=1, max_length=200); password: str = Field(min_length=8, max_length=200)
class AuditOut(BaseModel):
    id: str; business_id: str | None; actor_user_id: str | None; action: str
    entity_type: str; entity_id: str | None; details: str | None; created_at: str
