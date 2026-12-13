"""Request models for authentication, workspaces and simulated billing."""

from __future__ import annotations

from typing import Literal

from pydantic import Field

from .models import StrictModel

Role = Literal["owner", "admin", "member", "viewer", "client"]
InviteRole = Literal["admin", "member", "viewer", "client"]


class RegisterRequest(StrictModel):
    email: str = Field(min_length=3, max_length=254)
    password: str = Field(min_length=8, max_length=512)
    name: str = Field(min_length=1, max_length=120)
    workspace_name: str = Field(min_length=2, max_length=120)


class LoginRequest(StrictModel):
    email: str = Field(min_length=3, max_length=254)
    password: str = Field(min_length=1, max_length=512)
    workspace_id: str | None = Field(default=None, max_length=64)


class ProfileUpdate(StrictModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    email: str | None = Field(default=None, min_length=3, max_length=254)


class PasswordChange(StrictModel):
    current_password: str = Field(min_length=1, max_length=512)
    new_password: str = Field(min_length=8, max_length=512)


class WorkspaceCreate(StrictModel):
    name: str = Field(min_length=2, max_length=120)


class WorkspaceUpdate(StrictModel):
    name: str = Field(min_length=2, max_length=120)


class MemberInvite(StrictModel):
    email: str = Field(min_length=3, max_length=254)
    role: InviteRole = "member"


class MemberRoleUpdate(StrictModel):
    role: Role


class OnboardingUpdate(StrictModel):
    step: Literal["profile", "workspace", "plan", "first_objective"]
    value: bool = True


class SubscribeRequest(StrictModel):
    plan_id: str = Field(min_length=2, max_length=40)
