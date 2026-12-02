from datetime import date

from pydantic import BaseModel, Field

from optimizer.models.coverage import PhaseCoverage


class AssignmentWeights(BaseModel):
    performance: float = Field(default=0.25, ge=0, le=1, description="Weight for skill fit and seniority.")
    chemistry: float = Field(
        default=0.25,
        ge=0,
        le=1,
        description="Weight for pairwise affinity between members.",
    )
    growth: float = Field(default=0.25, ge=0, le=1, description="Weight for learning opportunities.")
    cost: float = Field(
        default=0.25, ge=0, le=1, description="Weight for favouring junior people, a proxy for a lower cost."
    )
    preference: float = Field(
        default=0.0, ge=0, le=1, description="Weight for alignment with the person's stated skill preferences."
    )
    handover: float = Field(
        default=0.0,
        ge=0,
        le=1,
        description="Reward for keeping the same people across consecutive phases. 0 solves phases independently.",
    )


class SkillAllocation(BaseModel):
    skill_id: str = Field(description="Identifier of the skill requirement the share fills.")
    fte: float = Field(gt=0, le=1, description="FTE the person gives to this skill, a multiple of 0.2.")


class AssignedMember(BaseModel):
    person_id: str = Field(description="Identifier of the assigned person.")
    fte_allocation: float = Field(
        ge=0,
        le=1,
        description="Fraction of full-time equivalent allocated to the project, i.e. the sum of skill_allocations.",
    )
    skill_allocations: list[SkillAllocation] = Field(
        default=[], description="Breakdown of fte_allocation per skill requirement, in requirement order."
    )
    phase_id: str = Field(description="Identifier of the phase this assignment belongs to.")


class AssignmentResult(BaseModel):
    project_id: str = Field(description="Identifier of the project the assignment was computed for.")
    members: list[AssignedMember] = Field(description="People assigned to the project, with their FTE allocation.")
    score: float = Field(description="Composite score of the assignment.")
    max_score: float = Field(
        description="Theoretical maximum score achievable for this assignment's weights and required FTE."
    )
    coverage: list[PhaseCoverage] = Field(description="FTE and skill coverage of each phase, in phase order.")
    fully_covered: bool = Field(description="Whether every phase is fully staffed and every skill requirement met.")
    start_date: date | None = Field(
        default=None,
        description="Start date the project's schedule was shifted to for this team; None when solved at its planned dates.",
    )
