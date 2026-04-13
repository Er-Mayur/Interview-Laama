# MockMate Frontend (React + Vite)

This package hosts the production frontend that talks to the FastAPI backend (`http://localhost:8000` by default) and the AI service via the server bridge. Keep this document up to date with repo-specific workflows—do not restore the stock Vite README.

## Quick Start
```bash
cd frontend
npm install
npm run dev
```
- `npm run dev`: Vite dev server on port 5173 (calling backend via `VITE_API_URL`).
- `npm run build`: Production build (`dist/`).
- `npm run preview`: Serves the production build locally.
- `npm run lint`: ESLint + formatting checks.
- `npm run test:smoke`: Headless smoke flow that exercises login → dashboard → create → report.

### Environment
- `VITE_API_URL` defaults to `http://localhost:8000`.
All API and voice endpoints are served from the same backend origin (port 8000 in local dev).
Override this in `.env` if your backend runs elsewhere. Authentication relies on the seeded demo account from `server/seed_dummy_user.py` unless you create your own user.

## Voice + Interview Runtime
- Voice controls live in `src/pages/InterviewPage.jsx` and rely on the AI voice endpoints (`/voice/ws`, `/voice/transcribe`, `/voice/synthesize`).
- REST fallback remains available while the WebSocket loop finishes rollout.
- Resume uploads enforce Projects/Education validation with error copy defined in `src/components/CreateInterviewModal`.

## Verification & Proof Pack
To ship a release candidate you must:
1. Run `npm run lint && npm run build && npm run test:smoke`.
2. Capture the desktop/mobile screenshot matrix documented in [docs/frontend-proof-pack.md](../docs/frontend-proof-pack.md) and drop the PNGs under `docs/proof-pack/`.
3. Reference the capture commit or attach the images to the release PR per [docs/release-signoff.md](../docs/release-signoff.md#3-frontend-proof-pack).

The verification matrix in [FNplanIMP.md](../FNplanIMP.md#verification-matrix-current) stays authoritative for functional coverage; this README focuses on how to run the tooling.
