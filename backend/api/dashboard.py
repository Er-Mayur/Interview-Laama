from collections import Counter
from statistics import mean

from fastapi import APIRouter, Depends

from api.deps import get_current_user
from db.database import get_database
from db.models import EVALUATIONS_COLLECTION
from schemas.dashboard import DashboardResponse, DashboardSessionItem, DashboardStats
from services.interview_engine import interview_engine_service


router = APIRouter(prefix="/dashboard", tags=["Dashboard"])


@router.get("/overview", response_model=DashboardResponse)
async def dashboard_overview(current_user: dict = Depends(get_current_user)) -> DashboardResponse:
    sessions = await interview_engine_service.list_user_sessions(user_id=current_user["_id"], limit=50)

    scores = [float(item["score"]) for item in sessions if item.get("score") is not None]
    total_practice_minutes = sum(int(item.get("duration_minutes", 0)) for item in sessions)

    achievements: list[str] = []
    completed_sessions = [item for item in sessions if item.get("status") == "Completed"]
    if len(completed_sessions) >= 3:
        achievements.append("Consistency Streak: Completed 3+ sessions")
    if scores and mean(scores) >= 80:
        achievements.append("High Performer: Maintained 80+ average score")
    if total_practice_minutes >= 120:
        achievements.append("Focused Learner: Practiced 120+ minutes")

    stats = DashboardStats(
        total_sessions=len(sessions),
        avg_score=round(mean(scores), 2) if scores else 0,
        total_practice_minutes=total_practice_minutes,
        achievements=achievements,
    )

    session_items = [
        DashboardSessionItem(
            id=item["_id"],
            role=item["role"],
            company=item["company"],
            difficulty=item["difficulty"],
            mode=item["mode"],
            status=item["status"],
            score=item.get("score"),
        )
        for item in sessions[:10]
    ]

    db = get_database()
    evaluations = await db[EVALUATIONS_COLLECTION].find({"user_id": current_user["_id"]}).to_list(length=100)

    weakness_counter: Counter[str] = Counter()
    suggestion_counter: Counter[str] = Counter()

    for evaluation in evaluations:
        weakness_counter.update([str(item) for item in evaluation.get("weaknesses", [])])
        suggestion_counter.update([str(item) for item in evaluation.get("suggestions", [])])

    weak_areas = [item for item, _ in weakness_counter.most_common(5)]
    recommendations = [item for item, _ in suggestion_counter.most_common(5)]

    if not recommendations:
        if stats.avg_score < 60:
            recommendations = ["Revise DSA fundamentals and practice timed coding drills."]
        elif stats.avg_score < 75:
            recommendations = ["Use STAR method for behavioral answers and improve pacing."]
        else:
            recommendations = ["Push for advanced system design and trade-off discussions."]

    return DashboardResponse(
        stats=stats,
        sessions=session_items,
        weak_areas=weak_areas,
        recommendations=recommendations,
    )
