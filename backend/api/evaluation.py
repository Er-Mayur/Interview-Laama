from io import BytesIO

from fastapi import APIRouter, Depends
from fastapi.responses import StreamingResponse
from reportlab.lib.pagesizes import letter
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer

from api.deps import get_current_user
from core.timezone import now_ist
from db.database import get_database
from db.models import REPORTS_COLLECTION
from schemas.evaluation import SessionEvaluationResponse
from services.interview_engine import interview_engine_service


router = APIRouter(prefix="/evaluation", tags=["Evaluation"])


@router.get("/sessions/{session_id}", response_model=SessionEvaluationResponse)
async def get_session_evaluation(session_id: str, current_user: dict = Depends(get_current_user)) -> SessionEvaluationResponse:
    return await interview_engine_service.get_session_evaluation(session_id=session_id, user_id=current_user["_id"])


@router.get("/sessions/{session_id}/export")
async def export_session_report(session_id: str, current_user: dict = Depends(get_current_user)) -> StreamingResponse:
    report = await interview_engine_service.get_session_evaluation(session_id=session_id, user_id=current_user["_id"])
    pdf = _build_pdf_report(report)

    db = get_database()
    now = now_ist()
    await db[REPORTS_COLLECTION].update_one(
        {"session_id": session_id, "user_id": current_user["_id"]},
        {
            "$set": {
                "session_id": session_id,
                "user_id": current_user["_id"],
                "overall_score": report.overall_score,
                "updated_at": now,
            },
            "$setOnInsert": {"created_at": now},
        },
        upsert=True,
    )

    filename = f"interview-report-{session_id}.pdf"
    headers = {"Content-Disposition": f"attachment; filename={filename}"}
    return StreamingResponse(pdf, media_type="application/pdf", headers=headers)


def _build_pdf_report(report: SessionEvaluationResponse) -> BytesIO:
    buffer = BytesIO()
    doc = SimpleDocTemplate(buffer, pagesize=letter)
    styles = getSampleStyleSheet()

    content = [
        Paragraph("Interview LLaMA - Interview Report", styles["Title"]),
        Spacer(1, 12),
        Paragraph(f"Session ID: {report.session_id}", styles["BodyText"]),
        Paragraph(f"Overall Score: {report.overall_score}", styles["BodyText"]),
        Spacer(1, 12),
        Paragraph("Strengths", styles["Heading2"]),
    ]

    for item in report.strengths or ["No strengths captured yet."]:
        content.append(Paragraph(f"- {item}", styles["BodyText"]))

    content.extend([Spacer(1, 10), Paragraph("Weaknesses", styles["Heading2"])])
    for item in report.weaknesses or ["No weaknesses captured yet."]:
        content.append(Paragraph(f"- {item}", styles["BodyText"]))

    content.extend([Spacer(1, 10), Paragraph("Suggestions", styles["Heading2"])])
    for item in report.suggestions or ["No suggestions captured yet."]:
        content.append(Paragraph(f"- {item}", styles["BodyText"]))

    content.extend([Spacer(1, 16), Paragraph("Per-question Evaluation", styles["Heading2"])])
    for evaluation in report.question_evaluations:
        content.append(Paragraph(f"Question: {evaluation.question_id}", styles["Heading3"]))
        content.append(Paragraph(f"Score: {evaluation.score}", styles["BodyText"]))
        content.append(
            Paragraph(
                "Breakdown: "
                f"TA {evaluation.breakdown.technical_accuracy}, "
                f"Clarity {evaluation.breakdown.communication_clarity}, "
                f"Confidence {evaluation.breakdown.confidence}, "
                f"Relevance {evaluation.breakdown.relevance}, "
                f"Depth {evaluation.breakdown.depth}",
                styles["BodyText"],
            )
        )
        content.append(Spacer(1, 8))

    doc.build(content)
    buffer.seek(0)
    return buffer
