from statistics import mean

from core.config import settings
from core.llm import ollama_client
from schemas.evaluation import EvaluationBreakdown, QuestionEvaluation


class EvaluatorService:
    async def evaluate_answer(
        self,
        *,
        question_id: str,
        question: str,
        answer: str,
    ) -> QuestionEvaluation:
        prompt = f"""
Evaluate this interview answer.

Question: {question}
Answer: {answer[:6000]}

Score using:
- Technical accuracy
- Communication clarity
- Confidence
- Relevance
- Depth

Return strict JSON only:
{{
  "score": 0,
  "breakdown": {{
    "technical_accuracy": 0,
    "communication_clarity": 0,
    "confidence": 0,
    "relevance": 0,
    "depth": 0
  }},
  "strengths": ["..."],
  "weaknesses": ["..."],
  "suggestions": ["..."]
}}
""".strip()

        try:
            data = await ollama_client.generate_json(
                prompt=prompt,
                system="Return valid JSON only.",
                timeout_seconds=settings.ollama_fast_timeout_seconds,
                max_retries=settings.ollama_fast_max_retries,
            )
            breakdown_data = data.get("breakdown", {}) if isinstance(data, dict) else {}

            breakdown = EvaluationBreakdown(
                technical_accuracy=int(breakdown_data.get("technical_accuracy", 0)),
                communication_clarity=int(breakdown_data.get("communication_clarity", 0)),
                confidence=int(breakdown_data.get("confidence", 0)),
                relevance=int(breakdown_data.get("relevance", 0)),
                depth=int(breakdown_data.get("depth", 0)),
            )

            score = float(data.get("score", mean(breakdown.model_dump().values())))
            return QuestionEvaluation(
                question_id=question_id,
                score=max(0, min(100, score)),
                breakdown=breakdown,
                strengths=[str(item) for item in data.get("strengths", [])][:4],
                weaknesses=[str(item) for item in data.get("weaknesses", [])][:4],
                suggestions=[str(item) for item in data.get("suggestions", [])][:5],
            )
        except Exception:
            return self._rule_based_evaluation(question_id=question_id, answer=answer)

    def _rule_based_evaluation(self, *, question_id: str, answer: str) -> QuestionEvaluation:
        words = [word for word in answer.strip().split() if word]
        word_count = len(words)

        if word_count >= 180:
            baseline = 78
        elif word_count >= 110:
            baseline = 70
        elif word_count >= 70:
            baseline = 61
        elif word_count >= 30:
            baseline = 52
        else:
            baseline = 38

        breakdown = EvaluationBreakdown(
            technical_accuracy=baseline,
            communication_clarity=min(100, baseline + 3),
            confidence=max(0, baseline - 4),
            relevance=baseline,
            depth=max(0, baseline - 2),
        )

        return QuestionEvaluation(
            question_id=question_id,
            score=float(mean(breakdown.model_dump().values())),
            breakdown=breakdown,
            strengths=["Response addresses core problem statement."],
            weaknesses=["Add concrete metrics and implementation trade-offs."],
            suggestions=["Use STAR framing and include one measurable impact."],
        )

    def summarize(self, evaluations: list[QuestionEvaluation]) -> dict:
        if not evaluations:
            return {
                "overall_score": 0.0,
                "strengths": [],
                "weaknesses": [],
                "suggestions": [],
            }

        overall = mean(item.score for item in evaluations)

        strengths: list[str] = []
        weaknesses: list[str] = []
        suggestions: list[str] = []

        for item in evaluations:
            strengths.extend(item.strengths)
            weaknesses.extend(item.weaknesses)
            suggestions.extend(item.suggestions)

        return {
            "overall_score": round(overall, 2),
            "strengths": list(dict.fromkeys(strengths))[:6],
            "weaknesses": list(dict.fromkeys(weaknesses))[:6],
            "suggestions": list(dict.fromkeys(suggestions))[:6],
        }


evaluator_service = EvaluatorService()
