from datetime import datetime

from pydantic import BaseModel, Field, field_validator, model_validator


def _clean_text(value: object) -> str | None:
    text = str(value or "").strip()
    return text or None


def _clean_list(values: list[object], limit: int) -> list[str]:
    seen: set[str] = set()
    cleaned: list[str] = []

    for item in values:
        text = str(item or "").strip().lstrip("-•*").strip()
        if not text:
            continue

        key = text.casefold()
        if key in seen:
            continue

        seen.add(key)
        cleaned.append(text)
        if len(cleaned) >= limit:
            break

    return cleaned


class DurationRange(BaseModel):
    start: str | None = None
    end: str | None = None

    @model_validator(mode="before")
    @classmethod
    def _coerce(cls, value: object) -> object:
        if isinstance(value, str):
            text = value.strip()
            if not text:
                return {}

            separators = [" to ", " - ", " – ", " — "]
            for separator in separators:
                if separator in text:
                    start, end = text.split(separator, 1)
                    return {"start": start.strip() or None, "end": end.strip() or None}

            return {"start": text}
        return value or {}

    @model_validator(mode="after")
    def _normalize(self) -> "DurationRange":
        self.start = _clean_text(self.start)
        self.end = _clean_text(self.end)
        return self


class PersonalInfo(BaseModel):
    name: str | None = None
    title: str | None = None
    location: str | None = None
    phone: str | None = None
    email: str | None = None
    portfolio: str | None = None
    linkedin: str | None = None
    github: str | None = None

    @model_validator(mode="after")
    def _normalize(self) -> "PersonalInfo":
        self.name = _clean_text(self.name)
        self.title = _clean_text(self.title)
        self.location = _clean_text(self.location)
        self.phone = _clean_text(self.phone)
        self.email = _clean_text(self.email)
        self.portfolio = _clean_text(self.portfolio)
        self.linkedin = _clean_text(self.linkedin)
        self.github = _clean_text(self.github)
        return self


class ExperienceEntry(BaseModel):
    title: str | None = None
    company: str | None = None
    location: str | None = None
    duration: DurationRange = Field(default_factory=DurationRange)
    website: str | None = None
    responsibilities: list[str] = Field(default_factory=list)
    tools_used: list[str] = Field(default_factory=list)

    @model_validator(mode="before")
    @classmethod
    def _coerce(cls, value: object) -> object:
        if isinstance(value, str):
            return {"title": value}
        return value or {}

    @model_validator(mode="after")
    def _normalize(self) -> "ExperienceEntry":
        self.title = _clean_text(self.title)
        self.company = _clean_text(self.company)
        self.location = _clean_text(self.location)
        self.website = _clean_text(self.website)
        self.responsibilities = _clean_list(self.responsibilities, limit=8)
        self.tools_used = _clean_list(self.tools_used, limit=16)
        return self


class ProjectEntry(BaseModel):
    name: str | None = None
    type: str | None = None
    link: str | None = None
    description: str | None = None
    responsibilities: list[str] = Field(default_factory=list)
    tech_stack: list[str] = Field(default_factory=list)

    @model_validator(mode="before")
    @classmethod
    def _coerce(cls, value: object) -> object:
        if isinstance(value, str):
            return {"name": value}
        return value or {}

    @model_validator(mode="after")
    def _normalize(self) -> "ProjectEntry":
        self.name = _clean_text(self.name)
        self.type = _clean_text(self.type)
        self.link = _clean_text(self.link)
        self.description = _clean_text(self.description)
        self.responsibilities = _clean_list(self.responsibilities, limit=8)
        self.tech_stack = _clean_list(self.tech_stack, limit=18)
        return self


class EducationEntry(BaseModel):
    degree: str | None = None
    specialization: str | None = None
    institution: str | None = None
    cgpa: str | None = None
    percentage: str | None = None
    year: str | None = None
    duration: DurationRange = Field(default_factory=DurationRange)

    @model_validator(mode="before")
    @classmethod
    def _coerce(cls, value: object) -> object:
        if isinstance(value, str):
            return {"degree": value}
        return value or {}

    @model_validator(mode="after")
    def _normalize(self) -> "EducationEntry":
        self.degree = _clean_text(self.degree)
        self.specialization = _clean_text(self.specialization)
        self.institution = _clean_text(self.institution)
        self.cgpa = _clean_text(self.cgpa)
        self.percentage = _clean_text(self.percentage)
        self.year = _clean_text(self.year)
        return self


class CertificationEntry(BaseModel):
    name: str | None = None
    organization: str | None = None
    duration: str | None = None
    type: str | None = None

    @model_validator(mode="before")
    @classmethod
    def _coerce(cls, value: object) -> object:
        if isinstance(value, str):
            return {"name": value}
        return value or {}

    @model_validator(mode="after")
    def _normalize(self) -> "CertificationEntry":
        self.name = _clean_text(self.name)
        self.organization = _clean_text(self.organization)
        self.duration = _clean_text(self.duration)
        self.type = _clean_text(self.type)
        return self


class ResumeParsedData(BaseModel):
    personal_info: PersonalInfo = Field(default_factory=PersonalInfo)
    professional_summary: str = ""
    experience: list[ExperienceEntry] = Field(default_factory=list)
    projects: list[ProjectEntry] = Field(default_factory=list)
    skills: dict[str, list[str]] = Field(default_factory=dict)
    education: list[EducationEntry] = Field(default_factory=list)
    certifications: list[CertificationEntry] = Field(default_factory=list)

    @model_validator(mode="before")
    @classmethod
    def _upgrade_legacy_schema(cls, value: object) -> object:
        if not isinstance(value, dict):
            return value

        data = dict(value)

        if data.get("personal_info") is None:
            data["personal_info"] = {}

        if not data.get("professional_summary"):
            data["professional_summary"] = str(data.get("summary") or "")

        skills_value = data.get("skills")
        if isinstance(skills_value, list):
            data["skills"] = {"Core": skills_value}

        def convert_list(items: object, key: str) -> list[dict] | object:
            if items is None:
                return []
            if not isinstance(items, list):
                return []

            converted: list[dict] = []
            for item in items:
                if isinstance(item, dict):
                    converted.append(item)
                elif isinstance(item, BaseModel):
                    converted.append(item.model_dump())
                elif isinstance(item, str):
                    converted.append({key: item})
            return converted

        data["experience"] = convert_list(data.get("experience"), "title")
        data["projects"] = convert_list(data.get("projects"), "name")
        data["education"] = convert_list(data.get("education"), "degree")
        data["certifications"] = convert_list(data.get("certifications"), "name")

        return data

    @field_validator("skills", mode="before")
    @classmethod
    def _coerce_skills(cls, value: object) -> dict[str, list[str]]:
        if isinstance(value, list):
            return {"Core": [str(item) for item in value]}

        if not isinstance(value, dict):
            return {}

        cleaned: dict[str, list[str]] = {}
        for category, items in value.items():
            category_name = str(category or "").strip() or "Core"

            if isinstance(items, list):
                normalized = _clean_list(items, limit=32)
            elif isinstance(items, str):
                normalized = _clean_list([items], limit=32)
            else:
                normalized = []

            if normalized:
                cleaned[category_name] = normalized

        return cleaned

    @model_validator(mode="after")
    def _normalize(self) -> "ResumeParsedData":
        self.professional_summary = str(self.professional_summary or "").strip()
        self.experience = self.experience[:12]
        self.projects = self.projects[:12]
        self.education = self.education[:8]
        self.certifications = self.certifications[:10]
        return self

    def flattened_skills(self) -> list[str]:
        all_items: list[str] = []
        for entries in self.skills.values():
            all_items.extend(entries)
        return _clean_list(all_items, limit=64)

    def project_names(self) -> list[str]:
        names = [entry.name for entry in self.projects if entry.name]
        return _clean_list([name for name in names if name], limit=24)


class ResumeParseResponse(BaseModel):
    id: str
    file_name: str
    parsed: ResumeParsedData
    created_at: datetime
