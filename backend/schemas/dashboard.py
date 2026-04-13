from pydantic import BaseModel, Field

from schemas.interview import DifficultyLevel, InterviewMode


class DashboardSessionItem(BaseModel):
    id: str
    role: str
    company: str
    difficulty: DifficultyLevel
    mode: InterviewMode
    status: str
    score: float | None = None


class DashboardStats(BaseModel):
    total_sessions: int = 0
    avg_score: float = 0
    total_practice_minutes: int = 0
    achievements: list[str] = Field(default_factory=list)


class DashboardResponse(BaseModel):
    stats: DashboardStats
    sessions: list[DashboardSessionItem] = Field(default_factory=list)
    weak_areas: list[str] = Field(default_factory=list)
    recommendations: list[str] = Field(default_factory=list)
