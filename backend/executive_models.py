"""Request models for executive-team projects, messages and orchestration."""

from __future__ import annotations

from typing import Literal

from pydantic import Field, model_validator

from .models import StrictModel

ProjectStatus = Literal["new", "delegated", "active", "awaiting_approval", "review", "reviewed", "cancelled"]


class ProjectCreate(StrictModel):
    title: str = Field(min_length=3, max_length=200)
    description: str = Field(default="", max_length=5000)
    objective_id: str | None = Field(default=None, max_length=64)
    owner_agent_id: str = Field(default="ceo", pattern=r"^[a-z0-9_-]+$", max_length=60)


class ProjectUpdate(StrictModel):
    title: str | None = Field(default=None, min_length=3, max_length=200)
    description: str | None = Field(default=None, max_length=5000)
    status: ProjectStatus | None = None


class MessageCreate(StrictModel):
    from_agent_id: str = Field(default="ceo", pattern=r"^[a-z0-9_-]+$", max_length=60)
    to_department_id: str | None = Field(default=None, max_length=60)
    to_agent_id: str | None = Field(default=None, pattern=r"^[a-z0-9_-]+$", max_length=60)
    project_id: str | None = Field(default=None, max_length=64)
    subject: str = Field(min_length=2, max_length=200)
    body: str = Field(min_length=1, max_length=20000)

    @model_validator(mode="after")
    def _one_target(self) -> "MessageCreate":
        if not self.to_department_id and not self.to_agent_id:
            raise ValueError("Provide to_department_id or to_agent_id.")
        return self


class OrchestrateRequest(StrictModel):
    use_ai: bool = True


class ReviewRequest(StrictModel):
    use_ai: bool = True
