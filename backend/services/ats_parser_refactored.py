import asyncio
import json
import re
from typing import Any, Dict, List, Optional, Protocol
from urllib.parse import urlparse

# =========================
# CONSTANTS
# =========================

EMAIL_REGEX = re.compile(r"[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-z]{2,}", re.IGNORECASE)
PHONE_REGEX = re.compile(r"\+?\d{10,13}")
URL_REGEX = re.compile(r"(https?://[^\s]+|www\.[^\s]+)", re.IGNORECASE)

ACTION_WORDS = (
    "built",
    "developed",
    "implemented",
    "created",
    "designed",
    "worked on",
)

SKILLS = {
    "python",
    "java",
    "javascript",
    "typescript",
    "sql",
    "html",
    "css",
    "react",
    "angular",
    "vue",
    "node",
    "fastapi",
    "django",
    "flask",
    "mongodb",
    "postgresql",
    "mysql",
    "firebase",
    "docker",
    "aws",
    "gcp",
    "llm",
    "rag",
    "machine learning",
    "deep learning",
}

SECTION_ALIASES = {
    "projects": {
        "projects",
        "project",
        "project experience",
        "academic projects",
        "personal projects",
        "key projects",
        "portfolio projects",
    },
    "skills": {"skills", "technical skills", "core competencies", "technologies"},
    "experience": {"experience", "work experience", "professional experience", "internship"},
    "education": {"education", "academics", "academic background"},
}

# =========================
# UTIL
# =========================


def clean(text: str) -> str:
    return re.sub(r"\s+", " ", text or "").strip()



def normalize_url(url: str) -> str:
    value = (url or "").strip().strip(".,;|>")
    value = value.lstrip("<(")
    if not value:
        return ""
    if value.lower().startswith("www."):
        return "https://" + value
    return value



def dedupe(values: List[str]) -> List[str]:
    out: List[str] = []
    seen = set()
    for item in values:
        key = clean(item).casefold()
        if not key or key in seen:
            continue
        seen.add(key)
        out.append(clean(item))
    return out



def extract_urls(text: str) -> List[str]:
    return dedupe([normalize_url(url) for url in URL_REGEX.findall(text or "") if normalize_url(url)])



def is_github_repo(url: str) -> bool:
    parsed = urlparse(normalize_url(url))
    if "github.com" not in parsed.netloc.lower():
        return False
    segments = [s for s in parsed.path.split("/") if s]
    return len(segments) >= 2



def is_github_profile(url: str) -> bool:
    parsed = urlparse(normalize_url(url))
    if "github.com" not in parsed.netloc.lower():
        return False
    segments = [s for s in parsed.path.split("/") if s]
    return len(segments) == 1



def _normalize_heading(line: str) -> str:
    normalized = re.sub(r"[^a-z0-9 ]+", " ", (line or "").lower())
    return re.sub(r"\s+", " ", normalized).strip()



def _is_contact_profile_line(line: str) -> bool:
    cleaned = clean(line)
    if not cleaned:
        return False

    lowered = cleaned.lower()
    if EMAIL_REGEX.search(cleaned) or PHONE_REGEX.search(cleaned):
        return True

    urls = extract_urls(cleaned)
    has_linkedin = any("linkedin.com" in url.lower() for url in urls)
    has_github_profile = any(is_github_profile(url) for url in urls)
    has_github_repo = any(is_github_repo(url) for url in urls)

    if has_linkedin and not has_github_repo:
        return True
    if has_github_profile and not has_github_repo:
        return True

    profile_tokens = ("linkedin", "github", "portfolio", "contact", "phone", "email")
    token_hits = sum(1 for token in profile_tokens if token in lowered)
    return token_hits >= 2



def _is_project_header_like(line: str) -> bool:
    cleaned = clean(line)
    lowered = cleaned.lower()
    if not cleaned:
        return False
    if lowered.startswith(("tech:", "tools:")):
        return False
    if any(token in lowered for token in ("project", "capstone", "system", "platform", "app")):
        return True
    if "|" in cleaned and len(cleaned.split()) <= 14:
        return True
    return bool(extract_urls(cleaned))



def _extract_inline_skills(text: str) -> List[str]:
    lowered = (text or "").lower()
    found = [skill for skill in SKILLS if re.search(rf"\b{re.escape(skill)}\b", lowered)]
    return dedupe(found)



def _merge_dict_lists(base: List[Dict[str, Any]], incoming: List[Dict[str, Any]], identity_keys: List[str]) -> List[Dict[str, Any]]:
    if not incoming:
        return base

    merged = list(base)
    seen = set()

    def identity(entry: Dict[str, Any]) -> str:
        values = [clean(str(entry.get(k, ""))).lower() for k in identity_keys]
        return "::".join(values)

    for entry in merged:
        seen.add(identity(entry))

    for entry in incoming:
        if not isinstance(entry, dict):
            continue
        key = identity(entry)
        if key in seen:
            continue
        seen.add(key)
        merged.append(entry)

    return merged


class LLMClientProtocol(Protocol):
    async def generate_json(self, prompt: str) -> Dict[str, Any]:
        ...


# =========================
# CORE PARSER
# =========================


class ATSParser:
    def preprocess(self, text: str) -> List[str]:
        normalized = str(text or "").replace("\r", "\n")
        normalized = re.sub(r"[\u2022\u25E6\u25AA\u2023]", "•", normalized)
        normalized = re.sub(r"\t+", " ", normalized)
        normalized = re.sub(r"[ ]{2,}", " ", normalized)
        normalized = re.sub(r"\n{3,}", "\n\n", normalized)

        lines = [clean(line) for line in normalized.split("\n")]
        return [line for line in lines if line]

    def _extract_section_lines(self, lines: List[str], section: str) -> List[str]:
        aliases = SECTION_ALIASES.get(section, set())
        all_aliases = set()
        for values in SECTION_ALIASES.values():
            all_aliases.update(values)

        selected: List[str] = []
        current_section: Optional[str] = None

        for line in lines:
            heading = _normalize_heading(line)
            matched_section: Optional[str] = None

            for section_name, names in SECTION_ALIASES.items():
                if heading in names:
                    matched_section = section_name
                    break

            if matched_section:
                current_section = matched_section
                continue

            if current_section == section:
                selected.append(line)

        if selected:
            return selected

        # If heading-based slicing fails, fall back to global scan.
        if section == "projects":
            return [line for line in lines if _is_project_header_like(line) or line.lower().startswith(("tech:", "tools:"))]
        if section == "skills":
            return [line for line in lines if any(skill in line.lower() for skill in SKILLS)]
        if section == "experience":
            return [line for line in lines if any(k in line.lower() for k in ("intern", "developer", "engineer", "analyst", "manager"))]
        if section == "education":
            return [line for line in lines if any(k in line.lower() for k in ("college", "university", "school", "institute"))]

        return []

    # -------- PERSONAL -------- #

    def extract_personal(self, text: str, lines: List[str]) -> Dict[str, Any]:
        info: Dict[str, Any] = {}

        info["email"] = (EMAIL_REGEX.search(text) or [None])[0]
        info["phone"] = (PHONE_REGEX.search(text) or [None])[0]

        for url in extract_urls(text):
            lowered = url.lower()
            if "linkedin.com" in lowered and not info.get("linkedin"):
                info["linkedin"] = url
            elif "github.com" in lowered and not info.get("github"):
                info["github"] = url
            elif not info.get("portfolio"):
                info["portfolio"] = url

        for line in lines[:20]:
            if EMAIL_REGEX.search(line) or PHONE_REGEX.search(line) or URL_REGEX.search(line):
                continue
            if len(line.split()) <= 6 and not any(ch.isdigit() for ch in line):
                info["name"] = line
                break

        return info

    # -------- SKILLS -------- #

    def extract_skills(self, text: str, lines: List[str]) -> List[str]:
        found = set()
        lowered_text = text.lower()

        skill_lines = self._extract_section_lines(lines, "skills")
        source_lines = skill_lines if skill_lines else lines

        for skill in SKILLS:
            if re.search(rf"\b{re.escape(skill)}\b", lowered_text):
                found.add(skill)

        for line in source_lines:
            lowered = line.lower()
            if any(word in lowered for word in ACTION_WORDS):
                for skill in SKILLS:
                    if re.search(rf"\b{re.escape(skill)}\b", lowered):
                        found.add(skill)

        return sorted(found)

    # -------- PROJECTS -------- #

    def extract_projects(self, lines: List[str]) -> List[Dict[str, Any]]:
        source_lines = self._extract_section_lines(lines, "projects")
        if not source_lines:
            source_lines = lines

        projects: List[Dict[str, Any]] = []
        current: Optional[Dict[str, Any]] = None

        def flush() -> None:
            nonlocal current
            if not current:
                return
            current["desc"] = " ".join(dedupe(current.get("desc", []))).strip()
            current["tech_stack"] = dedupe(current.get("tech_stack", []))
            if current.get("name") or current.get("link") or current.get("desc"):
                projects.append(current)
            current = None

        for line in source_lines:
            cleaned = clean(line)
            if not cleaned or _is_contact_profile_line(cleaned):
                continue

            urls = extract_urls(cleaned)
            repo_links = [u for u in urls if is_github_repo(u) or "gitlab.com" in u.lower() or "bitbucket.org" in u.lower()]

            if repo_links or _is_project_header_like(cleaned):
                flush()
                project_name = clean(cleaned.split("|", 1)[0])
                if _is_contact_profile_line(project_name):
                    project_name = ""
                current = {
                    "name": project_name,
                    "link": repo_links[0] if repo_links else (urls[0] if urls else ""),
                    "desc": [],
                    "tech_stack": _extract_inline_skills(cleaned),
                }
                continue

            if not current:
                continue

            if cleaned.lower().startswith(("tech:", "tools:")):
                payload = cleaned.split(":", 1)[1] if ":" in cleaned else cleaned
                current["tech_stack"].extend(_extract_inline_skills(payload))
            else:
                current["desc"].append(cleaned)
                current["tech_stack"].extend(_extract_inline_skills(cleaned))

        flush()

        filtered = [p for p in projects if not _is_contact_profile_line(" | ".join([p.get("name", ""), p.get("link", ""), p.get("desc", "")]))]
        return filtered

    # -------- EXPERIENCE -------- #

    def extract_experience(self, lines: List[str]) -> List[Dict[str, Any]]:
        source_lines = self._extract_section_lines(lines, "experience")
        if not source_lines:
            source_lines = lines

        experience: List[Dict[str, Any]] = []
        current: Optional[Dict[str, Any]] = None

        def is_role_header(line: str) -> bool:
            lowered = line.lower()
            return any(k in lowered for k in ("intern", "developer", "engineer", "analyst", "manager", "consultant"))

        for line in source_lines:
            cleaned = clean(line)
            if not cleaned:
                continue

            if is_role_header(cleaned):
                if current:
                    experience.append(current)
                current = {"title": cleaned, "details": []}
            elif current:
                current["details"].append(cleaned)

        if current:
            experience.append(current)

        for entry in experience:
            entry["details"] = dedupe(entry.get("details", []))

        return experience

    # -------- EDUCATION -------- #

    def extract_education(self, lines: List[str]) -> List[str]:
        source_lines = self._extract_section_lines(lines, "education")
        if not source_lines:
            source_lines = lines

        edu = []
        for line in source_lines:
            lowered = line.lower()
            if any(k in lowered for k in ("college", "university", "school", "institute", "academy")):
                edu.append(clean(line))

        return dedupe(edu)

    # -------- FULL PARSE -------- #

    def parse(self, text: str) -> Dict[str, Any]:
        lines = self.preprocess(text)
        normalized_text = "\n".join(lines)

        return {
            "personal": self.extract_personal(normalized_text, lines),
            "skills": self.extract_skills(normalized_text, lines),
            "projects": self.extract_projects(lines),
            "experience": self.extract_experience(lines),
            "education": self.extract_education(lines),
        }


# =========================
# CONFIDENCE ENGINE
# =========================


class ConfidenceEngine:
    def score(self, data: Dict[str, Any]) -> float:
        score = 0

        if data.get("personal", {}).get("email"):
            score += 1
        if data.get("skills"):
            score += 2
        if data.get("projects"):
            score += 2
        if data.get("experience"):
            score += 2
        if data.get("education"):
            score += 2

        return score / 9.0


# =========================
# HYBRID SYSTEM
# =========================


class GoogleLevelATS:
    def __init__(
        self,
        llm_client: Optional[LLMClientProtocol] = None,
        confidence_threshold: float = 0.7,
        llm_timeout_seconds: int = 8,
    ):
        self.parser = ATSParser()
        self.confidence = ConfidenceEngine()
        self.llm = llm_client
        self.confidence_threshold = max(0.0, min(1.0, confidence_threshold))
        self.llm_timeout_seconds = max(3, llm_timeout_seconds)

    async def llm_parse(self, text: str) -> Optional[Dict[str, Any]]:
        if not self.llm:
            return None

        prompt = f"""
Extract structured JSON from the resume.
Rules:
- Return only JSON.
- Do not hallucinate missing values.
- Keep arrays deduplicated.
- If uncertain, leave field empty.

JSON shape:
{{
  "personal": {{}},
  "skills": [],
  "projects": [{{"name": "", "link": "", "desc": "", "tech_stack": []}}],
  "experience": [{{"title": "", "details": []}}],
  "education": []
}}

Resume:
{text}
""".strip()

        try:
            result = await asyncio.wait_for(
                self.llm.generate_json(prompt),
                timeout=self.llm_timeout_seconds,
            )
            return result if isinstance(result, dict) else None
        except Exception:
            return None

    def merge(self, base: Dict[str, Any], llm: Optional[Dict[str, Any]]) -> Dict[str, Any]:
        if not llm:
            return base

        final = dict(base)

        base_personal = dict(base.get("personal", {}))
        llm_personal = llm.get("personal", {}) if isinstance(llm.get("personal"), dict) else {}
        for key in ("name", "email", "phone", "linkedin", "github", "portfolio"):
            if not base_personal.get(key) and llm_personal.get(key):
                base_personal[key] = llm_personal[key]
        final["personal"] = base_personal

        final["skills"] = dedupe(base.get("skills", []) + llm.get("skills", []))

        llm_projects = llm.get("projects", []) if isinstance(llm.get("projects"), list) else []
        if llm_projects:
            final["projects"] = _merge_dict_lists(base.get("projects", []), llm_projects, ["name", "link"])

        llm_experience = llm.get("experience", []) if isinstance(llm.get("experience"), list) else []
        if llm_experience:
            final["experience"] = _merge_dict_lists(base.get("experience", []), llm_experience, ["title"])

        llm_education = llm.get("education", [])
        if isinstance(llm_education, list) and llm_education:
            merged_education = list(base.get("education", [])) + llm_education
            final["education"] = dedupe([str(item) for item in merged_education if item])

        return final

    def validate(self, data: Dict[str, Any]) -> Dict[str, Any]:
        validated = dict(data)

        personal = dict(validated.get("personal", {}))
        for key in ("linkedin", "github", "portfolio"):
            if personal.get(key):
                personal[key] = normalize_url(str(personal[key]))
        validated["personal"] = personal

        skills = [clean(skill).lower() for skill in validated.get("skills", []) if clean(str(skill))]
        validated["skills"] = dedupe(skills)

        clean_projects = []
        for project in validated.get("projects", []):
            if not isinstance(project, dict):
                continue
            name = clean(str(project.get("name", "")))
            link = normalize_url(str(project.get("link", "")))
            desc = clean(str(project.get("desc", "")))
            tech_stack = dedupe([clean(skill).lower() for skill in project.get("tech_stack", []) if clean(str(skill))])

            line = " | ".join([name, link, desc])
            if _is_contact_profile_line(line):
                continue

            if not (name or link or desc or tech_stack):
                continue

            clean_projects.append(
                {
                    "name": name,
                    "link": link,
                    "desc": desc,
                    "tech_stack": tech_stack,
                }
            )

        validated["projects"] = clean_projects

        clean_experience = []
        for item in validated.get("experience", []):
            if not isinstance(item, dict):
                continue
            title = clean(str(item.get("title", "")))
            details = dedupe([clean(str(d)) for d in item.get("details", []) if clean(str(d))])
            if title or details:
                clean_experience.append({"title": title, "details": details})
        validated["experience"] = clean_experience

        validated["education"] = dedupe([clean(str(item)) for item in validated.get("education", []) if clean(str(item))])

        return validated

    async def parse(self, text: str) -> Dict[str, Any]:
        base = self.parser.parse(text)
        score = self.confidence.score(base)

        if score < self.confidence_threshold and self.llm:
            llm_data = await self.llm_parse("\n".join(self.parser.preprocess(text)))
            merged = self.merge(base, llm_data)
            return self.validate(merged)

        return self.validate(base)


# =========================
# MOCK LLM + USAGE
# =========================


class DummyLLM:
    async def generate_json(self, prompt: str) -> Dict[str, Any]:
        return {}


async def main() -> None:
    with open("resume.txt", "r", encoding="utf-8") as file:
        text = file.read()

    ats = GoogleLevelATS(llm_client=DummyLLM())
    result = await ats.parse(text)

    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    asyncio.run(main())
