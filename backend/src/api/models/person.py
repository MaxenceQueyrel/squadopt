from typing import Annotated, Self

from pydantic import BaseModel, Field, computed_field, model_validator
from optimizer.availability import base_availability_ratio
from optimizer.models import (
    AvailabilityWindow,
    DateRange,
    PersonInput,
    Seniority,
    SkillLevel,
)


class PersonBase(BaseModel):
    name: str
    role: str
    seniority: Seniority
    working_days_per_week: int = Field(default=5, ge=1, le=7)
    manager_id: str | None = (
        None  # Person.id of this person's manager (org reporting line)
    )
    skills: list[SkillLevel] = []
    vacations: list[DateRange] = []
    availability_windows: list[AvailabilityWindow] = []
    preferences: list[str] = []
    growth_targets: list[str] = []
    affinities: dict[
        str, Annotated[float, Field(ge=-5, le=5)]
    ] = {}  # person_id → score
    tags: list[str] = []


class Person(PersonBase):
    id: str
    organization_id: str

    @computed_field
    @property
    def base_capacity(self) -> float:
        return base_availability_ratio(self.to_person_input())

    def to_person_input(
        self, assignments: list[AvailabilityWindow] | None = None
    ) -> PersonInput:
        return PersonInput(
            id=self.id,
            seniority=self.seniority,
            working_days_per_week=self.working_days_per_week,
            skills=self.skills,
            vacations=self.vacations,
            availability_windows=self.availability_windows,
            assignments=assignments or [],
            preferences=self.preferences,
            growth_targets=self.growth_targets,
            affinities=self.affinities,
        )


class PersonCreate(PersonBase):
    @model_validator(mode="after")
    def _check_unique_references(self) -> Self:
        skill_ids = [skill.id for skill in self.skills]
        for skill_id in skill_ids:
            if skill_ids.count(skill_id) > 1:
                raise ValueError(f"Skill '{skill_id}' is listed more than once")
        for tag_id in self.tags:
            if self.tags.count(tag_id) > 1:
                raise ValueError(f"Tag '{tag_id}' is listed more than once")
        return self
