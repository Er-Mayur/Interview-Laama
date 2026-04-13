import axios from 'axios';
import { resolveApiBase } from '../lib/serviceUrls';

const BASE_URL = resolveApiBase();

const api = axios.create({
  baseURL: BASE_URL,
  headers: { 'Content-Type': 'application/json' },
});

// Attach JWT token to every request automatically
api.interceptors.request.use((config) => {
  const token = localStorage.getItem('mm_token');
  if (token) {
    config.headers.Authorization = `Bearer ${token}`;
  }
  return config;
});

// Global response error handler
api.interceptors.response.use(
  (response) => response,
  (error) => {
    if (error.response?.status === 401) {
      // Clear stale auth and redirect to login
      localStorage.removeItem('mm_token');
      localStorage.removeItem('mm_user');
      window.location.href = '/login';
    }
    return Promise.reject(error);
  }
);

// ── Auth ──────────────────────────────────────────────────────────────────────
export const authApi = {
  register: (data) => api.post('/auth/register', data),
  login: (data) => api.post('/auth/login', data),
  me: () => api.get('/auth/me'),
  // Account deletion route is not yet available in the current backend contract.
  deleteAccount: () => Promise.reject(new Error('Account deletion is not available yet')),
};

// ── Resumes ───────────────────────────────────────────────────────────────────
// Resume APIs are not yet exposed separately by the current server.
export const resumeApi = {
  list: () => Promise.resolve({ data: [] }),
  upload: () => Promise.reject(new Error('Direct resume upload is not available. Upload is part of session creation.')),
  delete: () => Promise.reject(new Error('Direct resume deletion is not available.')),
};

function hasPersistedQuestionQueue(interview) {
  const generatedCount = Array.isArray(interview?.generatedQuestions)
    ? interview.generatedQuestions.filter((entry) => typeof entry?.questionText === 'string' && entry.questionText.trim()).length
    : 0;

  if (generatedCount > 0) {
    return true;
  }

  const questionBank = interview?.questionBank;
  if (!questionBank || typeof questionBank !== 'object') {
    return false;
  }

  const metadataCount = Number(questionBank?.metadata?.total_questions || 0);
  if (metadataCount > 0) {
    return true;
  }

  const entries = [
    questionBank?.opener,
    ...(Array.isArray(questionBank?.questions) ? questionBank.questions : []),
    ...(Array.isArray(questionBank?.module_1_resume) ? questionBank.module_1_resume : []),
    ...(Array.isArray(questionBank?.module_2_jd_core) ? questionBank.module_2_jd_core : []),
    ...(Array.isArray(questionBank?.module_3_jd_scenario) ? questionBank.module_3_jd_scenario : []),
  ];

  return entries.some((entry) => typeof entry?.questionText === 'string' && entry.questionText.trim());
}

function cleanText(value) {
  return typeof value === 'string' ? value.trim() : '';
}

function classifyQuestion(questionText) {
  const q = cleanText(questionText).toLowerCase();
  if (!q) {
    return 'generic';
  }

  if (/(jwt|oauth|authentication|authorization|token|bearer|rest api|restful|http method|endpoint|status code|api)/.test(q)) {
    return 'api_auth';
  }

  if (/(django|flask|fastapi|framework|orm|serializer|migration|model|viewset)/.test(q)) {
    return 'framework';
  }

  if (/(describe a situation|describe a time|tell me about|example of|example where|time when|mentor|feedback|guidance|leadership|conflict|team|stakeholder)/.test(q)) {
    return 'behavioral';
  }

  if (/(system design|architecture|scal|distributed|high[- ]level|trade[- ]off|availability|throughput|latency)/.test(q)) {
    return 'system_design';
  }

  if (/(algorithm|time complexity|space complexity|data structure|optimi[sz]e|leetcode|code)/.test(q)) {
    return 'algorithm';
  }

  if (/(incident|outage|debug|bug|root cause|failure|postmortem|rca)/.test(q)) {
    return 'incident';
  }

  return 'generic';
}

function buildExpectedAnswerHint(questionText) {
  switch (classifyQuestion(questionText)) {
    case 'behavioral':
      return 'Use STAR: define Situation/Task briefly, explain Actions you personally took, then quantify the Result and what you learned.';
    case 'api_auth':
      return 'Define REST basics (resource routes, HTTP verbs, statelessness, status codes), then explain JWT flow: login issues token, client sends Bearer token, backend verifies signature/expiry and enforces role checks.';
    case 'framework':
      return 'Start with project context, describe how you used framework components (models, APIs/views, auth), then discuss one challenge, your fix, and a measurable outcome.';
    case 'system_design':
      return 'Clarify requirements first, describe architecture and data flow, explain trade-offs, and close with scaling, reliability, and observability decisions.';
    case 'algorithm':
      return 'Present brute-force briefly, move to optimized approach, justify data structures, analyze time/space complexity, and mention edge cases.';
    case 'incident':
      return 'Describe symptoms, debugging timeline, root cause, remediation, and prevention actions backed by at least one metric.';
    default:
      return 'Give a concise direct answer, support it with one concrete example, and end with impact.';
  }
}

function buildImprovementSuggestion(questionText) {
  switch (classifyQuestion(questionText)) {
    case 'behavioral':
      return 'Use one mentoring/feedback story in STAR format and include a measurable improvement (speed, quality, or bugs reduced).';
    case 'api_auth':
      return 'Answer in 3 steps: REST principles, JWT issuance/validation pipeline, and one Python implementation detail (middleware/dependency + refresh strategy).';
    case 'framework':
      return 'Name specific framework features you used, explain one challenge-resolution, and include a concrete project metric.';
    case 'system_design':
      return 'Structure your response as requirements -> architecture -> trade-offs -> scaling/reliability checkpoints.';
    case 'algorithm':
      return 'State complexity clearly and walk through one edge case to demonstrate correctness.';
    case 'incident':
      return 'Include root-cause evidence, final fix, and a prevention control such as alerting, tests, or runbooks.';
    default:
      return 'Use a clear structure and include one concrete outcome.';
  }
}

function deriveQuestionSuggestion(entry, reportQuestion) {
  const questionText = cleanText(entry?.question || reportQuestion?.questionText);
  const feedback = cleanText(
    entry?.feedback
      || entry?.ai_comment
      || reportQuestion?.comment
  );

  const directSuggestion = cleanText(
    entry?.suggestion
      || entry?.ai_suggestion
      || reportQuestion?.suggestion
  );

  const feedbackNorm = feedback.toLowerCase();
  const suggestionNorm = directSuggestion.toLowerCase();

  if (directSuggestion && suggestionNorm !== feedbackNorm) {
    return directSuggestion;
  }

  const generated = buildImprovementSuggestion(questionText);
  if (generated) {
    return generated;
  }

  if (feedback) {
    return feedback;
  }

  return 'Use a clear structure and include one concrete outcome.';
}

function normalizeSession(interview) {
  const persistedQuestionQueueAvailable = hasPersistedQuestionQueue(interview);

  const normalizedStatus = interview?.status === 'in-progress'
    ? 'live'
    : (interview?.status === 'creating' && persistedQuestionQueueAvailable ? 'ready' : interview?.status);

  const reportSource = interview?.finalReport && typeof interview.finalReport === 'object'
    ? interview.finalReport
    : {};

  const reportQuestions = Array.isArray(reportSource?.questions)
    ? reportSource.questions
    : [];

  const transcript = Array.isArray(interview?.questions)
    ? interview.questions.map((entry, index) => {
        const reportQuestion = reportQuestions[index] || {};
        const questionText = cleanText(entry?.question) || cleanText(reportQuestion?.questionText);
        const comment = cleanText(entry?.feedback) || cleanText(reportQuestion?.comment);
        const expectedAnswer = cleanText(
          entry?.expected_answer
          || entry?.expectedAnswer
          || reportQuestion?.expectedAnswer
        ) || buildExpectedAnswerHint(questionText);

        return {
        question_id: String(index + 1),
        question_text: questionText,
        raw_answer: entry?.correctedAnswer || entry?.answer || reportQuestion?.userAnswer,
        corrected_answer: entry?.correctedAnswer || entry?.answer || reportQuestion?.userAnswer,
        final_score: Number(entry?.score || 0) * 10,
        ai_comment: comment,
        ai_suggestion: deriveQuestionSuggestion(entry, reportQuestion),
        expected_answer: expectedAnswer,
      };
    })
    : [];

  const normalizedReport = {
    summary: reportSource.summary || reportSource.summary_text || '',
    summary_text: reportSource.summary_text || reportSource.summary || '',
    behavioral_suggestions: Array.isArray(reportSource.behavioral_suggestions)
      ? reportSource.behavioral_suggestions
      : Array.isArray(reportSource.suggestions)
        ? reportSource.suggestions
        : [],
    technical_suggestions: Array.isArray(reportSource.technical_suggestions)
      ? reportSource.technical_suggestions
      : [],
    skill_scores: reportSource.skill_scores && typeof reportSource.skill_scores === 'object'
      ? reportSource.skill_scores
      : {},
    questions: Array.isArray(reportSource.questions)
      ? reportSource.questions.map((entry, index) => {
          const questionText = cleanText(entry?.questionText) || cleanText(transcript[index]?.question_text);
          const comment = cleanText(entry?.comment) || cleanText(transcript[index]?.ai_comment);
          const suggestionSource = cleanText(entry?.suggestion) || cleanText(transcript[index]?.ai_suggestion);
          const suggestion = suggestionSource && suggestionSource.toLowerCase() !== comment.toLowerCase()
            ? suggestionSource
            : buildImprovementSuggestion(questionText);
          const expectedAnswer = cleanText(entry?.expectedAnswer) || cleanText(transcript[index]?.expected_answer) || buildExpectedAnswerHint(questionText);

          return {
            number: Number(entry?.number) || index + 1,
            section: cleanText(entry?.section) || 'Interview',
            questionText,
            userAnswer: cleanText(entry?.userAnswer) || cleanText(transcript[index]?.raw_answer),
            comment,
            suggestion: suggestion || comment || 'Use a clear structure and include one concrete outcome.',
            expectedAnswer,
            score: Number.isFinite(Number(entry?.score))
              ? Number(entry.score)
              : (transcript[index]?.final_score ? Math.round(transcript[index].final_score / 10) : 0),
          };
        })
      : transcript.map((entry, index) => ({
          number: index + 1,
          section: 'Interview',
          questionText: entry.question_text,
          userAnswer: entry.raw_answer || '',
          comment: entry.ai_comment || '',
          suggestion: entry.ai_suggestion || '',
          expectedAnswer: entry.expected_answer || '',
          score: entry.final_score ? Math.round(entry.final_score / 10) : 0,
        })),
  };

  const scoreFromReport = Number(reportSource.overall_score);
  const derivedScores = {
    overall: Number.isFinite(scoreFromReport) ? Math.round(scoreFromReport * 10) : 0,
    fluency: 0,
    content_quality: 0,
    confidence: 0,
    skills: normalizedReport.skill_scores,
  };

  const normalizedScores = interview?.scores && typeof interview.scores === 'object'
    ? {
        overall: Number.isFinite(Number(interview.scores.overall)) ? Number(interview.scores.overall) : derivedScores.overall,
        fluency: Number.isFinite(Number(interview.scores.fluency)) ? Number(interview.scores.fluency) : derivedScores.fluency,
        content_quality: Number.isFinite(Number(interview.scores.content_quality)) ? Number(interview.scores.content_quality) : derivedScores.content_quality,
        confidence: Number.isFinite(Number(interview.scores.confidence)) ? Number(interview.scores.confidence) : derivedScores.confidence,
        skills: interview.scores.skills && typeof interview.scores.skills === 'object'
          ? interview.scores.skills
          : derivedScores.skills,
      }
    : derivedScores;

  return {
    id: interview?._id,
    role: interview?.jobTitle,
    company: interview?.company,
    status: normalizedStatus,
    created_at: interview?.createdAt,
    duration: interview?.duration,
    duration_selected: interview?.duration,
    difficulty: interview?.difficulty,
    jd_quality_warning: Boolean(
      typeof interview?.jdAnalysis?.warning === 'boolean'
        ? interview.jdAnalysis.warning
        : (interview?.jdAnalysis?.quality_score != null && interview.jdAnalysis.quality_score < 5)
    ),
    jd_quality_message: interview?.jdAnalysis?.message || interview?.jdAnalysis?.gaps?.[0],
    scores: normalizedScores,
    transcript,
    summary_text: normalizedReport.summary_text,
    ai_suggestions_behavioral: normalizedReport.behavioral_suggestions,
    ai_suggestions_technical: normalizedReport.technical_suggestions,
    structured_resume_snapshot: interview?.resumeSnapshot,
    report: normalizedReport,
  };
}

// ── Sessions ──────────────────────────────────────────────────────────────────
export const sessionApi = {
  list: (params = {}) => api.get('/interviews', { params }).then((res) => {
    const normalizedList = Array.isArray(res.data?.interviews)
      ? res.data.interviews.map(normalizeSession)
      : [];

    const summarySource = res.data?.summary;
    const normalizedSummary = summarySource
      ? {
          total: Number(summarySource.total) || 0,
          completed: Number(summarySource.completed) || 0,
          totalMinutes: Number(summarySource.totalMinutes) || 0,
          averageScore: Number(summarySource.averageScore) || 0,
          latestCompleted: summarySource.latestCompleted
            ? normalizeSession(summarySource.latestCompleted)
            : null,
          previousCompleted: summarySource.previousCompleted
            ? normalizeSession(summarySource.previousCompleted)
            : null,
        }
      : null;

    return {
      data: normalizedList,
      meta: res.data?.pagination || null,
      summary: normalizedSummary,
    };
  }),

  create: (formData) =>
    api.post('/interviews', formData, {
      headers: { 'Content-Type': 'multipart/form-data' },
    }).then((res) => ({
      data: normalizeSession(res.data?.interview),
      raw: res.data,
    })),

  get: (sessionId) => api.get(`/interviews/${sessionId}`).then((res) => ({
    data: normalizeSession(res.data?.interview),
    raw: res.data,
  })),

  getQuestions: (sessionId) => api.get(`/interviews/${sessionId}`),

  start: (sessionId) => api.post(`/interviews/${sessionId}/start`),

  answer: (sessionId, payload) => api.post(`/interviews/${sessionId}/answer`, payload),

  end: (sessionId) => api.post(`/interviews/${sessionId}/end`),

  interrupt: (sessionId) => api.post(`/interviews/${sessionId}/interrupt`),

  getReport: (sessionId) => api.get(`/interviews/${sessionId}`).then((res) => ({
    data: normalizeSession(res.data?.interview),
    raw: res.data,
  })),
};

sessionApi.listAll = async function listAllSessions(params = {}) {
  const combined = [];
  let currentPage = 1;
  let meta = null;
  let summary = null;

  do {
    const result = await sessionApi.list({ ...params, page: currentPage });
    combined.push(...result.data);
    meta = result.meta;
    summary = summary || result.summary;
    currentPage += 1;
  } while (meta?.hasNext);

  return { data: combined, summary };
};

export default api;
