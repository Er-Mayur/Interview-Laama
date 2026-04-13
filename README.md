# Interview LLaMA

Full-stack AI Interview Platform that simulates realistic interview rounds with resume-aware dynamic questioning, voice-first interaction, and detailed post-session analytics.

## Stack

- Frontend: React (Vite) + TailwindCSS + Framer Motion
- Backend: FastAPI (async)
- Database: MongoDB (Motor async)
- LLM: Ollama (`llama3:latest`)
- Speech:
  - STT: pluggable abstraction (Placeholder Whisper-compatible adapter)
  - TTS: pluggable abstraction (Text-only + optional gTTS adapter)

## Repository Structure

```text
backend/
  app/main.py
  api/
    auth.py
    dashboard.py
    evaluation.py
    interview.py
    resume.py
    deps.py
  core/
    config.py
    llm.py
    security.py
  db/
    database.py
    models.py
  schemas/
    auth.py
    dashboard.py
    evaluation.py
    interview.py
    resume.py
  services/
    evaluator.py
    interview_engine.py
    question_generator.py
    resume_parser.py
    stt.py
    tts.py
frontend/
  src/
    components/
    hooks/
    pages/
    services/
```

## Implemented Core Features

### 1. Authentication

- JWT access + refresh token flow
- Register, login, profile endpoints
- Password hashing with bcrypt (Passlib)

### 2. Dashboard

- Total sessions
- Average score
- Total practice minutes
- Achievements
- Session list with role/company/difficulty/mode/status/score
- Weak areas and AI recommendations from evaluation history

### 3. Interview Session Creation

- Target role, company, job description, experience level, difficulty, mode, duration
- Resume upload (PDF)
- Resume parse and structured save in MongoDB

### 4. Resume Parser (Hybrid)

- Step 1: Regex + section/keyword extraction
- Step 2: LLM refinement using Ollama
- Fallback path when LLM fails
- Structured output:

```json
{
  "skills": [],
  "experience": [],
  "projects": [],
  "education": [],
  "summary": ""
}
```

### 5. Question Generation Engine

- Dynamic questions from resume + job description + target context
- Progressive difficulty
- Anti-repeat memory (`last_questions`)
- Follow-up generation method included in service layer

### 6. Live Interview Engine

- Interview state machine with strict states:
  - `INIT`
  - `ASKING`
  - `LISTENING`
  - `PROCESSING`
  - `EVALUATING`
  - `COMPLETED`
- Automatic flow on answer submission (no manual next-question endpoint needed)
- Silence/short response re-prompt path
- Real-time feedback tips (pacing and pause-based)

### 7. Evaluation Engine

- Per-answer evaluation with LLM prompt
- Metrics:
  - Technical accuracy
  - Communication clarity
  - Confidence
  - Relevance
  - Depth
- Per-question and overall score persistence
- Rule-based fallback if LLM fails
- PDF report export endpoint

### 8. Advanced Product Behavior Included

- Streaming LLM support in `core/llm.py`
- Non-blocking evaluation with FastAPI `BackgroundTasks`
- Memory context in session document:
  - `memory.last_questions`
  - `memory.user_answers`
- Anti-cheating frontend guard:
  - Tab switch detection
  - Browser capability hook for face monitoring status

## Frontend UX Features

- Dark futuristic neon visual language
- Glassmorphism cards + gradient typography
- Framer Motion transitions
- Pages:
  - Landing
  - Dashboard
  - Interview Session
  - Profile
- Interview page includes:
  - Real-time transcript panel
  - Audio waveform animation
  - Auto-loop speech capture with browser SpeechRecognition API
  - Auto answer submission and next-question progression

## API Overview

Base URL: `http://localhost:8000/api/v1`

- Auth
  - `POST /auth/register`
  - `POST /auth/login`
  - `POST /auth/refresh`
  - `GET /auth/me`
- Resume
  - `POST /resume/parse`
- Interview
  - `POST /interview/sessions`
  - `GET /interview/sessions`
  - `POST /interview/sessions/{session_id}/start`
  - `POST /interview/sessions/{session_id}/answer`
  - `GET /interview/sessions/{session_id}/status`
  - `GET /interview/sessions/{session_id}/question-stream`
- Evaluation
  - `GET /evaluation/sessions/{session_id}`
  - `GET /evaluation/sessions/{session_id}/export`
- Dashboard
  - `GET /dashboard/overview`

## Local Setup

## Prerequisites

- Python 3.11+
- Node.js 20+
- MongoDB running locally
- Ollama installed and running with model:

```bash
ollama pull llama3:latest
ollama serve
```

### Backend

```bash
cd backend
cp .env.example .env
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
uvicorn app.main:app --reload --port 8000
```

### Frontend

```bash
cd frontend
cp .env.example .env
npm install
npm run dev
```

## Edge Cases Handled

- Resume parsing fails -> regex fallback
- Ollama unavailable/timeouts/context canceled -> retry + fallback logic
- User silent/very short response -> automatic re-prompt
- Mic permission denied -> user-facing status warning
- Network/API failure -> surfaced system message

## Notes for Production Hardening

- Replace demo quick-login in frontend navbar with proper auth forms
- Add Redis/Celery queue for large-scale background evaluations
- Replace placeholder STT with Faster-Whisper service
- Add WebRTC VAD stream processor for robust endpointing
- Add monitoring, rate limiting, and audit logs

## Change Log

### 2026-04-12

- Initialized full-stack Interview LLaMA workspace
- Implemented async FastAPI backend with modular architecture
- Added Mongo Motor integration and collection indexes
- Implemented JWT auth (register/login/refresh/me)
- Built hybrid resume parser (regex + LLM refinement + fallback)
- Built dynamic question generation engine with anti-repeat support
- Implemented interview state machine service and auto progression
- Added background evaluation processing and score persistence
- Added dashboard analytics and recommendation logic
- Added PDF report export endpoint
- Scaffolded React + Tailwind + Framer frontend
- Built dark neon UI pages (landing/dashboard/interview/profile)
- Added live transcript/waveform/anti-cheat/tab switch guard in frontend
- Replaced passlib-based hashing with native bcrypt in backend auth security layer
- Added safe handling for bcrypt 72-byte password limit via pre-hash normalization
- Fixed auth register/login 500 error caused by passlib+bcrypt backend incompatibility
- Fixed frontend auth-state detection to validate session via `/auth/me` on app load
- Fixed logout behavior by clearing legacy/local/session token keys and invalid sessions on 401
- Updated header auth actions to show either login or logout based on actual authenticated state
- Removed temporary quick-login shortcut from frontend header
- Implemented real Login and Register user forms connected to backend auth APIs
- Added in-app auth modal flow with API-backed session transition to authenticated state

## License

This project scaffold is intended for educational and product prototyping use.
