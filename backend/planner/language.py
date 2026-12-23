"""Structured output contract for the optional Gemini interpreter."""
from typing import Literal

from pydantic import BaseModel, Field


Period = Literal["morning", "afternoon", "evening", "night"]


class Adjustment(BaseModel):
    action: Literal["clarify", "agenda", "progress", "module_progress", "exam_status", "availability", "answer",
                    "recover", "day_off", "move_evening", "move_session", "preferred_start", "revision", "prioritize",
                    "limit", "delete_exam"]
    date: str | None = None
    dates: list[str] | None = None
    weekday: int | None = Field(default=None, ge=0, le=6, strict=True)
    minutes: int | None = Field(default=None, ge=0, le=720, strict=True)
    start: int | None = Field(default=None, ge=0, lt=1440, strict=True)
    source_start: int | None = Field(default=None, ge=0, lt=1440, strict=True)
    target_date: str | None = None
    day_choice: Literal["same", "next", "another"] | None = None
    topic: str | None = Field(default=None, min_length=1, max_length=120)
    kind: Literal["Study", "Revision", "Practice"] | None = None
    period: Period | None = None
    target_period: Period | None = None
    subject_id: str | None = None
    include_manual: bool = False
    question: str | None = None
    answer: str | None = None
