from datetime import datetime

from pydantic import BaseModel, Field


class EvaluationBreakdown(BaseModel):
    technical_accuracy: int = Field(ge=0, le=100)
    communication_clarity: int = Field(ge=0, le=100)
    confidence: int = Field(ge=0, le=100)
    relevance: int = Field(ge=0, le=100)
    depth: int = Field(ge=0, le=100)


class QuestionEvaluation(BaseModel):
    question_id: str
    score: float = Field(ge=0, le=100)
    breakdown: EvaluationBreakdown
    strengths: list[str] = Field(default_factory=list)
    weaknesses: list[str] = Field(default_factory=list)
    suggestions: list[str] = Field(default_factory=list)


class SessionEvaluationResponse(BaseModel):
    session_id: str
    overall_score: float = Field(ge=0, le=100)
    question_evaluations: list[QuestionEvaluation] = Field(default_factory=list)
    strengths: list[str] = Field(default_factory=list)
    weaknesses: list[str] = Field(default_factory=list)
    suggestions: list[str] = Field(default_factory=list)
    updated_at: datetime
