function trimTrailingSlash(value) {
  return String(value || '').trim().replace(/\/+$/, '');
}

function getBrowserOrigin(defaultPort) {
  if (typeof window === 'undefined') {
    return `http://localhost:${defaultPort}`;
  }

  const protocol = window.location.protocol || 'http:';
  const hostname = window.location.hostname || 'localhost';
  return `${protocol}//${hostname}:${defaultPort}`;
}

function toWebSocketBase(httpOrWsBase) {
  const base = trimTrailingSlash(httpOrWsBase);
  if (!base) {
    return '';
  }

  if (/^wss?:\/\//i.test(base)) {
    return base;
  }

  if (/^https?:\/\//i.test(base)) {
    return base.replace(/^http/i, 'ws');
  }

  return base;
}

export function resolveApiBase() {
  const configured = trimTrailingSlash(import.meta.env.VITE_API_URL);
  if (configured) {
    return configured;
  }
  return getBrowserOrigin(8000);
}

export function resolveAiHttpBase() {
  const configured = trimTrailingSlash(import.meta.env.VITE_API_URL);
  if (configured) {
    return configured;
  }
  return getBrowserOrigin(8000);
}

export function resolveAiWsBase() {
  return toWebSocketBase(resolveAiHttpBase());
}
