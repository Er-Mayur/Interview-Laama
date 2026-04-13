export const IST_TIMEZONE = 'Asia/Kolkata';

const ISO_WITHOUT_TZ_RE = /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(?::\d{2}(?:\.\d{1,6})?)?$/;

function normalizeTimestampInput(value) {
  if (typeof value !== 'string') {
    return value;
  }

  const text = value.trim();
  if (!text) {
    return text;
  }

  if (ISO_WITHOUT_TZ_RE.test(text)) {
    // Backend historical rows can be UTC timestamps without an offset.
    return `${text}Z`;
  }

  return text;
}

function toDate(value) {
  if (value instanceof Date) {
    return value;
  }

  const parsed = new Date(normalizeTimestampInput(value));
  if (Number.isNaN(parsed.getTime())) {
    return null;
  }

  return parsed;
}

export function parseProjectDate(value) {
  return toDate(value);
}

export function formatDateInIST(value, options = {}, locale = 'en-US') {
  const date = toDate(value);
  if (!date) {
    return '';
  }

  return date.toLocaleDateString(locale, {
    timeZone: IST_TIMEZONE,
    ...options,
  });
}

export function getCurrentISTHour(referenceDate = new Date()) {
  const date = toDate(referenceDate);
  if (!date) {
    return 0;
  }

  const hourText = new Intl.DateTimeFormat('en-GB', {
    hour: '2-digit',
    hour12: false,
    timeZone: IST_TIMEZONE,
  }).format(date);

  const numeric = Number(hourText);
  return Number.isFinite(numeric) ? numeric : 0;
}

export function nowISTISOString() {
  const now = new Date();
  const istText = new Intl.DateTimeFormat('sv-SE', {
    timeZone: IST_TIMEZONE,
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
    second: '2-digit',
    hour12: false,
  }).format(now);

  const [datePart, timePart] = String(istText).split(' ');
  if (!datePart || !timePart) {
    return now.toISOString();
  }

  return `${datePart}T${timePart}+05:30`;
}

export function todayISTDateString() {
  const now = new Date();
  return new Intl.DateTimeFormat('en-CA', {
    timeZone: IST_TIMEZONE,
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
  }).format(now);
}
