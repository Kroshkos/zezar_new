from datetime import date
from typing import Annotated, Literal

from pydantic import AfterValidator, Field, StrictInt

from .orgs import Body, Name, Version

Day = Annotated[
    str,
    Field(pattern=r"^\d{4}-\d{2}-\d{2}$"),
    AfterValidator(lambda s: date.fromisoformat(s).isoformat()),
]
Money = Annotated[StrictInt, Field(ge=-(2**63), le=2**63 - 1)]
Kind = Literal["subgoal", "task", "activity", "milestone"]
Mark = Literal["initial", "intermediate", "final"]
Severity = Literal["low", "medium", "high", "critical"]


class NewPlan(Body):
    name: Name
    goal: str = ""


class PlanEdit(Version):
    kanban_enabled: Literal[True] | None = None
    name: Name | None = None
    goal: str | None = None


class Purchase(Body):
    name: Annotated[str, Field(min_length=1, max_length=500)]
    amount: Annotated[StrictInt, Field(ge=0, le=2**63 - 1)]


class Fields(Body):
    purchases: Annotated[list[Purchase], Field(max_length=500)] | None = None
    start: Day | None = None
    end: Day | None = None
    fact_start: Day | None = None
    fact_end: Day | None = None
    cost_plan: Money | None = None
    cost_fact: Money | None = None
    cost_type: Literal["one_time", "recurring"] | None = None
    recurrence_period: Literal["week", "month"] | None = None
    recurrence_count: Annotated[StrictInt, Field(gt=0, le=2147483647)] | None = None
    milestone_type: Mark | None = None


class NewItem(Fields):
    name: Name
    kind: Kind
    parent_id: Name | None = None
    slot: Annotated[StrictInt, Field(ge=0, le=7)] | None = None
    assignee_id: Name | None = None


class EditItem(Fields, Version):
    name: Name | None = None


class Assign(Version):
    assignee_id: Name | None


class SetStatus(Version):
    status: Literal["not_started", "in_progress", "blocked", "done"]
    reason: str | None = None


class Dependencies(Version):
    depends_on: list[Name]


class Shift(Version):
    days: StrictInt
    followers: dict[str, StrictInt] = Field(
        default_factory=dict,
        description="Идентификаторы выбранных зависимых элементов и их версии",
    )


class NewIssue(Body):
    name: Name
    severity: Severity
    owner_id: Name | None = None


class EditIssue(Version):
    name: Name | None = None
    severity: Severity | None = None
    owner_id: Name | None = None
    status: Literal["open", "resolved"] | None = None


class Coverage(Version):
    milestone_id: Name
    issue_ids: list[Name]
