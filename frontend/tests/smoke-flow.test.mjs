import test from 'node:test';
import assert from 'node:assert/strict';

const BASE = process.env.FRONTEND_SMOKE_API_BASE || 'http://localhost:8000';
const USER_EMAIL = process.env.FRONTEND_SMOKE_EMAIL || 'connect@sourabhchaudhari.com';
const USER_PASSWORD = process.env.FRONTEND_SMOKE_PASSWORD || 'mockmate@123';
let backendAvailable = true;

async function jsonRequest(path, options = {}) {
  const response = await fetch(`${BASE}${path}`, {
    ...options,
    headers: {
      'Content-Type': 'application/json',
      ...(options.headers || {}),
    },
  });

  const text = await response.text();
  const body = text ? JSON.parse(text) : {};
  return { status: response.status, body };
}

let token = '';
let candidateInterviewId = '';

test('smoke: backend health check', async (t) => {
  try {
    const health = await fetch(`${BASE}/health`);
    backendAvailable = health.ok;
  } catch {
    backendAvailable = false;
  }

  if (!backendAvailable) {
    t.skip('Backend is not running; skipping frontend smoke API tests.');
  }
});

test('smoke: login works for demo account (or fallback register)', async (t) => {
  if (!backendAvailable) {
    t.skip('Backend unavailable.');
    return;
  }

  const login = await jsonRequest('/auth/login', {
    method: 'POST',
    body: JSON.stringify({ email: USER_EMAIL, password: USER_PASSWORD }),
  });

  if (login.status === 401) {
    const fallbackEmail = `smoke_${Date.now()}@example.com`;
    const register = await jsonRequest('/auth/register', {
      method: 'POST',
      body: JSON.stringify({
        name: 'Frontend Smoke User',
        email: fallbackEmail,
        password: USER_PASSWORD,
      }),
    });

    assert.equal(register.status, 201);
    token = register.body.token;
    return;
  }

  assert.equal(login.status, 200);
  assert.equal(login.body?.success, true);
  assert.ok(login.body?.token);
  token = login.body.token;
});

test('smoke: dashboard interview list loads', async (t) => {
  if (!backendAvailable) {
    t.skip('Backend unavailable.');
    return;
  }

  const list = await jsonRequest('/interviews', {
    method: 'GET',
    headers: { Authorization: `Bearer ${token}` },
  });

  assert.equal(list.status, 200);
  if (Object.prototype.hasOwnProperty.call(list.body || {}, 'success')) {
    assert.equal(list.body?.success, true);
  }
  assert.ok(Array.isArray(list.body?.interviews));

  const ready = list.body.interviews.find((item) => item?.status === 'ready');
  if (ready?._id) {
    candidateInterviewId = ready._id;
  }
});

test('smoke: start/answer/end interview flow (best-effort)', async (t) => {
  if (!backendAvailable) {
    t.skip('Backend unavailable.');
    return;
  }

  if (!candidateInterviewId) {
    t.skip('No ready interview found; skipping live interview flow check.');
    return;
  }

  const start = await jsonRequest(`/interviews/${candidateInterviewId}/start`, {
    method: 'POST',
    headers: { Authorization: `Bearer ${token}` },
  });

  if (start.status >= 500) {
    t.skip('AI service appears unavailable; skipping start/answer/end smoke flow.');
    return;
  }

  assert.equal(start.status, 200);

  const question = start.body?.question || 'Fallback question';
  const answer = await jsonRequest(`/interviews/${candidateInterviewId}/answer`, {
    method: 'POST',
    headers: { Authorization: `Bearer ${token}` },
    body: JSON.stringify({
      question,
      answer: 'This is a smoke test answer to validate flow.',
    }),
  });

  if (answer.status >= 500) {
    t.skip('AI answer evaluation unavailable; skipping remaining flow.');
    return;
  }

  assert.ok([200, 409].includes(answer.status));

  const end = await jsonRequest(`/interviews/${candidateInterviewId}/end`, {
    method: 'POST',
    headers: { Authorization: `Bearer ${token}` },
  });

  if (end.status >= 500) {
    t.skip('AI final report unavailable; skipping report assertion.');
    return;
  }

  assert.equal(end.status, 200);
  assert.equal(end.body?.success, true);
});

test('smoke: report endpoint returns interview payload', async (t) => {
  if (!backendAvailable) {
    t.skip('Backend unavailable.');
    return;
  }

  if (!candidateInterviewId) {
    t.skip('No interview candidate available for report check.');
    return;
  }

  const report = await jsonRequest(`/interviews/${candidateInterviewId}`, {
    method: 'GET',
    headers: { Authorization: `Bearer ${token}` },
  });

  assert.equal(report.status, 200);
  if (Object.prototype.hasOwnProperty.call(report.body || {}, 'success')) {
    assert.equal(report.body?.success, true);
  }
  assert.ok(report.body?.interview);
});
