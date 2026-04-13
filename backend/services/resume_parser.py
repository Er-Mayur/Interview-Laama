import asyncio

import io

import json

import logging

import re

import contextlib

import time

from typing import Any

from urllib.parse import urlparse



from pypdf import PdfReader



from core.config import settings

from core.llm import ollama_client

from schemas.resume import (

    CertificationEntry,

    DurationRange,

    EducationEntry,

    ExperienceEntry,

    PersonalInfo,

    ProjectEntry,

    ResumeParsedData,

)



logger = logging.getLogger(__name__)



# ---------------- SKILLS ---------------- #



SECTION_HEADING_PATTERNS = {

    "summary": [

        r"summary",

        r"professional summary",

        r"profile summary",

        r"objective",

        r"profile",

        r"career summary",

        r"career objective",

        r"professional profile",

        r"about",

        r"about me",

    ],

    "skills": [

        r"skills?",

        r"technical skills?",

        r"core competencies",

        r"competencies",

        r"tech stack",

        r"key skills",

        r"skills summary",

        r"technical proficiencies",

        r"technologies",

        r"tools? and technologies",

    ],

    "education": [

        r"education",

        r"education history",

        r"academic background",

        r"academic qualifications?",

        r"qualifications?",

        r"academics",

        r"studies",

        r"academic history",

        r"academic details",

        r"education and training",

    ],

    "projects": [

        r"projects?",

        r"project experience",

        r"academic projects?",

        r"personal projects?",

        r"portfolio",

        r"case studies",

        r"project details",

        r"project work",

        r"key projects",

    ],

    "certifications": [

        r"certifications?",

        r"licenses?",

        r"courses?",

        r"professional certifications?",

        r"achievements?",

        r"training",

        r"trainings",

        r"licenses and certifications",

        r"certificates and achievements",

    ],

    "experience": [

        r"experience",

        r"work experience",

        r"professional experience",

        r"employment history",

        r"work history",

        r"internships?",

        r"employment",

        r"career history",

        r"professional background",

        r"internship experience",

        r"work profile",

    ],

}



SKILL_KEYWORDS = {

    "python","java","c++","c#","go","rust","javascript","typescript","html","css","xml",

    "react","angular","vue","next.js","node","fastapi","django","flask","spring boot",

    "mongodb","postgresql","mysql","firebase","redis","docker","kubernetes",

    "aws","gcp","azure","system design","dsa","machine learning","deep learning",

    "llm","rag","sql","git","github","postman","android studio","wordpress","apps script"

}



SKILL_CATEGORY_KEYWORDS = {

    "languages": {"python","java","javascript","typescript","sql","html","css","xml","c++","c#","go","rust"},

    "frameworks": {"django","fastapi","flask","spring boot","react","next.js","angular","vue","rest api","rest apis"},

    "databases": {"mysql","postgresql","mongodb","redis","firebase"},

    "tools": {"git","github","postman","vercel","android studio","wordpress","apps script","clickup","docker","kubernetes"},

    "ai_technologies": {"llm","rag","ollama","machine learning","deep learning"},

}



CANONICAL_SKILL_NAMES = {

    "rest api": "REST API","rest apis": "REST APIs","html": "HTML","css": "CSS","xml": "XML",

    "sql": "SQL","llm": "LLM","rag": "RAG","aws": "AWS","gcp": "GCP","c++": "C++","c#": "C#",

    "next.js": "Next.js","android studio": "Android Studio","apps script": "Apps Script","github": "GitHub",

    "react": "React","fastapi": "FastAPI","django": "Django","mysql": "MySQL","firebase": "Firebase",

    "python": "Python","java": "Java","javascript": "JavaScript",

}



SECTION_HEADERS = {

    "summary": r"(?im)^\s*(professional summary|summary|profile|objective)\s*$",

    "experience": r"(?im)^\s*(experience|work experience)\s*$",

    "projects": r"(?im)^\s*(projects)\s*$",

    "education": r"(?im)^\s*(education)\s*$",

    "skills": r"(?im)^\s*(skills|technical skills)\s*$",

    "certifications": r"(?im)^\s*(certifications|certificates)\s*$",

}



DATE_RANGE_REGEX = re.compile(

    r"(?i)(\b(?:\d{4}|(?:jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)\s*\d{2,4})\b)\s*(?:to|-|–)\s*(\b(?:present|current|\d{4}|(?:jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)\s*\d{2,4})\b)"

)



EMAIL_REGEX = re.compile(r"[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}")

PHONE_REGEX = re.compile(r"(?:\+?\d{1,3})?[\s-]?\d{10}")

URL_REGEX = re.compile(r"(?:https?://|www\.)[^\s|•]+", re.IGNORECASE)

YEAR_TOKEN_RE = re.compile(r"\b(?:19|20)\d{2}\b")

MONTH_YEAR_TOKEN_RE = re.compile(

    r"(?i)\b(?:jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)\s+\d{4}\b"

)



EDUCATION_KEYWORDS = (

    "bachelor",

    "master",

    "m.tech",

    "b.tech",

    "btech",

    "mtech",

    "diploma",

    "phd",

    "doctorate",

    "ssc",

    "hsc",

    "class 10",

    "class 12",

)



INSTITUTION_KEYWORDS = (

    "university",

    "college",

    "institute",

    "school",

    "polytechnic",

    "academy",

)



EXPERIENCE_ROLE_KEYWORDS = (

    "intern",

    "developer",

    "engineer",

    "analyst",

    "consultant",

    "manager",

    "scientist",

    "lead",

)



DETAIL_LINE_PREFIXES = (

    "developed",

    "built",

    "implemented",

    "designed",

    "engineered",

    "automated",

    "generated",

    "integrated",

    "optimized",

    "synced",

    "created",

    "worked",

    "managed",

    "led",

)



CERTIFICATION_KEYWORDS = (

    "certification",

    "certifications",

    "certificate",

    "certificates",

    "licensed",

    "license",

    "coursera",

    "udemy",

    "nptel",

    "edx",

    "credential",

)



SKILL_LABEL_PREFIXES = (

    "languages",

    "frameworks",

    "frameworks & libraries",

    "databases",

    "dev tools",

    "tools",

    "ai & llm technologies",

    "ai technologies",

    "technologies",

)



LLM_RESUME_TEXT_MAX_CHARS = 22000

LLM_CHUNK_SIZE_CHARS = 4200

LLM_CHUNK_OVERLAP_CHARS = 450

LLM_MAX_CHUNKS = 6

LLM_MIN_REMAINING_FOR_CONSOLIDATION_SECONDS = 3

LLM_MIN_REMAINING_FOR_CHUNK_SECONDS = 4





class ResumeParserService:



    # ---------------- PDF ---------------- #



    def _normalize_extracted_text(self, text: str) -> str:

        normalized = str(text or "").replace("\r", "\n")

        normalized = normalized.replace("\x00", " ")

        normalized = re.sub(r"[\u2022\u25E6\u25AA\u2023]", "•", normalized)

        normalized = re.sub(r"\u200b|\ufeff", "", normalized)

        normalized = re.sub(r"\t+", " ", normalized)

        normalized = re.sub(r"[ ]{2,}", " ", normalized)

        normalized = re.sub(r"\n[ ]+", "\n", normalized)

        normalized = re.sub(r"\n{3,}", "\n\n", normalized)

        return normalized.strip()



    def extract_text_from_pdf(self, file_bytes: bytes) -> str:

        reader = PdfReader(io.BytesIO(file_bytes))

        pages: list[str] = []



        for page in reader.pages:

            simple_text = page.extract_text() or ""

            layout_text = ""



            with contextlib.suppress(Exception):

                layout_text = page.extract_text(extraction_mode="layout") or ""



            simple_words = len(simple_text.split())

            layout_words = len(layout_text.split())



            if layout_words >= max(20, int(simple_words * 0.8)):

                pages.append(layout_text)

            elif simple_text:

                pages.append(simple_text)

            elif layout_text:

                pages.append(layout_text)



        text = "\n\n".join(pages)

        return self._normalize_extracted_text(text)



    def _normalize_heading(self, line: str) -> str:

        normalized = re.sub(r"[^a-z0-9 ]+", " ", (line or "").lower())

        return re.sub(r"\s+", " ", normalized).strip()



    def _detect_section_header(self, line: str) -> str | None:

        normalized = self._normalize_heading(line)

        if not normalized or len(normalized.split()) > 5:

            return None



        for section, patterns in SECTION_HEADING_PATTERNS.items():

            for pattern in patterns:

                if re.fullmatch(pattern, normalized):

                    return section

        return None



    def _iter_resume_lines(self, text: str) -> list[str]:

        normalized = str(text or "").replace("\r", "\n")

        lines: list[str] = []



        for raw_line in normalized.split("\n"):

            source = raw_line.strip()

            if not source:

                continue



            # Multi-column PDF text often gets merged with wide gaps.

            segments = [segment.strip() for segment in re.split(r"\s{3,}|\t+", source) if segment.strip()]

            for segment in (segments or [source]):

                cleaned = self._clean_line(segment)

                if cleaned:

                    lines.append(cleaned)



        return lines



    def _match_header_with_payload(self, line: str) -> tuple[str | None, str]:

        cleaned = self._clean_line(line)

        if not cleaned:

            return None, ""



        direct = self._detect_section_header(cleaned)

        if direct:

            return direct, ""



        for separator in (":", " - ", " – ", " — ", "|"):

            if separator not in cleaned:

                continue



            head, tail = cleaned.split(separator, 1)

            section = self._detect_section_header(head)

            if section:

                return section, self._clean_line(tail)



        normalized = self._normalize_heading(cleaned)

        for section, patterns in SECTION_HEADING_PATTERNS.items():

            for pattern in patterns:

                match = re.match(rf"^{pattern}\b", normalized)

                if not match:

                    continue



                alias_word_count = len(match.group(0).split())

                words = cleaned.split()

                if len(words) <= alias_word_count:

                    return section, ""



                payload = self._clean_line(" ".join(words[alias_word_count:]))

                return section, payload



        return None, ""



    def _infer_section_lines_from_global(self, lines: list[str], section_name: str) -> list[str]:

        inferred: list[str] = []



        if section_name == "skills":

            for line in lines:

                lowered = line.lower()

                if any(f"{prefix}:" in lowered for prefix in SKILL_LABEL_PREFIXES):

                    inferred.append(line)

                    continue



                skill_hits = sum(

                    1

                    for skill in SKILL_KEYWORDS

                    if re.search(rf"(?<![a-z0-9]){re.escape(skill)}(?![a-z0-9])", lowered)

                )

                if skill_hits >= 2 and len(line.split()) <= 24:

                    inferred.append(line)



        elif section_name == "experience":

            for line in lines:

                lowered = line.lower()

                if self._looks_like_experience_header(line):

                    inferred.append(line)

                    continue



                if DATE_RANGE_REGEX.search(line) and any(keyword in lowered for keyword in EXPERIENCE_ROLE_KEYWORDS):

                    inferred.append(line)

                    continue



                if inferred and lowered.startswith(DETAIL_LINE_PREFIXES):

                    inferred.append(line)



        elif section_name == "projects":

            for line in lines:

                lowered = line.lower()

                if self._is_contact_profile_line(line):

                    continue



                urls = self._extract_url_candidates(line)

                has_repo_link = any(

                    (

                        ("github.com" in url.lower() and not self._is_github_profile_url(url))

                        or "gitlab.com" in url.lower()

                        or "bitbucket.org" in url.lower()

                    )

                    for url in urls

                )



                if has_repo_link or "project" in lowered or lowered.startswith(("tech:", "tools:")):

                    inferred.append(line)

                    continue



                if inferred and urls:

                    inferred.append(line)

                    continue



                if inferred and lowered.startswith(DETAIL_LINE_PREFIXES):

                    inferred.append(line)



        elif section_name == "education":

            for line in lines:

                lowered = line.lower()

                has_core = any(keyword in lowered for keyword in EDUCATION_KEYWORDS) or any(

                    keyword in lowered for keyword in INSTITUTION_KEYWORDS

                )

                has_markers = bool(DATE_RANGE_REGEX.search(line) or YEAR_TOKEN_RE.search(line))

                has_score = "cgpa" in lowered or "gpa" in lowered or "percentage" in lowered or "%" in lowered

                if has_core and (has_markers or has_score):

                    inferred.append(line)



        elif section_name == "certifications":

            for line in lines:

                lowered = line.lower()

                if any(keyword in lowered for keyword in CERTIFICATION_KEYWORDS):

                    inferred.append(line)



        elif section_name == "summary":

            for line in lines[:30]:

                lowered = line.lower()

                if EMAIL_REGEX.search(line) or PHONE_REGEX.search(line) or URL_REGEX.search(line):

                    continue

                if self._detect_section_header(line):

                    continue

                if any(

                    marker in lowered

                    for marker in (

                        "experience",

                        "education",

                        "projects",

                        "skills",

                        "certification",

                    )

                ):

                    continue

                if len(line.split()) >= 8:

                    inferred.append(line)

                if len(" ".join(inferred)) > 500:

                    break



        return self._dedupe_preserve_order(inferred)



    def _dedupe_preserve_order(self, values: list[str]) -> list[str]:

        seen: set[str] = set()

        result: list[str] = []



        for value in values:

            text = (value or "").strip()

            if not text:

                continue

            key = text.casefold()

            if key in seen:

                continue

            seen.add(key)

            result.append(text)



        return result



    def _split_sentences(self, text: str) -> list[str]:

        cleaned = self._clean_line(text)

        if not cleaned:

            return []



        chunks = [segment.strip() for segment in re.split(r"[\n\r]+", cleaned) if segment.strip()]

        sentences: list[str] = []

        for chunk in chunks:

            parts = [part.strip() for part in re.split(r"(?<=[.!?])\s+", chunk) if part.strip()]

            sentences.extend(parts if parts else [chunk])



        return self._dedupe_preserve_order(sentences)



    def _looks_like_degree_line(self, text: str) -> bool:

        lowered = (text or "").lower()

        return any(keyword in lowered for keyword in EDUCATION_KEYWORDS)



    def _looks_like_institution_line(self, text: str) -> bool:

        lowered = (text or "").lower()

        return (

            any(keyword in lowered for keyword in INSTITUTION_KEYWORDS)

            or bool(YEAR_TOKEN_RE.search(text or ""))

            or "cgpa" in lowered

            or "gpa" in lowered

            or "percentage" in lowered

            or "%" in lowered

        )



    def _looks_like_experience_header(self, text: str) -> bool:

        lowered = (text or "").lower()

        has_role = any(keyword in lowered for keyword in EXPERIENCE_ROLE_KEYWORDS)

        has_time = bool(re.search(r"(?:19|20)\d{2}|present|current", lowered))

        return has_role and ("|" in text or has_time)



    def _looks_like_project_header(self, text: str) -> bool:

        lowered = (text or "").lower()

        if URL_REGEX.search(text or ""):

            return True

        if lowered.startswith(("tech:", "tools:")):

            return False

        if lowered.startswith(DETAIL_LINE_PREFIXES):

            return False

        if "|" in (text or ""):

            name_hint = self._clean_line((text or "").split("|", 1)[0])

            if name_hint and len(name_hint.split()) <= 12:

                return True

        if "project" in lowered and "|" in (text or ""):

            return True

        return False



    def _split_tech_payload(self, value: str) -> tuple[list[str], str]:

        cleaned = self._clean_line(value)

        match = re.search(r"(?i)(?:^|[|•\s])(?:tech|tools?)\s*:\s*(.+)$", cleaned)

        if not match:

            return [], ""



        payload = match.group(1).strip()

        if not payload:

            return [], ""



        known_skill_values = set(SKILL_KEYWORDS)

        for values in SKILL_CATEGORY_KEYWORDS.values():

            known_skill_values.update(values)

        known_skill_values.update(CANONICAL_SKILL_NAMES)



        known_skills = sorted(known_skill_values, key=len, reverse=True)

        tech_values: list[str] = []

        trailing_name_tokens: list[str] = []



        for segment in [part.strip() for part in payload.split(",") if part.strip()]:

            normalized_segment = self._clean_line(segment)

            lowered_segment = normalized_segment.lower()



            if lowered_segment in known_skill_values:

                tech_values.append(self._normalize_skill_name(normalized_segment))

                continue



            skill_prefix: str | None = None

            suffix = ""

            for skill in known_skills:

                if lowered_segment == skill:

                    skill_prefix = skill

                    break

                if lowered_segment.startswith(f"{skill} "):

                    possible_suffix = normalized_segment[len(skill):].strip()

                    if possible_suffix and len(possible_suffix.split()) <= 8 and not any(ch.isdigit() for ch in possible_suffix):

                        skill_prefix = skill

                        suffix = possible_suffix

                        break



            if skill_prefix:

                tech_values.append(self._normalize_skill_name(skill_prefix))

                if suffix:

                    trailing_name_tokens.append(suffix)

                continue



            # In collapsed layouts this can contain the next project's title.

            title_like = bool(

                re.match(r"^[A-Z][A-Za-z0-9&()+\-']*(?:\s+[A-Z][A-Za-z0-9&()+\-']*){0,7}$", normalized_segment)

                and len(normalized_segment.split()) >= 3

            )

            if title_like:

                trailing_name_tokens.append(normalized_segment)

            else:

                tech_values.append(self._normalize_skill_name(normalized_segment))



        return self._dedupe_preserve_order(tech_values), self._clean_line(" ".join(trailing_name_tokens))



    def _group_education_lines(self, lines: list[str]) -> list[str]:

        expanded_lines: list[str] = []



        for raw_line in lines:

            line = self._clean_line(raw_line)

            if not line:

                continue



            parts = [part.strip() for part in line.split("|") if part.strip()]

            degree_markers = [idx for idx, part in enumerate(parts) if self._looks_like_degree_line(part)]



            if len(parts) >= 4 and len(degree_markers) >= 2:

                current_parts: list[str] = []

                for part in parts:

                    if self._looks_like_degree_line(part) and current_parts:

                        expanded_lines.append(" | ".join(current_parts))

                        current_parts = [part]

                    else:

                        current_parts.append(part)

                if current_parts:

                    expanded_lines.append(" | ".join(current_parts))

            else:

                expanded_lines.append(line)



        grouped: list[str] = []

        i = 0

        while i < len(expanded_lines):

            current = self._clean_line(expanded_lines[i])

            if not current:

                i += 1

                continue



            if i + 1 < len(expanded_lines):

                nxt = self._clean_line(expanded_lines[i + 1])

                if self._looks_like_degree_line(current) and self._looks_like_institution_line(nxt) and not self._looks_like_degree_line(nxt):

                    grouped.append(f"{current} | {nxt}")

                    i += 2

                    continue



            grouped.append(current)

            i += 1



        return self._dedupe_preserve_order(grouped)



    def _group_experience_lines(self, lines: list[str]) -> list[str]:

        cleaned_lines = [self._clean_line(line) for line in lines if self._clean_line(line)]

        if not cleaned_lines:

            return []



        if not any(self._looks_like_experience_header(line) for line in cleaned_lines):

            return self._dedupe_preserve_order(cleaned_lines)



        grouped: list[str] = []

        current_header = ""

        current_details: list[str] = []



        def flush_current() -> None:

            nonlocal current_header, current_details

            if not current_header and not current_details:

                return

            if current_header and current_details:

                grouped.append(f"{current_header} -- {' '.join(current_details)}")

            elif current_header:

                grouped.append(current_header)

            else:

                grouped.append(" ".join(current_details))

            current_header = ""

            current_details = []



        for line in cleaned_lines:

            if self._looks_like_experience_header(line):

                flush_current()

                current_header = line

                continue



            if not current_header and not current_details:

                current_header = line

                continue



            current_details.append(line)



        flush_current()

        return self._dedupe_preserve_order(grouped)



    def _group_project_lines(self, lines: list[str]) -> list[str]:

        cleaned_lines = [self._clean_line(line) for line in lines if self._clean_line(line)]

        if not cleaned_lines:

            return []



        if not any(self._looks_like_project_header(line) for line in cleaned_lines):

            return self._dedupe_preserve_order(cleaned_lines)



        grouped: list[str] = []

        current_name = ""

        current_details: list[str] = []

        current_tech: list[str] = []



        def flush_project() -> None:

            nonlocal current_name, current_details, current_tech

            if not current_name and not current_details and not current_tech:

                return



            name = current_name or (current_details[0] if current_details else "")

            details = current_details if current_name else current_details[1:]

            entry = name



            if details:

                entry = f"{entry} -- {' '.join(details)}"



            if current_tech:

                entry = f"{entry} | Tech: {', '.join(self._dedupe_preserve_order(current_tech))}"



            if entry:

                grouped.append(entry)



            current_name = ""

            current_details = []

            current_tech = []



        for line in cleaned_lines:

            lowered = line.lower()



            if self._looks_like_project_header(line):

                flush_project()

                current_name = line

                continue



            if lowered.startswith(("tech:", "tools:")):

                tech_text = line.split(":", 1)[1] if ":" in line else line

                parts = [part.strip() for part in re.split(r"[,/|]", tech_text) if part.strip()]

                current_tech.extend(parts)

                continue



            if not current_name and not current_details:

                current_name = line

            else:

                current_details.append(line)



        flush_project()

        return self._dedupe_preserve_order(grouped)



    def _split_project_chunks(self, line: str) -> list[str]:

        cleaned = self._clean_line(line)

        if not cleaned:

            return []



        url_header_re = re.compile(r"([^|\n]{2,220})\|\s*((?:https?://|www\.)[^\s|•]+)", re.IGNORECASE)

        matches = list(url_header_re.finditer(cleaned))



        if len(matches) <= 1:

            return [cleaned]



        boundaries: list[int] = [0]



        first_header = self._clean_line(matches[0].group(1))

        _, first_trailing_name = self._split_tech_payload(first_header)

        if first_trailing_name:

            first_offset = first_header.rfind(first_trailing_name)

            if first_offset > 0:

                boundaries.append(matches[0].start(1) + first_offset)



        for match in matches[1:]:

            boundary = match.start(1)

            possible_header = self._clean_line(match.group(1))

            _, trailing_name = self._split_tech_payload(possible_header)

            if trailing_name:

                name_offset = possible_header.rfind(trailing_name)

                if name_offset >= 0:

                    boundary = match.start(1) + name_offset



            if boundary < boundaries[-1]:

                boundary = boundaries[-1]

            boundaries.append(boundary)



        boundaries.append(len(cleaned))



        chunks: list[str] = []

        for idx in range(len(boundaries) - 1):

            start = boundaries[idx]

            end = boundaries[idx + 1]

            chunk = cleaned[start:end].strip(" |")

            if chunk:

                chunks.append(chunk)



        return chunks or [cleaned]



    def _clean_line(self, line: str) -> str:

        return re.sub(r"\s+", " ", line).strip(" |-•")



    def _normalize_skill_name(self, raw: str) -> str:

        key = raw.lower().strip()

        return CANONICAL_SKILL_NAMES.get(key, raw.strip())



    def _normalize_url(self, value: str | None) -> str | None:

        if not value:

            return None



        cleaned = value.strip().strip(".,;|>")

        cleaned = cleaned.lstrip("<(")

        if not cleaned:

            return None



        if cleaned.lower().startswith("www."):

            cleaned = f"https://{cleaned}"

        elif not re.match(r"(?i)^https?://", cleaned):

            if re.match(r"(?i)^[a-z0-9][a-z0-9.-]+\.[a-z]{2,}(?:/[^\s]*)?$", cleaned):

                cleaned = f"https://{cleaned}"



        return cleaned



    def _is_github_profile_url(self, value: str | None) -> bool:

        if not value:

            return False

        parsed = urlparse(value)

        if "github.com" not in parsed.netloc.lower():

            return False

        segments = [segment for segment in parsed.path.split("/") if segment]

        return len(segments) == 1



    def _extract_url_candidates(self, text: str) -> list[str]:

        candidates = re.findall(

            r"(?i)(?:https?://|www\.)?[a-z0-9][a-z0-9.-]+\.[a-z]{2,}(?:/[^\s|•,)]*)?",

            str(text or ""),

        )

        normalized: list[str] = []

        for candidate in candidates:

            url = self._normalize_url(candidate)

            if url:

                normalized.append(url)

        return self._dedupe_preserve_order(normalized)



    def _is_contact_profile_line(self, text: str) -> bool:

        cleaned = self._clean_line(text)

        if not cleaned:

            return False



        lowered = cleaned.lower()

        if EMAIL_REGEX.search(cleaned) or PHONE_REGEX.search(cleaned):

            return True



        project_markers = (

            "project",

            "capstone",

            "final year",

            "internship project",

            "tech:",

            "tools:",

        )

        has_project_marker = any(marker in lowered for marker in project_markers)



        urls = self._extract_url_candidates(cleaned)

        has_linkedin_url = any("linkedin.com" in url.lower() for url in urls)

        has_github_profile = any(self._is_github_profile_url(url) for url in urls)

        has_github_repo = any("github.com" in url.lower() and not self._is_github_profile_url(url) for url in urls)



        if has_linkedin_url and not has_project_marker:

            return True



        if has_github_profile and not has_github_repo and not has_project_marker:

            return True



        profile_tokens = ("linkedin", "github", "portfolio", "contact", "phone", "email")

        token_hits = sum(1 for token in profile_tokens if token in lowered)

        if token_hits >= 2 and not has_project_marker:

            return True



        return False



    # ---------------- PERSONAL INFO ---------------- #



    def _extract_personal_info(self, text: str) -> PersonalInfo:

        info = PersonalInfo()



        info.email = (EMAIL_REGEX.search(text) or [None])[0]

        info.phone = (PHONE_REGEX.search(text) or [None])[0]



        labeled_pattern = re.compile(

            r"(?i)\b(portfolio|linkedin|github)\b\s*[-:|]?\s*([a-z0-9./:_\-]+\.[a-z]{2,}[^\s|•]*)"

        )

        lines = self._iter_resume_lines(text)



        for line in lines[:50]:

            for match in labeled_pattern.finditer(line):

                label = match.group(1).lower()

                url_value = self._normalize_url(match.group(2))

                if not url_value:

                    continue



                if label == "portfolio" and not info.portfolio:

                    info.portfolio = url_value

                elif label == "linkedin" and not info.linkedin:

                    info.linkedin = url_value

                elif label == "github":

                    if not info.github:

                        info.github = url_value

                    elif self._is_github_profile_url(url_value) and not self._is_github_profile_url(info.github):

                        info.github = url_value



        urls = [self._normalize_url(url) for url in URL_REGEX.findall(text)]

        for url in [item for item in urls if item]:

            lowered = url.lower()

            if "linkedin.com" in lowered and not info.linkedin:

                info.linkedin = url

                continue



            if "github.com" in lowered:

                if not info.github:

                    info.github = url

                elif self._is_github_profile_url(url) and not self._is_github_profile_url(info.github):

                    info.github = url

                continue



            if not info.portfolio:

                info.portfolio = url



        ignored_headings = {

            "professional summary",

            "experience",

            "technical skills",

            "projects",

            "education",

            "certifications",

            "skills",

        }

        for line in lines[:30]:

            normalized = self._normalize_heading(line)

            if normalized in ignored_headings:

                continue

            if self._detect_section_header(line):

                continue

            if EMAIL_REGEX.search(line) or PHONE_REGEX.search(line) or URL_REGEX.search(line):

                continue

            if ":" in line and len(line.split()) > 4:

                continue

            if len(line.split()) <= 7 and not any(char.isdigit() for char in line):

                info.name = line

                break



        return info



    def _extract_professional_summary(self, text: str) -> str:

        lines = self._extract_section_lines(text, "summary")

        if not lines:

            return ""



        merged = self._clean_line(" ".join(lines))

        if not merged:

            return ""



        merged = re.sub(r"\s+([,.;:])", r"\1", merged)

        sentences = self._split_sentences(merged)

        if not sentences:

            return merged[:800]



        return " ".join(sentences[:4]).strip()[:800]



    # ---------------- SECTION ---------------- #



    def _extract_section_lines(self, text: str, section_name: str) -> list[str]:

        lines = self._iter_resume_lines(text)

        current_section: str | None = None

        section_lines: list[str] = []



        for line in lines:

            detected_section, inline_payload = self._match_header_with_payload(line)

            if detected_section:

                current_section = detected_section

                if detected_section == section_name and inline_payload:

                    section_lines.append(inline_payload)

                continue



            if current_section == section_name:

                cleaned = self._clean_line(line)

                if cleaned:

                    section_lines.append(cleaned)



        if section_lines:

            return self._dedupe_preserve_order(section_lines)



        return self._infer_section_lines_from_global(lines, section_name)



    def _split_skills(self, lines: list[str]) -> list[str]:

        skills: list[str] = []



        for line in lines:

            cleaned = self._clean_line(line)

            if not cleaned:

                continue



            cleaned = cleaned.replace("●", ",").replace("•", ",")

            comma_segments = [segment.strip() for segment in cleaned.split(",") if segment.strip()]



            for segment in comma_segments:

                lowered_segment = segment.lower()

                for label in SKILL_LABEL_PREFIXES:

                    if re.match(rf"^{re.escape(label)}\s*:", lowered_segment):

                        _, segment = segment.split(":", 1)

                        segment = segment.strip()

                        break



                if not segment:

                    continue



                for part in re.split(r"[|/]", segment):

                    token = self._clean_line(part)

                    if not token:

                        continue

                    if len(token) > 40:

                        continue

                    if len(token.split()) > 5:

                        continue

                    skills.append(token)



        return self._dedupe_preserve_order(skills)



    # ---------------- SKILLS ---------------- #



    def _extract_skills(self, text: str) -> dict:

        normalized = text.lower()

        tokens: list[str] = []



        skill_lines = self._extract_section_lines(text, "skills")

        tokens.extend(self._split_skills(skill_lines))



        skill_source_text = " ".join(skill_lines).lower() if skill_lines else normalized



        for skill in SKILL_KEYWORDS:

            if re.search(rf"(?<![a-z0-9]){re.escape(skill)}(?![a-z0-9])", skill_source_text):

                tokens.append(skill)



        categorized = {k: [] for k in SKILL_CATEGORY_KEYWORDS}

        categorized["Core"] = []



        for t in tokens:

            candidate = self._clean_line(t)

            if not candidate:

                continue

            if len(candidate) > 40 or len(candidate.split()) > 5:

                continue



            assigned = False

            for cat, vals in SKILL_CATEGORY_KEYWORDS.items():

                if candidate.lower() in vals:

                    categorized[cat].append(self._normalize_skill_name(candidate))

                    assigned = True

                    break

            if not assigned:

                categorized["Core"].append(self._normalize_skill_name(candidate))



        output: dict[str, list[str]] = {}

        for category, values in categorized.items():

            deduped = self._dedupe_preserve_order(values)

            if deduped:

                output[category] = deduped



        return output



    # ---------------- EXPERIENCE ---------------- #



    def _extract_experience_entries(self, text: str) -> list[ExperienceEntry]:

        lines = self._extract_section_lines(text, "experience")

        lines = self._group_experience_lines(lines)

        entries = []



        for line in lines:

            cleaned = self._clean_line(line)

            if not cleaned:

                continue



            entry = ExperienceEntry()



            header, details = (cleaned.split(" -- ", 1) + [""])[:2] if " -- " in cleaned else (cleaned, "")



            date = DATE_RANGE_REGEX.search(header)

            if date:

                entry.duration = DurationRange(start=date.group(1), end=date.group(2))

                header = DATE_RANGE_REGEX.sub("", header).strip(" ,|-")



            parts = [part.strip() for part in re.split(r"\|| at ", header) if part.strip()]



            if len(parts) >= 2:

                entry.title = parts[0].strip()

                entry.company = parts[1].strip()

            else:

                entry.title = header



            extra_parts = parts[2:] if len(parts) > 2 else []

            detail_fragments: list[str] = [details] if details else []

            for extra in extra_parts:

                if URL_REGEX.search(extra) and not entry.website:

                    url_match = URL_REGEX.search(extra)

                    if url_match:

                        entry.website = url_match.group(0)

                    extra = URL_REGEX.sub("", extra).strip(" ,|-•")



                if extra:

                    detail_fragments.append(extra)



            detail_text = " ".join(fragment for fragment in detail_fragments if fragment).strip()

            if detail_text:

                tools_match = re.search(r"(?i)tools?\s*:\s*(.+)$", detail_text)

                if tools_match:

                    tools_text = tools_match.group(1)

                    detail_text = re.sub(r"(?i)tools?\s*:\s*.+$", "", detail_text).strip(" ,|-•")

                    tools = [self._clean_line(item) for item in re.split(r"[,/|]", tools_text) if self._clean_line(item)]

                    entry.tools_used = self._dedupe_preserve_order([self._normalize_skill_name(item) for item in tools])[:16]



                bullets = [self._clean_line(item) for item in re.split(r"[●•]", detail_text) if self._clean_line(item)]

                if bullets:

                    entry.responsibilities = self._dedupe_preserve_order(bullets)[:8]

                else:

                    entry.responsibilities = self._split_sentences(detail_text)[:8]



            if not entry.title and detail_text:

                entry.title = detail_text



            entries.append(entry)



        return entries[:10]



    # ---------------- PROJECTS ---------------- #



    def _extract_project_entries(self, text: str) -> list[ProjectEntry]:

        lines = self._extract_section_lines(text, "projects")

        lines = self._group_project_lines(lines)

        projects: list[ProjectEntry] = []



        candidate_lines: list[str] = []

        for line in lines:

            candidate_lines.extend(self._split_project_chunks(line))



        for line in candidate_lines:

            cleaned = self._clean_line(line)

            if not cleaned:

                continue



            if self._is_contact_profile_line(cleaned):

                continue



            link_match = URL_REGEX.search(cleaned)

            if (

                not link_match

                and projects

                and (

                    cleaned.startswith(("●", "•"))

                    or cleaned.lower().startswith(DETAIL_LINE_PREFIXES)

                    or cleaned.lower().startswith(("tech:", "tools:"))

                    or len(cleaned.split()) > 12

                )

            ):

                last_project = projects[-1]

                tech_values, _ = self._split_tech_payload(cleaned)

                if tech_values:

                    last_project.tech_stack = self._dedupe_preserve_order(last_project.tech_stack + tech_values)[:18]



                tech_marker = re.search(r"(?i)\b(?:tech|tools?)\s*:", cleaned)

                detail_text = cleaned[: tech_marker.start()].strip(" ,|-") if tech_marker else cleaned

                detail_text = re.sub(r"^[●•]\s*", "", detail_text).strip()



                if detail_text:

                    existing_description = (last_project.description or "").strip()

                    last_project.description = f"{existing_description} {detail_text}".strip()

                    last_project.description = last_project.description.replace(" -- ", " ").strip()

                    last_project.responsibilities = self._split_sentences(last_project.description)[:8]



                continue



            project = ProjectEntry()

            details = ""

            if link_match:

                project.link = self._normalize_url(link_match.group(0))



            project_header = cleaned

            if link_match:

                before_link = cleaned[: link_match.start()].strip(" |-")

                after_link = cleaned[link_match.end() :].strip(" |-")

                project_header = before_link

                details = after_link



            project_header = re.split(r"[●•]", project_header)[-1].strip(" |-")



            if " -- " in project_header:

                name_part, inline_details = project_header.split(" -- ", 1)

                details = f"{inline_details} {details}".strip()

            else:

                name_part = project_header



            if self._is_contact_profile_line(name_part):

                continue



            prefixed_tech, prefixed_name = self._split_tech_payload(name_part)

            if prefixed_tech:

                project.tech_stack = self._dedupe_preserve_order(project.tech_stack + prefixed_tech)[:18]

            if prefixed_name:

                name_part = prefixed_name



            detail_tech_marker = re.search(r"(?i)\b(?:tech|tools?)\s*:", details)

            if detail_tech_marker:

                tech_text = details[detail_tech_marker.start() :]

                details = details[: detail_tech_marker.start()].strip(" ,|-")

                tech_parts, trailing_name = self._split_tech_payload(tech_text)

                if tech_parts:

                    project.tech_stack = self._dedupe_preserve_order(project.tech_stack + tech_parts)[:18]

                if trailing_name and (not name_part or name_part.lower().startswith(("tech:", "tools:"))):

                    name_part = trailing_name



            if not project.tech_stack:

                inferred_tech = []

                no_url_text = URL_REGEX.sub(" ", cleaned.lower())

                for known in sorted(SKILL_KEYWORDS, key=len, reverse=True):

                    if known == "github":

                        continue

                    if re.search(rf"(?<![a-z0-9]){re.escape(known)}(?![a-z0-9])", no_url_text):

                        inferred_tech.append(self._normalize_skill_name(known))

                project.tech_stack = self._dedupe_preserve_order(inferred_tech)[:18]



            project.name = name_part.strip()

            project.description = details.strip()

            project.description = project.description.replace(" -- ", " ").strip()



            if len(project.name) <= 1 and project.description:

                first_sentence = self._split_sentences(project.description)

                if first_sentence:

                    project.name = first_sentence[0][:120]



            if details:

                project.responsibilities = self._split_sentences(details)[:8]



            if project.name or project.description or project.link or project.tech_stack:

                projects.append(project)



        return projects[:12]



    # ---------------- EDUCATION ---------------- #



    def _parse_education_segment(self, segment: str) -> EducationEntry | None:

        cleaned = self._clean_line(segment)

        if not cleaned:

            return None



        entry = EducationEntry()

        parts = [self._clean_line(part) for part in cleaned.split("|") if self._clean_line(part)]

        primary = parts[0] if parts else cleaned



        institution_match = re.search(

            r"([A-Z][A-Za-z0-9.&'\-/]*(?:\s+[A-Z][A-Za-z0-9.&'\-/]*){0,2}\s+(?:University|College|Institute|School|Polytechnic|Academy)[^|]*)",

            primary,

        )

        if institution_match:

            institution_value = self._clean_line(institution_match.group(1))

            degree_value = self._clean_line(primary.replace(institution_match.group(1), " "))



            institution_tokens = institution_value.split()

            degree_tokens = degree_value.split() if degree_value else []

            domain_prefix_tokens = {

                "learning",

                "mechanical",

                "computer",

                "artificial",

                "electrical",

                "electronics",

                "civil",

                "information",

                "technology",

                "science",

                "engineering",

            }



            moved_tokens: list[str] = []



            def is_institution_starter(token: str) -> bool:

                stripped = token.strip(".,")

                lowered = stripped.lower()

                if lowered in {"government", "govt", "university", "college", "institute", "school", "polytechnic", "academy"}:

                    return True

                return bool(re.search(r"[A-Z]\.", stripped))



            should_rebalance = (

                institution_tokens

                and (

                    (degree_value or "").lower().endswith((" in", " &", " and"))

                    or len(degree_tokens) <= 4

                    or institution_tokens[0].strip(".,").lower() in domain_prefix_tokens

                )

            )



            if should_rebalance:

                while institution_tokens and not is_institution_starter(institution_tokens[0]) and len(moved_tokens) < 4:

                    moved_tokens.append(institution_tokens.pop(0))



                if moved_tokens:

                    degree_value = self._clean_line(f"{degree_value} {' '.join(moved_tokens)}")

                    institution_value = self._clean_line(" ".join(institution_tokens))



            entry.institution = institution_value

            entry.degree = degree_value or primary

        else:

            entry.degree = primary



        if entry.degree:

            entry.degree = re.sub(

                r"(?i)^\s*(?:\b(?:\d{4}|(?:jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)\s*\d{4})\b\s*(?:to|-|–)\s*)+",

                "",

                entry.degree,

            ).strip(" ,|-")



        if entry.institution and entry.degree:

            institution_lower = entry.institution.lower()

            if institution_lower.startswith(("school", "college", "university", "institute", "polytechnic", "academy")):

                degree_tokens = entry.degree.split()

                moved_tokens: list[str] = []

                while degree_tokens and len(moved_tokens) < 3:

                    token = degree_tokens[-1]

                    if token.endswith(".") or token.istitle():

                        moved_tokens.insert(0, degree_tokens.pop())

                        continue

                    break



                if moved_tokens:

                    remaining_degree = self._clean_line(" ".join(degree_tokens))

                    if remaining_degree and any(keyword in remaining_degree.lower() for keyword in EDUCATION_KEYWORDS):

                        entry.degree = remaining_degree

                        entry.institution = self._clean_line(f"{' '.join(moved_tokens)} {entry.institution}")



        for part in parts[1:]:

            lowered = part.lower()



            if not entry.institution and any(keyword in lowered for keyword in INSTITUTION_KEYWORDS):

                entry.institution = part



            if not entry.cgpa and re.search(r"(?i)\bcgpa\b|\bgpa\b", part):

                entry.cgpa = part



            if not entry.percentage and ("%" in part or "percentage" in lowered):

                entry.percentage = part



        aggregate = " | ".join(parts) if parts else cleaned

        date_range = DATE_RANGE_REGEX.search(aggregate)

        if date_range:

            entry.year = f"{date_range.group(1)} to {date_range.group(2)}"

        else:

            month_year = MONTH_YEAR_TOKEN_RE.search(aggregate)

            if month_year:

                entry.year = month_year.group(0)

            else:

                year_match = YEAR_TOKEN_RE.search(aggregate)

                if year_match:

                    entry.year = year_match.group(0)



        return entry



    def _extract_education_entries(self, text: str) -> list[EducationEntry]:

        lines = self._extract_section_lines(text, "education")

        section_text = self._clean_line(" ".join(lines))

        bullet_segments = [

            self._clean_line(segment)

            for segment in re.split(r"\s*[●•]\s*", section_text)

            if self._clean_line(segment)

        ]



        if len(bullet_segments) >= 2:

            lines = bullet_segments

        else:

            lines = self._group_education_lines(lines)



        result: list[EducationEntry] = []



        for line in lines:

            entry = self._parse_education_segment(line)

            if not entry:

                continue



            if entry.degree or entry.institution or entry.cgpa or entry.percentage or entry.year:

                result.append(entry)



        return result[:8]



    # ---------------- CERTIFICATIONS ---------------- #



    def _extract_certifications(self, text: str) -> list[CertificationEntry]:

        lines = self._extract_section_lines(text, "certifications")

        segments: list[str] = []

        for line in lines:

            split_items = [

                self._clean_line(item)

                for item in re.split(r"[●•]", line)

                if self._clean_line(item)

            ]

            segments.extend(split_items if split_items else [line])



        deduped = self._dedupe_preserve_order(segments)

        return [CertificationEntry(name=l) for l in deduped[:12]]



    # ---------------- MAIN ---------------- #



    def _preprocess_resume_text(self, text: str) -> str:

        # Canonical line-oriented text improves both heuristic parsing and chunked LLM extraction.

        lines = self._iter_resume_lines(text)

        if not lines:

            return self._normalize_extracted_text(text)

        return "\n".join(lines)



    def extract_with_regex(self, text: str) -> ResumeParsedData:

        return ResumeParsedData(

            personal_info=self._extract_personal_info(text),

            professional_summary=self._extract_professional_summary(text),

            skills=self._extract_skills(text),

            experience=self._extract_experience_entries(text),

            projects=self._extract_project_entries(text),

            education=self._extract_education_entries(text),

            certifications=self._extract_certifications(text),

        )



    def _resume_json_schema_template(self) -> str:

        return """{

  "name": "",

  "email": "",

  "phone": "",

  "summary": "",

  "personal_info": {

    "name": "",

    "title": "",

    "email": "",

    "phone": "",

    "location": "",

    "linkedin": "",

    "github": "",

    "portfolio": ""

  },

  "skills": [""],

  "skillsByCategory": {

    "languages": [""],

    "frameworks": [""],

    "databases": [""],

    "tools": [""],

    "cloud": [""],

    "ai_technologies": [""]

  },

  "education": [

    {

      "degree": "",

      "institution": "",

      "year": "",

      "grade": "",

      "gpa": "",

      "specialization": ""

    }

  ],

  "experience": [

    {

      "company": "",

      "role": "",

      "title": "",

      "location": "",

      "duration": "",

      "responsibilities": [""],

      "bullets": [""],

      "tools_used": [""]

    }

  ],

  "projects": [

    {

      "name": "",

      "description": "",

      "link": "",

      "tech_stack": [""],

      "highlights": [""]

    }

  ],

  "certifications": [

    {

      "name": "",

      "issuer": "",

      "organization": "",

      "year": "",

      "date": "",

      "duration": ""

    }

  ]

}"""



    def _build_resume_parse_prompt(

        self,

        resume_text: str,

        *,

        mode: str,

        seed_json: dict[str, Any] | None = None,

    ) -> str:

        schema = self._resume_json_schema_template()



        mode_guidance = {

            "full": (

                "Parse the entire resume. Resume layout can be single-column, two-column, heavily styled, "

                "or have merged text blocks from PDF extraction. Infer section boundaries even when headings vary."

            ),

            "chunk": (

                "Parse this partial resume chunk. Extract whatever is present in this chunk only. "

                "Do not invent missing fields from other chunks."

            ),

            "consolidate": (

                "You are given candidate extracted JSON from multiple passes. Validate against resume text and "

                "produce a single merged final JSON with best coverage and no hallucinations."

            ),

        }.get(mode, "Parse the resume text into structured JSON.")



        seed_block = ""

        if seed_json:

            seed_text = json.dumps(seed_json, ensure_ascii=True)

            if len(seed_text) > 14000:

                seed_text = seed_text[:14000]

            seed_block = f"\nCandidate extracted JSON from previous passes:\n{seed_text}\n"



        return f"""

You are an expert resume information extractor.

{mode_guidance}



Return ONLY valid JSON following this schema exactly and no additional text:

{schema}



Rules:

- Use empty string for missing scalar values.

- Use empty arrays for missing list values.

- Preserve factual values only from input text; never hallucinate.

- Normalize section variants (example: Employment History -> experience, Core Competencies -> skills).

- Capture maximum details when present: responsibilities, tech stacks, durations, links, certifications, and education details.

- Deduplicate skills and list items.

- If details are present inline after a header (example: "Skills: Python, FastAPI"), capture them.

{seed_block}

Resume text:

{resume_text}

"""



    async def parse_resume_json(

        self,

        resume_text: str,

        *,

        mode: str = "full",

        seed_json: dict[str, Any] | None = None,

    ) -> dict[str, Any] | None:

        prompt = self._build_resume_parse_prompt(resume_text, mode=mode, seed_json=seed_json)

        base_timeout = max(4, settings.resume_parse_llm_timeout_seconds)

        full_cap = min(settings.ollama_timeout_seconds, 9)

        fast_cap = min(settings.ollama_fast_timeout_seconds, 7)



        if mode == "full":

            timeout_seconds = max(5, min(full_cap, base_timeout + 1))

            retries = 1

            temperature = 0.2

        elif mode == "consolidate":

            timeout_seconds = max(4, min(fast_cap, base_timeout))

            retries = 1

            temperature = 0.1

        else:

            timeout_seconds = max(4, min(fast_cap, max(3, base_timeout - 1)))

            retries = 1

            temperature = 0.2



        try:

            data = await ollama_client.generate_json(

                prompt=prompt,

                temperature=temperature,

                timeout_seconds=timeout_seconds,

                max_retries=retries,

            )

            return data if isinstance(data, dict) else None

        except Exception:

            return None



    def _coerce_string_list(self, value: Any, limit: int = 64) -> list[str]:

        if isinstance(value, str):

            raw_items = [value]

        elif isinstance(value, list):

            raw_items = [str(item or "") for item in value]

        else:

            return []



        cleaned_items = [self._clean_line(item) for item in raw_items if self._clean_line(item)]

        return self._dedupe_preserve_order(cleaned_items)[:limit]



    def _merge_unique_values(self, existing: list[str], incoming: list[str], limit: int = 64) -> list[str]:

        return self._dedupe_preserve_order([*existing, *incoming])[:limit]



    def _entry_identity(self, entry: dict[str, Any], key_fields: tuple[str, ...]) -> str:

        values: list[str] = []



        for field in key_fields:

            value = entry.get(field)

            if isinstance(value, list):

                normalized = "|".join(self._coerce_string_list(value, limit=24)).lower()

            elif isinstance(value, dict):

                normalized = json.dumps(value, ensure_ascii=True, sort_keys=True).lower()

            else:

                normalized = self._clean_line(str(value or "")).lower()

            if normalized:

                values.append(normalized)



        if values:

            return "::".join(values)



        return json.dumps(entry, ensure_ascii=True, sort_keys=True).lower()



    def _merge_entry_list(

        self,

        target: list[dict[str, Any]],

        incoming: Any,

        *,

        key_fields: tuple[str, ...],

        limit: int,

    ) -> None:

        if not isinstance(incoming, list):

            return



        seen = {self._entry_identity(item, key_fields) for item in target if isinstance(item, dict)}



        for item in incoming:

            if not isinstance(item, dict):

                continue

            identity = self._entry_identity(item, key_fields)

            if identity in seen:

                continue

            seen.add(identity)

            target.append(item)

            if len(target) >= limit:

                break



    def _merge_skills_payload(self, merged_by_category: dict[str, list[str]], payload: dict[str, Any]) -> None:

        skills_by_category = payload.get("skillsByCategory")

        if isinstance(skills_by_category, dict):

            for category, values in skills_by_category.items():

                category_name = self._clean_line(str(category or "")) or "Core"

                merged_by_category.setdefault(category_name, [])

                merged_by_category[category_name] = self._merge_unique_values(

                    merged_by_category[category_name],

                    [self._normalize_skill_name(item) for item in self._coerce_string_list(values, limit=32)],

                    limit=48,

                )



        skills = payload.get("skills")

        if isinstance(skills, dict):

            for category, values in skills.items():

                category_name = self._clean_line(str(category or "")) or "Core"

                merged_by_category.setdefault(category_name, [])

                merged_by_category[category_name] = self._merge_unique_values(

                    merged_by_category[category_name],

                    [self._normalize_skill_name(item) for item in self._coerce_string_list(values, limit=32)],

                    limit=48,

                )

        else:

            merged_by_category.setdefault("Core", [])

            merged_by_category["Core"] = self._merge_unique_values(

                merged_by_category["Core"],

                [self._normalize_skill_name(item) for item in self._coerce_string_list(skills, limit=48)],

                limit=64,

            )



    def _split_resume_text_chunks(self, resume_text: str) -> list[str]:

        lines = self._iter_resume_lines(resume_text)

        if not lines:

            return []



        chunks: list[str] = []

        current_lines: list[str] = []

        current_chars = 0



        for line in lines:

            line_chars = len(line) + 1



            if current_lines and current_chars + line_chars > LLM_CHUNK_SIZE_CHARS:

                chunks.append("\n".join(current_lines))

                if len(chunks) >= LLM_MAX_CHUNKS:

                    return chunks



                overlap_lines: list[str] = []

                overlap_chars = 0

                for existing in reversed(current_lines):

                    required = len(existing) + 1

                    if overlap_chars + required > LLM_CHUNK_OVERLAP_CHARS:

                        break

                    overlap_lines.insert(0, existing)

                    overlap_chars += required



                current_lines = overlap_lines

                current_chars = sum(len(item) + 1 for item in current_lines)



            current_lines.append(line)

            current_chars += line_chars



        if current_lines and len(chunks) < LLM_MAX_CHUNKS:

            chunks.append("\n".join(current_lines))



        return chunks

    async def _parse_resume_json_chunks(

        self,

        resume_text: str,

        *,

        max_chunks: int,

        deadline_monotonic: float,

    ) -> list[dict[str, Any]]:

        chunks = self._split_resume_text_chunks(resume_text)

        payloads: list[dict[str, Any]] = []



        for chunk in chunks[:max_chunks]:

            if time.monotonic() >= deadline_monotonic:

                break



            data = await self.parse_resume_json(chunk, mode="chunk")

            if isinstance(data, dict):

                payloads.append(data)



        return payloads



    def _merge_llm_json_payloads(self, payloads: list[dict[str, Any]]) -> dict[str, Any]:

        merged: dict[str, Any] = {

            "personal_info": {},

            "summary": "",

            "skillsByCategory": {},

            "skills": [],

            "experience": [],

            "projects": [],

            "education": [],

            "certifications": [],

        }



        personal_fields = ("name", "title", "email", "phone", "location", "linkedin", "github", "portfolio")



        for payload in payloads:

            if not isinstance(payload, dict):

                continue



            personal = payload.get("personal_info") if isinstance(payload.get("personal_info"), dict) else {}

            for field in personal_fields:

                candidates = [personal.get(field), payload.get(field)]

                for value in candidates:

                    cleaned = self._clean_line(str(value or ""))

                    if not cleaned:

                        continue

                    current = merged["personal_info"].get(field, "")

                    if not current or (field == "name" and len(cleaned) > len(current)):

                        merged["personal_info"][field] = cleaned

                        break



            summary = self._clean_line(str(payload.get("summary") or payload.get("professional_summary") or ""))

            if len(summary.split()) > len(str(merged["summary"]).split()):

                merged["summary"] = summary



            self._merge_skills_payload(merged["skillsByCategory"], payload)



            self._merge_entry_list(

                merged["experience"],

                payload.get("experience"),

                key_fields=("company", "title", "role", "duration"),

                limit=14,

            )

            self._merge_entry_list(

                merged["projects"],

                payload.get("projects"),

                key_fields=("name", "link", "description"),

                limit=14,

            )

            self._merge_entry_list(

                merged["education"],

                payload.get("education"),

                key_fields=("degree", "institution", "year", "gpa", "grade"),

                limit=10,

            )

            self._merge_entry_list(

                merged["certifications"],

                payload.get("certifications"),

                key_fields=("name", "issuer", "organization", "year", "date"),

                limit=14,

            )



        merged["skillsByCategory"] = {

            category: values

            for category, values in merged["skillsByCategory"].items()

            if values

        }

        merged["skills"] = [

            item

            for values in merged["skillsByCategory"].values()

            for item in values

        ]



        return merged



    def _map_llm_payload(self, data: dict[str, Any]) -> dict[str, Any]:

        personal = data.get("personal_info") if isinstance(data.get("personal_info"), dict) else {}

        if not personal.get("name") and data.get("name"):

            personal["name"] = data.get("name")

        if not personal.get("email") and data.get("email"):

            personal["email"] = data.get("email")

        if not personal.get("phone") and data.get("phone"):

            personal["phone"] = data.get("phone")



        skills = data.get("skillsByCategory") if isinstance(data.get("skillsByCategory"), dict) else data.get("skills", [])



        experience: list[dict[str, Any]] = []

        raw_experience = data.get("experience") if isinstance(data.get("experience"), list) else []

        for item in raw_experience:

            if not isinstance(item, dict):

                continue

            normalized = dict(item)

            if not normalized.get("title") and normalized.get("role"):

                normalized["title"] = normalized.get("role")

            if not normalized.get("responsibilities") and isinstance(normalized.get("bullets"), list):

                normalized["responsibilities"] = normalized.get("bullets")

            experience.append(normalized)



        education: list[dict[str, Any]] = []

        raw_education = data.get("education") if isinstance(data.get("education"), list) else []

        for item in raw_education:

            if not isinstance(item, dict):

                continue

            normalized = dict(item)

            if not normalized.get("percentage") and normalized.get("grade"):

                normalized["percentage"] = normalized.get("grade")

            if not normalized.get("cgpa") and normalized.get("gpa"):

                normalized["cgpa"] = normalized.get("gpa")

            education.append(normalized)



        certifications: list[dict[str, Any]] = []

        raw_certifications = data.get("certifications") if isinstance(data.get("certifications"), list) else []

        for item in raw_certifications:

            if not isinstance(item, dict):

                continue

            normalized = dict(item)

            if not normalized.get("organization") and normalized.get("issuer"):

                normalized["organization"] = normalized.get("issuer")

            if not normalized.get("duration"):

                normalized["duration"] = normalized.get("year") or normalized.get("date")

            certifications.append(normalized)



        projects: list[dict[str, Any]] = []

        raw_projects = data.get("projects") if isinstance(data.get("projects"), list) else []

        for item in raw_projects:

            if not isinstance(item, dict):

                continue

            normalized = dict(item)

            if not normalized.get("responsibilities") and isinstance(normalized.get("highlights"), list):

                normalized["responsibilities"] = normalized.get("highlights")

            if not normalized.get("tech_stack") and isinstance(normalized.get("technologies"), list):

                normalized["tech_stack"] = normalized.get("technologies")

            projects.append(normalized)



        return {

            "personal_info": personal,

            "professional_summary": data.get("summary") or "",

            "skills": skills,

            "experience": experience,

            "projects": projects,

            "education": education,

            "certifications": certifications,

        }



    def _has_useful_summary(self, summary: str) -> bool:

        return len((summary or "").split()) >= 8



    def _has_useful_skills(self, skills: dict[str, list[str]]) -> bool:

        if not isinstance(skills, dict):

            return False

        return any(items for items in skills.values())



    def _has_useful_experience(self, entries: list[ExperienceEntry]) -> bool:

        for entry in entries:

            if entry.title or entry.company:

                return True

            if entry.responsibilities:

                return True

        return False



    def _has_useful_projects(self, entries: list[ProjectEntry]) -> bool:

        for entry in entries:

            if entry.name or entry.description or entry.link:

                return True

            if entry.tech_stack:

                return True

        return False



    def _has_useful_education(self, entries: list[EducationEntry]) -> bool:

        for entry in entries:

            if entry.degree or entry.institution:

                return True

            if entry.year or entry.cgpa or entry.percentage:

                return True

        return False



    def _has_useful_certifications(self, entries: list[CertificationEntry]) -> bool:

        return any(entry.name for entry in entries)



    def _normalized_text_key(self, value: str | None) -> str:

        return self._normalize_heading(str(value or ""))



    def _looks_like_same_text(self, left: str | None, right: str | None) -> bool:

        left_key = self._normalized_text_key(left)

        right_key = self._normalized_text_key(right)

        if not left_key or not right_key:

            return False

        return left_key == right_key or left_key in right_key or right_key in left_key



    def _merge_skill_dicts(self, primary: dict[str, list[str]], fallback: dict[str, list[str]]) -> dict[str, list[str]]:

        merged: dict[str, list[str]] = {}



        for source in (primary, fallback):

            if not isinstance(source, dict):

                continue



            for category, values in source.items():

                category_name = self._clean_line(str(category or "")) or "Core"

                merged.setdefault(category_name, [])

                normalized_values = [

                    self._normalize_skill_name(value)

                    for value in self._coerce_string_list(values, limit=64)

                ]

                merged[category_name] = self._merge_unique_values(

                    merged[category_name],

                    normalized_values,

                    limit=64,

                )



        return {

            category: values

            for category, values in merged.items()

            if values

        }



    def _merge_duration(self, target: DurationRange, source: DurationRange) -> None:

        if not target.start and source.start:

            target.start = source.start

        if not target.end and source.end:

            target.end = source.end



    def _find_experience_match(self, entries: list[ExperienceEntry], candidate: ExperienceEntry) -> int | None:

        candidate_key = self._normalized_text_key(f"{candidate.title or ''} {candidate.company or ''}")



        for idx, entry in enumerate(entries):

            entry_key = self._normalized_text_key(f"{entry.title or ''} {entry.company or ''}")



            if candidate_key and entry_key and (candidate_key == entry_key or self._looks_like_same_text(candidate_key, entry_key)):

                return idx



            same_company = self._looks_like_same_text(entry.company, candidate.company)

            same_start = self._looks_like_same_text(entry.duration.start, candidate.duration.start)

            if same_company and same_start:

                return idx



        return None



    def _merge_experience_lists(

        self,

        primary: list[ExperienceEntry],

        fallback: list[ExperienceEntry],

    ) -> list[ExperienceEntry]:

        merged = [entry.model_copy(deep=True) for entry in primary]



        for fallback_entry in fallback:

            match_index = self._find_experience_match(merged, fallback_entry)

            if match_index is None:

                merged.append(fallback_entry.model_copy(deep=True))

                continue



            target = merged[match_index]

            if not target.title and fallback_entry.title:

                target.title = fallback_entry.title

            if not target.company and fallback_entry.company:

                target.company = fallback_entry.company

            if not target.location and fallback_entry.location:

                target.location = fallback_entry.location

            if not target.website and fallback_entry.website:

                target.website = fallback_entry.website

            self._merge_duration(target.duration, fallback_entry.duration)

            target.responsibilities = self._merge_unique_values(

                target.responsibilities,

                fallback_entry.responsibilities,

                limit=8,

            )

            target.tools_used = self._merge_unique_values(

                target.tools_used,

                fallback_entry.tools_used,

                limit=16,

            )



        return merged[:12]



    def _is_contact_like_project_entry(self, entry: ProjectEntry) -> bool:

        line = " | ".join(

            part

            for part in [entry.name or "", entry.link or "", entry.description or ""]

            if part

        )

        if not line:

            return False



        if self._is_contact_profile_line(line):

            has_project_signals = bool(entry.tech_stack or entry.responsibilities)

            if not has_project_signals and entry.name:

                has_project_signals = any(

                    marker in entry.name.lower()

                    for marker in ("project", "system", "platform", "assistant", "app", "portal", "engine")

                )



            if not has_project_signals:

                return True



        if entry.link and "github.com" in entry.link.lower() and self._is_github_profile_url(entry.link):

            return True



        return False



    def _find_project_match(self, entries: list[ProjectEntry], candidate: ProjectEntry) -> int | None:

        for idx, entry in enumerate(entries):

            if entry.link and candidate.link and self._looks_like_same_text(entry.link, candidate.link):

                return idx



            if self._looks_like_same_text(entry.name, candidate.name):

                return idx



        return None



    def _merge_project_lists(self, primary: list[ProjectEntry], fallback: list[ProjectEntry]) -> list[ProjectEntry]:

        merged = [entry.model_copy(deep=True) for entry in primary]



        for fallback_entry in fallback:

            match_index = self._find_project_match(merged, fallback_entry)

            if match_index is None:

                merged.append(fallback_entry.model_copy(deep=True))

                continue



            target = merged[match_index]

            if not target.name and fallback_entry.name:

                target.name = fallback_entry.name

            if not target.type and fallback_entry.type:

                target.type = fallback_entry.type

            if not target.link and fallback_entry.link:

                target.link = fallback_entry.link

            if not target.description and fallback_entry.description:

                target.description = fallback_entry.description

            target.responsibilities = self._merge_unique_values(

                target.responsibilities,

                fallback_entry.responsibilities,

                limit=8,

            )

            target.tech_stack = self._merge_unique_values(

                target.tech_stack,

                fallback_entry.tech_stack,

                limit=18,

            )



        filtered = [entry for entry in merged if not self._is_contact_like_project_entry(entry)]

        return filtered[:12]



    def _find_education_match(self, entries: list[EducationEntry], candidate: EducationEntry) -> int | None:

        candidate_key = self._normalized_text_key(f"{candidate.degree or ''} {candidate.institution or ''}")



        for idx, entry in enumerate(entries):

            entry_key = self._normalized_text_key(f"{entry.degree or ''} {entry.institution or ''}")



            if candidate_key and entry_key and (candidate_key == entry_key or self._looks_like_same_text(candidate_key, entry_key)):

                return idx



            same_degree = self._looks_like_same_text(entry.degree, candidate.degree)

            same_institution = self._looks_like_same_text(entry.institution, candidate.institution)

            if same_degree and same_institution:

                return idx



        return None



    def _merge_education_lists(self, primary: list[EducationEntry], fallback: list[EducationEntry]) -> list[EducationEntry]:

        merged = [entry.model_copy(deep=True) for entry in primary]



        for fallback_entry in fallback:

            match_index = self._find_education_match(merged, fallback_entry)

            if match_index is None:

                merged.append(fallback_entry.model_copy(deep=True))

                continue



            target = merged[match_index]

            if not target.degree and fallback_entry.degree:

                target.degree = fallback_entry.degree

            if not target.specialization and fallback_entry.specialization:

                target.specialization = fallback_entry.specialization

            if not target.institution and fallback_entry.institution:

                target.institution = fallback_entry.institution

            if not target.cgpa and fallback_entry.cgpa:

                target.cgpa = fallback_entry.cgpa

            if not target.percentage and fallback_entry.percentage:

                target.percentage = fallback_entry.percentage

            if not target.year and fallback_entry.year:

                target.year = fallback_entry.year

            self._merge_duration(target.duration, fallback_entry.duration)



        return merged[:8]



    def _find_certification_match(self, entries: list[CertificationEntry], candidate: CertificationEntry) -> int | None:

        for idx, entry in enumerate(entries):

            if self._looks_like_same_text(entry.name, candidate.name):

                return idx

        return None



    def _merge_certification_lists(

        self,

        primary: list[CertificationEntry],

        fallback: list[CertificationEntry],

    ) -> list[CertificationEntry]:

        merged = [entry.model_copy(deep=True) for entry in primary]



        for fallback_entry in fallback:

            match_index = self._find_certification_match(merged, fallback_entry)

            if match_index is None:

                merged.append(fallback_entry.model_copy(deep=True))

                continue



            target = merged[match_index]

            if not target.name and fallback_entry.name:

                target.name = fallback_entry.name

            if not target.organization and fallback_entry.organization:

                target.organization = fallback_entry.organization

            if not target.duration and fallback_entry.duration:

                target.duration = fallback_entry.duration

            if not target.type and fallback_entry.type:

                target.type = fallback_entry.type



        return merged[:10]



    def _payload_quality_score(self, data: dict[str, Any] | None) -> int:

        if not isinstance(data, dict):

            return 0



        try:

            parsed = ResumeParsedData(**self._map_llm_payload(data))

        except Exception:

            return 0



        score = 0

        if parsed.personal_info.name:

            score += 1

        if parsed.personal_info.email:

            score += 1

        if parsed.personal_info.phone:

            score += 1

        if self._has_useful_summary(parsed.professional_summary):

            score += 1

        if self._has_useful_skills(parsed.skills):

            score += 2

        if self._has_useful_experience(parsed.experience):

            score += 2

        if self._has_useful_projects(parsed.projects):

            score += 2

        if self._has_useful_education(parsed.education):

            score += 2

        if self._has_useful_certifications(parsed.certifications):

            score += 1



        return score



    def _normalize_output(self, data: dict[str, Any], fallback: ResumeParsedData) -> ResumeParsedData:

        candidate_data = self._map_llm_payload(data)

        parsed = ResumeParsedData(**candidate_data)



        if not parsed.personal_info.name and fallback.personal_info.name:

            parsed.personal_info.name = fallback.personal_info.name

        if not parsed.personal_info.email and fallback.personal_info.email:

            parsed.personal_info.email = fallback.personal_info.email

        if not parsed.personal_info.phone and fallback.personal_info.phone:

            parsed.personal_info.phone = fallback.personal_info.phone

        if not parsed.personal_info.linkedin and fallback.personal_info.linkedin:

            parsed.personal_info.linkedin = fallback.personal_info.linkedin

        if not parsed.personal_info.github and fallback.personal_info.github:

            parsed.personal_info.github = fallback.personal_info.github

        if not parsed.personal_info.portfolio and fallback.personal_info.portfolio:

            parsed.personal_info.portfolio = fallback.personal_info.portfolio



        if not self._has_useful_summary(parsed.professional_summary):

            parsed.professional_summary = fallback.professional_summary

        elif fallback.professional_summary and len(fallback.professional_summary.split()) > len(parsed.professional_summary.split()) + 10:

            parsed.professional_summary = fallback.professional_summary



        parsed.experience = self._merge_experience_lists(parsed.experience, fallback.experience)

        parsed.projects = self._merge_project_lists(parsed.projects, fallback.projects)

        parsed.education = self._merge_education_lists(parsed.education, fallback.education)

        parsed.certifications = self._merge_certification_lists(parsed.certifications, fallback.certifications)

        parsed.skills = self._merge_skill_dicts(parsed.skills, fallback.skills)



        return parsed



    def _validate_final_resume(self, parsed: ResumeParsedData) -> ResumeParsedData:

        validated = parsed.model_copy(deep=True)



        validated.skills = self._merge_skill_dicts(validated.skills, {})



        validated.experience = [

            entry

            for entry in validated.experience

            if entry.title or entry.company or entry.responsibilities

        ][:12]



        validated.projects = [

            entry

            for entry in validated.projects

            if not self._is_contact_like_project_entry(entry)

            and (entry.name or entry.description or entry.link or entry.tech_stack)

        ][:12]



        validated.education = [

            entry

            for entry in validated.education

            if entry.degree or entry.institution or entry.year or entry.cgpa or entry.percentage

        ][:8]



        validated.certifications = [

            entry

            for entry in validated.certifications

            if entry.name

        ][:10]



        return ResumeParsedData(**validated.model_dump())



    async def refine_with_llm(self, text: str, rough: ResumeParsedData) -> ResumeParsedData:

        total_budget = max(6, settings.resume_parse_total_budget_seconds)

        deadline_monotonic = time.monotonic() + total_budget

        quality_target = max(6, settings.resume_parse_quality_target)



        llm_payloads: list[dict[str, Any]] = []



        full_payload = await self.parse_resume_json(text, mode="full")

        if isinstance(full_payload, dict):

            llm_payloads.append(full_payload)



        full_score = self._payload_quality_score(full_payload)

        should_run_chunks = isinstance(full_payload, dict) and full_score < quality_target



        if full_score >= quality_target:

            merged_full = self._merge_llm_json_payloads([full_payload]) if full_payload else {}

            if merged_full:

                return self._normalize_output(merged_full, fallback=rough)



        max_chunks = max(0, min(LLM_MAX_CHUNKS, settings.resume_parse_max_chunks))

        remaining_seconds = deadline_monotonic - time.monotonic()



        if should_run_chunks and max_chunks > 0 and remaining_seconds > LLM_MIN_REMAINING_FOR_CHUNK_SECONDS:

            chunk_payloads = await self._parse_resume_json_chunks(

                text,

                max_chunks=max_chunks,

                deadline_monotonic=deadline_monotonic,

            )

            llm_payloads.extend(chunk_payloads)



        if not llm_payloads:

            raise RuntimeError("LLM resume parse returned no JSON")



        merged_payload = self._merge_llm_json_payloads(llm_payloads)



        remaining_seconds = deadline_monotonic - time.monotonic()

        if len(llm_payloads) > 1 and remaining_seconds > LLM_MIN_REMAINING_FOR_CONSOLIDATION_SECONDS:

            consolidated_payload = await self.parse_resume_json(

                text,

                mode="consolidate",

                seed_json=merged_payload,

            )

            if isinstance(consolidated_payload, dict):

                merged_payload = self._merge_llm_json_payloads([merged_payload, consolidated_payload])



        return self._normalize_output(merged_payload, fallback=rough)



    def _build_llm_resume_text(self, text: str) -> str:

        lines = self._iter_resume_lines(text)

        if not lines:

            return text[:LLM_RESUME_TEXT_MAX_CHARS]



        compact: list[str] = []

        total_chars = 0

        for line in lines:

            compact.append(line)

            total_chars += len(line) + 1

            if total_chars >= LLM_RESUME_TEXT_MAX_CHARS:

                break



        return "\n".join(compact)



    async def _run_resume_pipeline(self, extracted_text: str) -> ResumeParsedData:

        preprocessed_text = self._preprocess_resume_text(extracted_text)

        heuristic = self.extract_with_regex(preprocessed_text)

        heuristic = self._validate_final_resume(heuristic)



        llm_text = self._build_llm_resume_text(preprocessed_text)

        timeout = max(6, settings.resume_parse_total_budget_seconds)



        try:

            refined = await asyncio.wait_for(self.refine_with_llm(llm_text, heuristic), timeout=timeout)

            return self._validate_final_resume(refined)

        except Exception:

            return heuristic



    async def parse_resume_pdf(self, file_bytes: bytes):

        text = self.extract_text_from_pdf(file_bytes)

        parsed = await self._run_resume_pipeline(text)

        return parsed, text





resume_parser_service = ResumeParserService()