from __future__ import annotations

import json
import importlib
import os
import re
from time import perf_counter
from typing import Any, Dict, List, Sequence
from uuid import uuid4

from core.config import settings
from core.llm import ollama_client
from core.timezone import now_ist
from schemas.interview import DifficultyLevel, InterviewQuestion, QuestionType
from schemas.resume import ResumeParsedData


def _load_external_generate_question() -> Any | None:
    try:
        module = importlib.import_module("app.services.question_engine")
        candidate = getattr(module, "generate_question", None)
        return candidate if callable(candidate) else None
    except Exception:
        return None


_external_generate_question = _load_external_generate_question()


LOW_JD_QUALITY_WARNING_MESSAGE = (
    "Job description seems brief. Questions may be generic. "
    "Consider uploading a more detailed JD for better relevance."
)
GOOD_JD_QUALITY_MESSAGE = "Job description is detailed and specific."

DEFAULT_RESUME_SECTION_LIMITS = {
    "education": 3,
    "experience": 3,
    "projects": 3,
    "certifications": 3,
}

# Maps frontend difficulty selection to LLM difficulty levels per module
DIFFICULTY_MAP = {
    "Easy":     {"education": "easy",  "experience": "easy",   "projects": "easy",   "certifications": "easy",  "jd_core": "easy",   "jd_scenario": "easy"},
    "Moderate": {"education": "easy",  "experience": "medium", "projects": "medium", "certifications": "easy",  "jd_core": "medium", "jd_scenario": "medium"},
    "Hard":     {"education": "medium","experience": "hard",   "projects": "hard",   "certifications": "medium","jd_core": "hard",   "jd_scenario": "hard"},
}
DEFAULT_DIFFICULTY = "Moderate"

SHORT_STINT_MONTHS = 6
DEFAULT_FOLLOWUP_CAP_PER_TOPIC = 2


def generate_question(
    resume: str,
    job_description: str,
    skill: str | None = None,
    difficulty: str = "medium",
    previous_questions: Sequence[str] | None = None,
) -> str:
    if _external_generate_question is not None:
        return _external_generate_question(
            resume,
            job_description,
            skill=skill,
            difficulty=difficulty,
            previous_questions=list(previous_questions or []),
        )

    # Local deterministic fallback for environments without app.services.question_engine.
    skill_text = _clean_string(skill) or "your most relevant implementation"
    prompt = f"In practical terms, how did you implement {skill_text}, and what trade-off did you make?"
    if previous_questions:
        seen = {q.strip().lower() for q in previous_questions if isinstance(q, str)}
        if prompt.strip().lower() in seen:
            return f"If {skill_text} fails under load, what would break first and how would you mitigate it?"
    return prompt


def _env_int(name: str, default: int) -> int:
    try:
        return int(os.getenv(name, str(default)))
    except Exception:
        return default


def _tokenize(text: str) -> set[str]:
    if not isinstance(text, str):
        return set()
    return {token.lower() for token in re.findall(r"[A-Za-z0-9]+", text) if len(token) > 2}


def _safe_resume_payload(resume_payload: str) -> Dict[str, Any]:
    try:
        parsed = json.loads(resume_payload)
        return parsed if isinstance(parsed, dict) else {}
    except Exception:
        return {}


def _clean_string(value: Any) -> str:
    return value.strip() if isinstance(value, str) else ""


def _flatten_entry_strings(value: Any) -> List[str]:
    if isinstance(value, str):
        text = value.strip()
        return [text] if text else []

    if isinstance(value, Sequence) and not isinstance(value, (str, bytes)):
        collected: List[str] = []
        for item in value:
            collected.extend(_flatten_entry_strings(item))
        return collected

    if isinstance(value, dict):
        collected: List[str] = []
        for item in value.values():
            collected.extend(_flatten_entry_strings(item))
        return collected

    return []


def _ensure_list(value: Any) -> List[Any]:
    if isinstance(value, list):
        return value
    if value is None:
        return []
    return [value]


def _summarize_resume_entry(section: str, entry: Any) -> tuple[str, str]:
    if isinstance(entry, str):
        value = entry.strip()
        return value, value

    if not isinstance(entry, dict):
        return "", ""

    label_candidates: List[str] = []
    if section == "education":
        label_candidates = [
            _clean_string(entry.get("degree")),
            _clean_string(entry.get("institution")),
            _clean_string(entry.get("year")),
        ]
    elif section == "experience":
        label_candidates = [
            _clean_string(entry.get("title")),
            _clean_string(entry.get("role")),
            _clean_string(entry.get("company")),
        ]
    elif section == "projects":
        label_candidates = [
            _clean_string(entry.get("name")),
            _clean_string(entry.get("description")),
        ]
    elif section == "certifications":
        label_candidates = [
            _clean_string(entry.get("name")),
            _clean_string(entry.get("issuer")),
            _clean_string(entry.get("year")),
            _clean_string(entry.get("date")),
        ]

    label = next((value for value in label_candidates if value), "")
    details = " ".join(_flatten_entry_strings(entry))
    return label, details


def _is_tenth_grade_entry(text: str) -> bool:
    lowered = text.lower()
    tenth_patterns = [
        r"\b10th\b",
        r"\bclass\s*10\b",
        r"\bssc\b",
        r"\bsecondary\s+school\b",
        r"\bmatric\b",
    ]
    return any(re.search(pattern, lowered) for pattern in tenth_patterns)


def _education_rank(text: str) -> int:
    lowered = text.lower()
    ranking_rules = [
        (5, ["phd", "doctorate", "doctoral"]),
        (4, ["master", "m.tech", "mtech", "m.s", "msc", "mba", "pgdm"]),
        (3, ["bachelor", "b.tech", "btech", "b.e", "undergraduate", "bca", "bsc", "bcom"]),
        (2, ["diploma", "associate"]),
        (1, ["12th", "higher secondary", "hsc", "intermediate"]),
        (0, ["10th", "ssc", "secondary school", "matric"]),
    ]

    for rank, tokens in ranking_rules:
        if any(token in lowered for token in tokens):
            return rank

    return 2


def _extract_duration_months(text: str) -> int:
    lowered = text.lower()
    total_months = 0

    for value, unit in re.findall(r"(\d+)\s*(years?|yrs?|months?|mos?)", lowered):
        number = int(value)
        if unit.startswith(("year", "yr")):
            total_months += number * 12
        else:
            total_months += number

    if total_months > 0:
        return total_months

    range_match = re.search(
        r"(19\d{2}|20\d{2})\s*(?:-|to|–|—)\s*(present|current|now|19\d{2}|20\d{2})",
        lowered,
    )
    if not range_match:
        return 0

    start_year = int(range_match.group(1))
    end_raw = range_match.group(2)
    end_year = now_ist().year if end_raw in {"present", "current", "now"} else int(end_raw)

    if end_year < start_year:
        return 0

    return max(0, (end_year - start_year) * 12)


def _score_text_against_jd(text: str, jd_tokens: set[str], default: int) -> float:
    baseline = float(max(1, min(10, default)))
    tokens = _tokenize(text)

    if not tokens or not jd_tokens:
        return round(max(3.0, baseline), 1)

    overlap = len(tokens & jd_tokens)
    density = overlap / max(1, min(len(tokens), 12))
    score = (baseline * 0.45) + (density * 10)

    if overlap >= 2:
        score += 1.0

    return round(max(1.0, min(10.0, score)), 1)


def _looks_generic(question: str, anchor_text: str | None = None) -> bool:
    lowered = question.lower().strip()
    if not lowered:
        return True

    if lowered.startswith(("here's", "here is", "question:", "interview question")):
        return True

    if "exactly one interview question" in lowered:
        return True

    if len(lowered) > 280:
        return True

    if len(lowered.split()) < 6:
        return True

    forbidden_openers = (
        "what is ",
        "explain ",
        "define ",
        "tell me about your project",
    )
    if lowered.startswith(forbidden_openers):
        return True

    generic_markers = [
        "tell me about yourself",
        "what are your strengths",
        "what are your weaknesses",
        "why should we hire you",
        "what do you know about our company",
        "tell me about your project",
        "walk me through your project",
        "explain your project",
    ]
    if any(marker in lowered for marker in generic_markers):
        return True

    if anchor_text:
        anchor_tokens = _tokenize(anchor_text)
        if anchor_tokens and not (anchor_tokens & _tokenize(question)):
            return True

    return False


def _sanitize_generated_question(question: str) -> str:
    if not isinstance(question, str):
        return ""

    text = question.strip().replace("\r", "")
    if not text:
        return ""

    if text.startswith("```"):
        text = re.sub(r"^```(?:json|text)?\s*", "", text, flags=re.IGNORECASE)
        text = re.sub(r"\s*```$", "", text).strip()

    # If model wrapped the actual question inside quotes after a preamble, keep quoted body.
    if "\n" in text and '"' in text:
        first = text.find('"')
        last = text.rfind('"')
        if 0 <= first < last:
            quoted = text[first + 1:last].strip()
            if quoted:
                text = quoted

    lead_patterns = [
        r"^(?:here(?:'s| is)?\s+(?:exactly\s+one\s+)?interview\s+question(?:\s+that\s+meets\s+the\s+requirements)?\s*[:\-]\s*)",
        r"^(?:interview\s+question\s*[:\-]\s*)",
        r"^(?:question\s*[:\-]\s*)",
        r"^(?:here(?:'s| is)\s+a\s+question(?:\s+that\s+meets\s+the\s+requirements)?\s*[:\-]\s*)",
    ]

    changed = True
    while changed:
        changed = False
        for pattern in lead_patterns:
            updated = re.sub(pattern, "", text, flags=re.IGNORECASE | re.DOTALL).strip()
            if updated != text:
                text = updated
                changed = True

    text = text.strip().strip("`")

    if len(text) >= 2 and text[0] == text[-1] and text[0] in {'"', "'"}:
        text = text[1:-1].strip()

    text = re.sub(r"\s+", " ", text).strip()
    return text


def _is_early_career_jd(job_description: str) -> bool:
    lowered = (job_description or "").lower()
    patterns = [
        r"\bjunior\b",
        r"\bfresher\b",
        r"\bentry[\s-]*level\b",
        r"\b0\s*[–-]\s*2\s*years?\b",
        r"\binternship\b",
    ]
    return any(re.search(pattern, lowered) for pattern in patterns)


def _build_resume_fallback(section: str, label: str) -> str:
    safe_label = label or section.replace("_", " ")
    if section == "education":
        return f"Your resume mentions {safe_label}. Which concepts from it do you apply in this role today?"
    if section == "experience":
        return f"In your {safe_label} role, what outcome did you drive that is most relevant to this JD?"
    if section == "projects":
        return f"Walk me through {safe_label}, including your design decisions and measurable impact."
    if section == "certifications":
        return f"How have you applied learnings from {safe_label} in practical, role-relevant work?"
    return f"Tell me about the most relevant part of your {safe_label} background for this role."


def _section_instruction(section: str) -> str:
    section_rules = {
        "education": "Ask specifically about the listed qualification and practical application.",
        "experience": "Ask for role-specific impact, ownership, and outcomes.",
        "projects": "Ask for architecture, implementation decisions, and measured results.",
        "certifications": "Ask how the certification knowledge was applied in real work.",
        "jd_core": "Ask directly about a core responsibility or skill from the JD.",
        "jd_scenario": "Ask a realistic, role-specific scenario question tied to the JD.",
    }
    return section_rules.get(section, "Ask a specific interview question tied to the provided context.")


def _ask_question(
    resume: str,
    job_description: str,
    difficulty: str,
    skill_hint: str | None,
    focus_context: str | None,
    section: str,
    previous: List[str],
    fallback: str,
    generation_budget: Dict[str, Any] | None = None,
) -> str:
    if generation_budget:
        max_calls = int(generation_budget.get("max_calls", 0) or 0)
        used_calls = int(generation_budget.get("calls", 0) or 0)
        max_failures = int(generation_budget.get("max_failures", 0) or 0)
        used_failures = int(generation_budget.get("failures", 0) or 0)
        deadline = generation_budget.get("deadline")

        if max_calls >= 0 and used_calls >= max_calls:
            return fallback

        if max_failures >= 0 and used_failures >= max_failures:
            return fallback

        if isinstance(deadline, (int, float)) and perf_counter() >= deadline:
            return fallback

    hints: List[str] = []
    if skill_hint:
        hints.append(skill_hint)
    if focus_context:
        hints.append(f"Candidate context: {focus_context[:280]}")
    hints.append(_section_instruction(section))

    if generation_budget is not None:
        generation_budget["calls"] = int(generation_budget.get("calls", 0) or 0) + 1

    question = generate_question(
        resume,
        job_description,
        skill=" | ".join(hints),
        difficulty=difficulty,
        previous_questions=previous,
    )

    candidate = _sanitize_generated_question(question)
    if not candidate:
        if generation_budget is not None:
            generation_budget["failures"] = int(generation_budget.get("failures", 0) or 0) + 1
        return fallback

    if _looks_generic(candidate, focus_context or skill_hint):
        if generation_budget is not None:
            generation_budget["failures"] = int(generation_budget.get("failures", 0) or 0) + 1
        return fallback

    if generation_budget is not None:
        generation_budget["failures"] = 0

    return candidate


def _normalize_jd_analysis(jd_analysis: Any) -> Dict[str, Any]:
    if not isinstance(jd_analysis, dict):
        jd_analysis = {}

    def _clean_list(values: Any) -> List[str]:
        if not isinstance(values, list):
            return []
        return [str(item).strip() for item in values if isinstance(item, str) and item.strip()]

    role_type = jd_analysis.get("role_type")
    role_type = role_type if role_type in {"technical", "managerial", "hybrid"} else "technical"

    quality = jd_analysis.get("quality_score")
    try:
        quality_score = int(quality)
    except Exception:
        quality_score = 5
    quality_score = max(1, min(10, quality_score))

    warning = bool(jd_analysis.get("warning")) if isinstance(jd_analysis.get("warning"), bool) else quality_score < 5
    message = _clean_string(jd_analysis.get("message"))
    if not message:
        message = LOW_JD_QUALITY_WARNING_MESSAGE if warning else GOOD_JD_QUALITY_MESSAGE

    return {
        "quality_score": quality_score,
        "role_type": role_type,
        "warning": warning,
        "message": message,
        "strengths": _clean_list(jd_analysis.get("strengths")),
        "gaps": _clean_list(jd_analysis.get("gaps")),
        "focus_areas": _clean_list(jd_analysis.get("focus_areas")),
    }


def _build_section_candidates(
    section: str,
    entries: List[Any],
    jd_tokens: set[str],
    jd_quality_score: int,
) -> List[Dict[str, Any]]:
    candidates: List[Dict[str, Any]] = []

    for entry in entries:
        label, details = _summarize_resume_entry(section, entry)
        combined = " ".join(part for part in [label, details] if part).strip()
        if len(combined) < 8:
            continue

        if section == "education" and _is_tenth_grade_entry(combined):
            continue

        relevance = _score_text_against_jd(combined, jd_tokens, jd_quality_score)
        qualification_rank = _education_rank(combined) if section == "education" else 0
        tenure_months = _extract_duration_months(combined) if section == "experience" else 0

        if section == "experience" and tenure_months and tenure_months < SHORT_STINT_MONTHS and relevance < 5:
            continue

        weighted_score = relevance
        if section == "education":
            weighted_score += qualification_rank * 1.2
        elif section == "experience":
            weighted_score += min(2.5, tenure_months / 24)

        candidates.append(
            {
                "label": label or section,
                "combined": combined,
                "relevance": relevance,
                "qualification_rank": qualification_rank,
                "tenure_months": tenure_months,
                "weighted_score": round(weighted_score, 2),
            }
        )

    if section == "education":
        candidates.sort(
            key=lambda item: (item["qualification_rank"], item["relevance"], item["weighted_score"]),
            reverse=True,
        )
    elif section == "experience":
        candidates.sort(
            key=lambda item: (item["relevance"], item["tenure_months"], item["weighted_score"]),
            reverse=True,
        )
    else:
        candidates.sort(key=lambda item: (item["weighted_score"], item["relevance"]), reverse=True)

    return candidates


def _build_resume_module(
    resume: str,
    job_description: str,
    jd_tokens: set[str],
    jd_quality_score: int,
    generation_budget: Dict[str, Any] | None = None,
    section_limits: Dict[str, int] | None = None,
    difficulty: str = "Moderate",
) -> List[Dict[str, Any]]:
    resume_payload = _safe_resume_payload(resume)
    previous: List[str] = []
    questions: List[Dict[str, Any]] = []
    section_order = ["education", "experience", "projects", "certifications"]
    diff_levels = DIFFICULTY_MAP.get(difficulty, DIFFICULTY_MAP[DEFAULT_DIFFICULTY])
    limits = section_limits or DEFAULT_RESUME_SECTION_LIMITS

    for section in section_order:
        entries = _ensure_list(resume_payload.get(section, []))
        if not entries:
            continue

        candidates = _build_section_candidates(section, entries, jd_tokens, jd_quality_score)
        if not candidates:
            continue

        limit = limits.get(section, 1)
        section_difficulty = diff_levels.get(section, "medium")
        for idx, candidate in enumerate(candidates[:limit]):
            label = candidate["label"]
            fallback = _build_resume_fallback(section, label)
            question_text = _ask_question(
                resume,
                job_description,
                difficulty=section_difficulty,
                skill_hint=f"Resume {section}: {label}",
                focus_context=candidate["combined"],
                section=section,
                previous=previous,
                fallback=fallback,
                generation_budget=generation_budget,
            )

            previous.append(question_text)
            questions.append(
                {
                    "id": f"module1-{section}-{idx + 1}",
                    "module": "module_1_resume",
                    "section": section,
                    "question_text": question_text,
                    "source": label,
                    "jd_relevance_score": candidate["relevance"],
                }
            )

    if not questions:
        fallback_question = "Tell me about the most relevant part of your resume for this role."
        questions.append(
            {
                "id": "module1-fallback-1",
                "module": "module_1_resume",
                "section": "summary",
                "question_text": fallback_question,
                "source": "resume_summary",
                "jd_relevance_score": max(4, jd_quality_score),
            }
        )

    return questions


# JD section headers and metadata labels to exclude from chunk extraction
_JD_HEADER_PATTERNS = re.compile(
    r"^(job\s*(title|summary|description|overview|type|id)|experience\s*:|education\s*:|location\s*:|salary\s*:|requirements\s*:|responsibilities\s*:|skills\s*:|qualifications\s*:|key\s*(responsibilities|skills|requirements)|about\s*(the\s*)?(role|position|company|us)|good\s*to\s*have|nice\s*to\s*have|tools\s*(&|and)\s*technologies|certification|benefits|why\s*join|our\s*culture)",
    re.IGNORECASE,
)


def _extract_jd_focus_chunks(job_description: str) -> List[str]:
    """Extract meaningful focus topics from JD text.

    Filters out:
      - Windows carriage returns (\r)
      - Section header / metadata lines (Job Title:, Experience:, etc.)
      - Lines shorter than 6 words
      - Bullet/label lines that start with known header keywords
    Returns substantive requirement sentences only, capped at 12.
    """
    if not isinstance(job_description, str) or not job_description.strip():
        return []

    # Normalise Windows line endings
    normalized = job_description.replace("\r\n", "\n").replace("\r", "\n")

    raw_chunks = re.split(r"[\n]+", normalized)
    cleaned: List[str] = []
    seen: set[str] = set()

    for chunk in raw_chunks:
        # Strip bullet characters, leading/trailing punctuation and whitespace
        text = re.sub(r"^[•\-\*\u2022\s]+", "", chunk).strip().rstrip(".,:;")

        # Too short to be meaningful (fewer than 6 words)
        if len(text.split()) < 6:
            continue

        # Skip section-header / metadata lines
        if _JD_HEADER_PATTERNS.match(text):
            continue

        # Skip lines that look like "Label: value" metadata (e.g. "Job Title: Foo")
        colon_idx = text.find(":")
        if 0 < colon_idx < 30 and len(text[:colon_idx].split()) <= 3:
            continue

        key = text.lower()
        if key in seen:
            continue
        seen.add(key)
        cleaned.append(text)

    return cleaned[:12]


def _build_jd_fallback(role_type: str, chunk: str, *, scenario: bool) -> str:
    normalized_chunk = chunk or "this role's key responsibilities"

    if scenario:
        if role_type == "managerial":
            return f"Imagine your team is struggling with {normalized_chunk}. How would you lead them to a clear outcome?"
        return f"Describe how you would handle a real project scenario centered on {normalized_chunk}."

    if role_type == "managerial":
        return f"Share a leadership example where you delivered results related to {normalized_chunk}."

    return f"How does your past work demonstrate hands-on capability in {normalized_chunk}?"


def _derive_jd_question_counts(module_1_count: int, role_type: str) -> tuple[int, int]:
    baseline_resume = max(3, module_1_count)
    total_jd_questions = int(round((baseline_resume / 35.0) * 65.0))
    total_jd_questions = max(4, min(8, total_jd_questions))

    if role_type == "technical":
        core_ratio = 0.6
    elif role_type == "managerial":
        core_ratio = 0.45
    else:
        core_ratio = 0.5

    core_count = int(round(total_jd_questions * core_ratio))
    core_count = max(2, min(total_jd_questions - 2, core_count))
    scenario_count = max(2, total_jd_questions - core_count)

    return core_count, scenario_count


def _build_jd_modules(
    resume: str,
    job_description: str,
    role_type: str,
    jd_tokens: set[str],
    jd_analysis: Dict[str, Any],
    jd_quality_score: int,
    module_1_count: int,
    generation_budget: Dict[str, Any] | None = None,
    difficulty: str = "Moderate",
    core_count_override: int | None = None,
    scenario_count_override: int | None = None,
) -> tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    # Normalise Windows line endings in the JD before any use
    clean_jd = job_description.replace("\r\n", "\n").replace("\r", "") if isinstance(job_description, str) else job_description

    focus_chunks = [c for c in (jd_analysis.get("focus_areas") or []) if isinstance(c, str) and c.strip()]
    fallback_chunks = _extract_jd_focus_chunks(clean_jd)

    # Merge: good focus_areas first, then filtered fallback chunks not already present
    focus_set = {c.lower().strip() for c in focus_chunks}
    extra_chunks = [c for c in fallback_chunks if c.lower().strip() not in focus_set]
    chunks = focus_chunks + extra_chunks

    if not chunks:
        chunks = ["the primary technical responsibilities listed in the job description"]

    questions_core: List[Dict[str, Any]] = []
    questions_scenario: List[Dict[str, Any]] = []
    previous: List[str] = []
    early_career = _is_early_career_jd(clean_jd)
    early_career_hint = (
        "Target candidate level is entry-level (0-2 years). Ask practical implementation and debugging questions "
        "appropriate for a junior developer. Avoid senior-scale architecture framing."
        if early_career
        else ""
    )

    diff_levels = DIFFICULTY_MAP.get(difficulty, DIFFICULTY_MAP[DEFAULT_DIFFICULTY])
    if core_count_override is not None and scenario_count_override is not None:
        core_count = core_count_override
        scenario_count = scenario_count_override
    else:
        core_count, scenario_count = _derive_jd_question_counts(module_1_count, role_type)

    # Prefer cycling within the GOOD focus_areas instead of spilling into raw JD text
    # Building separate pools: primary (focus_areas) and extended (fallback)
    primary_pool = focus_chunks if focus_chunks else chunks
    extended_pool = chunks  # includes everything

    def _pick_chunk(index: int, use_extended: bool = False) -> str:
        pool = extended_pool if use_extended else primary_pool
        # cycle within pool
        return pool[index % len(pool)]

    for idx in range(core_count):
        chunk = _pick_chunk(idx, use_extended=(idx >= len(primary_pool)))
        is_behavioral = role_type in {"managerial", "hybrid"} and idx % 2 == 1
        section = "jd_behavioral" if is_behavioral else "jd_technical"
        section_difficulty = diff_levels.get("jd_core", "medium")

        question_text = _ask_question(
            resume,
            clean_jd,
            difficulty=section_difficulty,
            skill_hint=f"{early_career_hint} JD core: {chunk}".strip(),
            focus_context=chunk,
            section="jd_core",
            previous=previous,
            fallback=_build_jd_fallback(role_type, chunk, scenario=False),
            generation_budget=generation_budget,
        )

        previous.append(question_text)
        questions_core.append(
            {
                "id": f"module2-{section}-{idx + 1}",
                "module": "module_2_jd_core",
                "section": section,
                "question_text": question_text,
                "source": chunk,
                "jd_relevance_score": _score_text_against_jd(chunk, jd_tokens, jd_quality_score),
            }
        )

    for idx in range(scenario_count):
        chunk = _pick_chunk(core_count + idx, use_extended=(core_count + idx >= len(primary_pool)))
        section_difficulty = diff_levels.get("jd_scenario", "medium")
        question_text = _ask_question(
            resume,
            clean_jd,
            difficulty=section_difficulty,
            skill_hint=f"{early_career_hint} JD scenario: {chunk}".strip(),
            focus_context=chunk,
            section="jd_scenario",
            previous=previous,
            fallback=_build_jd_fallback(role_type, chunk, scenario=True),
            generation_budget=generation_budget,
        )

        previous.append(question_text)
        questions_scenario.append(
            {
                "id": f"module3-jd_scenario-{idx + 1}",
                "module": "module_3_jd_scenario",
                "section": "jd_scenario",
                "question_text": question_text,
                "source": chunk,
                "jd_relevance_score": _score_text_against_jd(chunk, jd_tokens, jd_quality_score + 1),
            }
        )

    return questions_core, questions_scenario


def generate_question_bank(
    resume: str,
    job_description: str,
    role_type: str = "technical",
    jd_quality_score: int = 5,
    jd_analysis: Dict[str, Any] | None = None,
    difficulty: str = "Moderate",
    target_questions: int | None = None,
    company: str = "",
) -> dict:
    normalized_role = role_type if role_type in {"technical", "managerial", "hybrid"} else "technical"
    normalized_difficulty = difficulty if difficulty in DIFFICULTY_MAP else DEFAULT_DIFFICULTY
    # Normalise Windows line endings once, at the entry point, so all downstream calls are clean
    job_description = job_description.replace("\r\n", "\n").replace("\r", "") if isinstance(job_description, str) else job_description
    try:
        normalized_quality = int(jd_quality_score)
    except Exception:
        normalized_quality = 5
    normalized_quality = max(1, min(10, normalized_quality))
    jd_tokens = _tokenize(job_description)
    normalized_analysis = _normalize_jd_analysis(jd_analysis)

    # ── Compute per-module question targets from duration-driven total ──────────
    if target_questions and target_questions >= 3:
        tq = min(12, max(3, int(target_questions)))
        # 35% resume module, 65% JD modules
        m1_target = max(1, round(tq * 0.35))
        m2m3_target = tq - m1_target
        # 60/40 core/scenario split within JD modules
        m2_target = max(1, round(m2m3_target * 0.6))
        m3_target = max(1, m2m3_target - m2_target)
        # Recompute per-section limits so module 1 doesn't over-generate
        per_section = max(1, round(m1_target / 3))
        section_limits = {
            "education": per_section,
            "experience": per_section,
            "projects": per_section,
            "certifications": max(1, per_section - 1),
        }
    else:
        m1_target = None
        m2_target = None
        m3_target = None
        section_limits = None

    # Scale LLM budget proportionally to expected question count
    effective_tq = target_questions or 5
    max_llm_calls = max(effective_tq + 2, _env_int("QUESTION_BANK_MAX_LLM_CALLS", 3))
    max_runtime = max(effective_tq * 6, _env_int("QUESTION_BANK_MAX_RUNTIME_SECONDS", 35))

    generation_budget = {
        "calls": 0,
        "failures": 0,
        "max_calls": max_llm_calls,
        "max_failures": max(1, _env_int("QUESTION_BANK_MAX_CONSECUTIVE_LLM_FAILURES", 1)),
        "deadline": perf_counter() + max(5, max_runtime),
    }

    module_1 = _build_resume_module(
        resume,
        job_description,
        jd_tokens,
        normalized_quality,
        generation_budget=generation_budget,
        section_limits=section_limits,
        difficulty=normalized_difficulty,
    )
    module_2, module_3 = _build_jd_modules(
        resume,
        job_description,
        normalized_role,
        jd_tokens,
        normalized_analysis,
        normalized_quality,
        module_1_count=len(module_1),
        generation_budget=generation_budget,
        difficulty=normalized_difficulty,
        core_count_override=m2_target,
        scenario_count_override=m3_target,
    )

    opener = {
        "id": "opener-introduction",
        "module": "opener",
        "section": "introduction",
        "question_text": "Tell me about yourself",
        "source": "fixed",
        "jd_relevance_score": 10,
    }

    return {
        "opener": opener,
        "module_1_resume": module_1,
        "module_2_jd_core": module_2,
        "module_3_jd_scenario": module_3,
        "metadata": {
            "role_type": normalized_role,
            "jd_quality_score": normalized_quality,
            "total_questions": len(module_1) + len(module_2) + len(module_3),
            "target_questions": effective_tq,
            "difficulty": normalized_difficulty,
            "jd_analysis": normalized_analysis,
            "followup_cap_per_topic": DEFAULT_FOLLOWUP_CAP_PER_TOPIC,
            "module_split": {
                "resume_percent": 35,
                "jd_percent": 65,
            },
        },
    }


class QuestionGeneratorService:
    _FLOW_TYPES: tuple[QuestionType, ...] = (
        QuestionType.project,
        QuestionType.technical,
        QuestionType.technical,
        QuestionType.technical,
        QuestionType.company_specific,
    )
    _DIVERSITY_PREFIXES: tuple[str, ...] = (
        "how did you",
        "why did you choose",
        "what happens if",
        "if this fails",
        "where did this break",
        "what would break if",
        "how would you improve",
        "what would you change",
    )
    _CROSS_CONTEXT_MARKERS: tuple[str, ...] = (
        "if this fails",
        "what would break if",
        "what would you change",
        "how would you improve",
    )

    def _starter_key(self, text: str) -> str:
        lowered = text.lower().strip()
        for prefix in self._DIVERSITY_PREFIXES:
            if lowered.startswith(prefix):
                return prefix
        return " ".join(lowered.split()[:2])

    def _is_forbidden_generic(self, text: str) -> bool:
        lowered = text.lower().strip()
        if not lowered:
            return True

        forbidden_openers = (
            "what is ",
            "explain ",
            "define ",
            "tell me about your project",
        )
        if lowered.startswith(forbidden_openers):
            return True

        if lowered in {"n/a", "none", "question", "sample question"}:
            return True

        if lowered.count("?") > 1:
            return True

        if len(lowered.split()) < 8:
            return True

        return _looks_generic(lowered)

    def _normalize_question_type(self, raw_type: str, index: int) -> QuestionType:
        mapping = {
            "project": QuestionType.project,
            "technical": QuestionType.technical,
            "behavioral": QuestionType.behavioral,
            "company_specific": QuestionType.company_specific,
            "company": QuestionType.company_specific,
        }
        normalized = mapping.get(raw_type.strip().lower())
        if normalized is not None:
            return normalized
        return self._FLOW_TYPES[index % len(self._FLOW_TYPES)]

    def _build_anchor_tokens(
        self,
        resume_data: ResumeParsedData,
        job_description: str,
    ) -> set[str]:
        anchors: set[str] = set()

        for project in resume_data.projects[:4]:
            anchors |= _tokenize(project.name or "")
            anchors |= _tokenize(project.description or "")
            for item in project.tech_stack[:8]:
                anchors |= _tokenize(item)
            for item in project.responsibilities[:6]:
                anchors |= _tokenize(item)

        for skill in resume_data.flattened_skills()[:18]:
            anchors |= _tokenize(skill)

        for chunk in _extract_jd_focus_chunks(job_description)[:8]:
            anchors |= _tokenize(chunk)

        return anchors

    def _extract_jd_skill_topics(self, job_description: str) -> list[str]:
        if not isinstance(job_description, str) or not job_description.strip():
            return []

        normalized = job_description.replace("\r\n", "\n").replace("\r", "\n")
        headers = {
            "backend",
            "frontend",
            "database",
            "ai/ml",
            "tools & technologies",
            "tools and technologies",
            "required skills",
            "good to have",
            "education",
            "job summary",
            "key responsibilities",
            "responsibilities"
        }

        topics: list[str] = []
        seen: set[str] = set()
        for raw_line in normalized.split("\n"):
            line = re.sub(r"^[•\-*\u2022\s]+", "", raw_line).strip().rstrip(".,:;")
            if not line:
                continue

            lowered = line.lower().strip()
            if lowered in headers or lowered.endswith(":"):
                continue

            if lowered.startswith((
                "job title",
                "experience",
                "we are looking",
                "internship or academic",
                "bachelor",
            )):
                continue

            word_count = len(line.split())
            if word_count < 2 or word_count > 14:
                continue

            key = lowered
            if key in seen:
                continue
            seen.add(key)
            topics.append(line)

        return topics[:16]

    def _pick_topic(self, topics: list[str], fallback: str, index: int) -> str:
        if topics:
            return topics[index % len(topics)]
        return fallback

    def _pick_resume_skill(self, resume_data: ResumeParsedData) -> str:
        for skill in resume_data.flattened_skills():
            text = _clean_string(skill)
            if text:
                return text
        return ""

    def _pick_experience_context(self, resume_data: ResumeParsedData) -> tuple[str, str]:
        for entry in resume_data.experience:
            title = _clean_string(entry.title)
            company = _clean_string(entry.company)
            tools = [_clean_string(tool) for tool in entry.tools_used if _clean_string(tool)]

            if title and company:
                label = f"{title} at {company}"
            else:
                label = title or company

            if not label:
                continue

            tool_hint = tools[0] if tools else ""
            return label, tool_hint

        return "", ""

    def _pick_certification_context(self, resume_data: ResumeParsedData) -> tuple[str, str]:
        for cert in resume_data.certifications:
            name = _clean_string(cert.name)
            organization = _clean_string(cert.organization)

            if name and organization:
                return f"{name} by {organization}", name
            if name:
                return name, name

        return "", ""

    def _is_specific_to_context(self, text: str, anchors: set[str]) -> bool:
        if not anchors:
            return True
        return bool(_tokenize(text) & anchors)

    def _valid_question(
        self,
        text: str,
        anchors: set[str],
        seen_text: set[str],
        used_starters: dict[str, int],
    ) -> bool:
        if self._is_forbidden_generic(text):
            return False

        sanitized = _sanitize_generated_question(text)
        if not sanitized:
            return False

        lowered = sanitized.lower().strip()
        if lowered in seen_text:
            return False

        if not self._is_specific_to_context(sanitized, anchors):
            return False

        starter = self._starter_key(sanitized)
        if used_starters.get(starter, 0) >= 2:
            return False

        return True

    def _build_generation_prompt(
        self,
        *,
        role: str,
        company: str,
        mode: str,
        difficulty: DifficultyLevel,
        resume_data: ResumeParsedData,
        job_description: str,
        last_questions: list[str],
        count: int,
    ) -> str:
        projects_payload = [
            {
                "name": project.name or "",
                "description": project.description or "",
                "tech_stack": project.tech_stack[:10],
                "responsibilities": project.responsibilities[:8],
            }
            for project in resume_data.projects[:4]
        ]

        skills_payload = resume_data.flattened_skills()[:18]

        return f"""
You are an AI interviewer simulating a real human interviewer at {company}.

Role: {role}
Interview mode: {mode}
Difficulty: {difficulty.value}

Candidate skills:
{json.dumps(skills_payload, ensure_ascii=True)}

Candidate projects (ground every question in these details):
{json.dumps(projects_payload, ensure_ascii=True)}

Job description:
{job_description[:2200]}

Previously asked questions (do not repeat):
{json.dumps(last_questions[-20:], ensure_ascii=True)}

STRICT REQUIREMENTS:
1) Forbidden openers: "What is...", "Explain...", "Define...", "Tell me about your project".
2) Every question must reference concrete implementation, behavior, trade-off, failure mode, edge case, or scaling concern.
3) Focus on real-world debugging, outages, bottlenecks, resilience, and design decisions.
4) Use varied starts; do not repeat one pattern for all questions.
5) Include at least one cross-context question using one of: "if this fails", "what would you change", "how would you improve", "what would break if".
6) Difficulty flow by position:
    - Q1: ask exactly "Tell me about yourself"
    - Q2: implementation medium
    - Q3: technical depth medium
    - Q4: edge/failure hard
    - Q5+: system/company thinking hard
7) Each question must be one line only, concise, 1-2 lines maximum.
8) If present in the resume, include at least one question on candidate skills, one on work experience, and one on certifications.

Return STRICT JSON only:
{{
  "questions": [
    {{"question_type": "project | technical | behavioral | company_specific", "text": "..."}}
  ]
}}

Generate exactly {count} questions.
""".strip()

    def _fallback_question(
        self,
        *,
        index: int,
        role: str,
        company: str,
        resume_data: ResumeParsedData,
        job_description: str,
    ) -> str:
        project = resume_data.projects[index % max(1, len(resume_data.projects))] if resume_data.projects else None
        jd_chunks = _extract_jd_focus_chunks(job_description)
        jd_focus = jd_chunks[index % len(jd_chunks)] if jd_chunks else "core job responsibilities"

        project_name = (project.name if project and project.name else "your recent project").strip()
        project_desc = (project.description if project and project.description else "").strip()
        tech = project.tech_stack[0] if project and project.tech_stack else "your chosen stack"

        templates = [
            f"In {project_name}, what concrete user or business problem were you solving, and which component did you personally implement end-to-end?",
            f"While building {project_name}, why did you choose {tech} for that implementation path, and what trade-off did you accept?",
            f"Where did {project_name} become difficult to debug or optimize, and how did you isolate the root cause under time pressure?",
            f"If this fails in {project_name} during peak load, what would break first and how would you contain impact before a full fix?",
            f"Given {company}'s focus on {jd_focus}, what would you change in {project_name} to improve reliability, performance, or maintainability?",
        ]

        if project_desc and index == 0:
            templates[0] = f"In {project_name}, described as {project_desc[:90]}, what non-obvious implementation decision had the biggest impact and why?"

        return templates[index % len(templates)]

    def _ensure_required_mix(
        self,
        questions: list[InterviewQuestion],
        *,
        role: str,
        company: str,
        resume_data: ResumeParsedData,
        job_description: str,
        difficulty: DifficultyLevel,
    ) -> None:
        if not questions:
            return

        jd_focus = _extract_jd_focus_chunks(job_description)
        jd_skills = self._extract_jd_skill_topics(job_description)
        combined_topics = jd_focus + [topic for topic in jd_skills if topic.lower() not in {item.lower() for item in jd_focus}]
        resume_skill = self._pick_resume_skill(resume_data)
        experience_label, experience_tool = self._pick_experience_context(resume_data)
        certification_label, certification_topic = self._pick_certification_context(resume_data)
        company_text = (company or "this role").strip()

        primary_project = resume_data.projects[0] if resume_data.projects else None
        project_name = (primary_project.name if primary_project and primary_project.name else "your recent project").strip()

        # Slot 1: mandatory introduction opener
        if len(questions) >= 1:
            questions[0] = InterviewQuestion(
                question_id=str(uuid4()),
                question_type=QuestionType.behavioral,
                text="Tell me about yourself",
                difficulty=difficulty,
            )

        # Slot 2: JD implementation (medium)
        if len(questions) >= 2:
            topic = self._pick_topic(combined_topics, "building backend APIs with Python", 0)
            text = (
                f"The JD highlights {topic}; when implementing this in a Python full-stack app, "
                f"which design decision would you prioritize first and why?"
            )
            questions[1] = InterviewQuestion(
                question_id=str(uuid4()),
                question_type=QuestionType.technical,
                text=_sanitize_generated_question(text),
                difficulty=difficulty,
            )

        # Slot 3: general technical depth (medium)
        if len(questions) >= 3:
            if resume_skill:
                text = (
                    f"You list {resume_skill} in your resume; where does integration usually break in a real stack, "
                    f"and how would you debug it systematically?"
                )
            else:
                topic = self._pick_topic(jd_skills, "REST APIs and authentication", 1)
                text = (
                    f"For {topic}, where does integration usually break between frontend, API, and database layers, "
                    f"and how would you debug it systematically?"
                )
            questions[2] = InterviewQuestion(
                question_id=str(uuid4()),
                question_type=QuestionType.technical,
                text=_sanitize_generated_question(text),
                difficulty=difficulty,
            )

        # Slot 4: edge case / failure handling (hard)
        if len(questions) >= 4:
            if experience_label:
                failure_scope = experience_tool or experience_label
                text = (
                    f"If this fails in production for {failure_scope}, what would break first, "
                    f"and what immediate mitigation would you apply before a full fix?"
                )
            else:
                topic = self._pick_topic(combined_topics, "high traffic and latency spikes", 2)
                text = (
                    f"If this fails for {topic} during peak usage, what would break first across services, "
                    f"and what immediate mitigation would you apply before a full fix?"
                )
            questions[3] = InterviewQuestion(
                question_id=str(uuid4()),
                question_type=QuestionType.technical,
                text=_sanitize_generated_question(text),
                difficulty=difficulty,
            )

        # Slot 5+: certifications when available, otherwise company/system thinking (hard)
        if len(questions) >= 5:
            if certification_label:
                cert_topic = certification_topic or "that certification"
                text = (
                    f"Your resume includes {certification_label}; where would you apply that {cert_topic} learning first in "
                    f"{company_text}, and how would you measure impact?"
                )
            else:
                topic = self._pick_topic(combined_topics, "reliability and scalability", 3)
                text = (
                    f"At {company_text}, to support {topic} at scale, what would you change first in {project_name} "
                    f"to improve reliability, observability, and maintainability?"
                )
            questions[4] = InterviewQuestion(
                question_id=str(uuid4()),
                question_type=QuestionType.company_specific,
                text=_sanitize_generated_question(text),
                difficulty=difficulty,
            )

    def _ensure_cross_context_question(
        self,
        questions: list[InterviewQuestion],
        role: str,
        company: str,
        resume_data: ResumeParsedData,
        job_description: str,
        difficulty: DifficultyLevel,
    ) -> None:
        if not questions:
            return

        has_cross_context = any(
            marker in question.text.lower() for marker in self._CROSS_CONTEXT_MARKERS for question in questions
        )
        if has_cross_context:
            return

        replacement = self._fallback_question(
            index=max(3, len(questions) - 1),
            role=role,
            company=company,
            resume_data=resume_data,
            job_description=job_description,
        )
        if "if this fails" not in replacement.lower() and "what would" not in replacement.lower():
            replacement = f"If this fails in production for {company}, what would you change first in your design and why?"

        questions[-1] = InterviewQuestion(
            question_id=str(uuid4()),
            question_type=QuestionType.company_specific,
            text=_sanitize_generated_question(replacement),
            difficulty=difficulty,
        )

    async def generate_questions(
        self,
        *,
        role: str,
        company: str,
        difficulty: DifficultyLevel,
        mode: str,
        resume_data: ResumeParsedData,
        job_description: str,
        last_questions: list[str] | None = None,
        count: int = 5,
    ) -> list[InterviewQuestion]:
        total = max(1, min(12, int(count or 5)))
        previous = [q.strip() for q in (last_questions or []) if isinstance(q, str) and q.strip()]
        anchors = self._build_anchor_tokens(resume_data, job_description)

        prompt = self._build_generation_prompt(
            role=role,
            company=company,
            mode=mode,
            difficulty=difficulty,
            resume_data=resume_data,
            job_description=job_description,
            last_questions=previous,
            count=total,
        )

        raw_questions: list[dict[str, Any]] = []
        try:
            generated = await ollama_client.generate_json(
                prompt=prompt,
                system="Return valid JSON only.",
                timeout_seconds=settings.ollama_fast_timeout_seconds,
                max_retries=settings.ollama_fast_max_retries,
            )
            candidates = generated.get("questions", []) if isinstance(generated, dict) else []
            if isinstance(candidates, list):
                raw_questions = [item for item in candidates if isinstance(item, dict)]
        except Exception:
            raw_questions = []

        built: list[InterviewQuestion] = []
        seen_text = {q.lower() for q in previous}
        used_starters: dict[str, int] = {}

        for item in raw_questions:
            if len(built) >= total:
                break

            text = _sanitize_generated_question(str(item.get("text") or ""))
            if not self._valid_question(text, anchors, seen_text, used_starters):
                continue

            qtype = self._normalize_question_type(str(item.get("question_type") or ""), len(built))
            starter = self._starter_key(text)
            used_starters[starter] = used_starters.get(starter, 0) + 1
            seen_text.add(text.lower())

            built.append(
                InterviewQuestion(
                    question_id=str(uuid4()),
                    question_type=qtype,
                    text=text,
                    difficulty=difficulty,
                )
            )

        while len(built) < total:
            idx = len(built)
            fallback_text = _sanitize_generated_question(
                self._fallback_question(
                    index=idx,
                    role=role,
                    company=company,
                    resume_data=resume_data,
                    job_description=job_description,
                )
            )

            if fallback_text.lower() in seen_text:
                fallback_text = _sanitize_generated_question(
                    self._fallback_question(
                        index=idx + 5,
                        role=role,
                        company=company,
                        resume_data=resume_data,
                        job_description=job_description,
                    )
                )

            starter = self._starter_key(fallback_text)
            used_starters[starter] = used_starters.get(starter, 0) + 1
            seen_text.add(fallback_text.lower())

            built.append(
                InterviewQuestion(
                    question_id=str(uuid4()),
                    question_type=self._FLOW_TYPES[idx % len(self._FLOW_TYPES)],
                    text=fallback_text,
                    difficulty=difficulty,
                )
            )

        self._ensure_required_mix(
            questions=built,
            role=role,
            company=company,
            resume_data=resume_data,
            job_description=job_description,
            difficulty=difficulty,
        )

        self._ensure_cross_context_question(
            questions=built,
            role=role,
            company=company,
            resume_data=resume_data,
            job_description=job_description,
            difficulty=difficulty,
        )

        return built[:total]

    async def generate_follow_up(
        self,
        *,
        company: str | None = None,
        previous_question: str,
        candidate_answer: str,
        difficulty: DifficultyLevel,
    ) -> InterviewQuestion:
        prompt = f"""
You are a real human interviewer.

Previous question:
{previous_question}

Candidate answer:
{candidate_answer}

Generate one sharp follow-up question that tests depth, trade-offs, failure reasoning, or debugging details.
Do not use generic openers like "What is", "Explain", or "Define".
Keep it to one line only.

Return strict JSON only:
{{"question": "..."}}
""".strip()

        text = ""
        try:
            payload = await ollama_client.generate_json(
                prompt=prompt,
                system="Return valid JSON only.",
                timeout_seconds=settings.ollama_fast_timeout_seconds,
                max_retries=settings.ollama_fast_max_retries,
            )
            text = _sanitize_generated_question(str(payload.get("question") or payload.get("text") or ""))
        except Exception:
            text = ""

        if self._is_forbidden_generic(text):
            answer_len = len(candidate_answer.split())
            if answer_len < 20:
                text = "Can you ground that in a concrete implementation detail and explain the trade-off you accepted?"
            else:
                company_text = (company or "this role").strip()
                text = f"If this approach fails in production at {company_text}, what would you change first and why?"

        return InterviewQuestion(
            question_id=str(uuid4()),
            question_type=QuestionType.follow_up,
            text=_sanitize_generated_question(text),
            difficulty=difficulty,
        )


question_generator_service = QuestionGeneratorService()
