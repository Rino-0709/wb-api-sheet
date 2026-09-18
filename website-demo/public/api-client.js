const ROOT = '/api/web/v1';

export class ApiError extends Error {
  constructor(code, message, details = {}) {
    super(message);
    this.name = 'ApiError';
    this.code = code;
    Object.assign(this, details);
  }
}

// Session cookies are owned by the server. Only the CSRF token lives in memory.
export class ApiClient {
  constructor({ fetcher = globalThis.fetch.bind(globalThis), timeout = 20000 } = {}) {
    this.fetcher = fetcher;
    this.timeout = timeout;
    this.csrf = null;
  }

  clear() {
    this.csrf = null;
  }

  async request(path, { method = 'GET', body, signal, idempotencyKey, etag } = {}) {
    if (!/^\/[a-z0-9][a-z0-9_/?=&%.+-]*$/i.test(path) || path.includes('..'))
      throw new Error('Invalid API path');
    if (signal?.aborted) throw new DOMException('Aborted', 'AbortError');
    if (method !== 'GET' && (!this.csrf || Date.parse(this.csrf.expires_at) <= Date.now())) {
      const { data } = await this.request('/auth/csrf', { signal });
      if (
        typeof data.csrf_token !== 'string' ||
        data.csrf_token.length < 32 ||
        !(Date.parse(data.expires_at) > Date.now())
      )
        throw new ApiError('INVALID_RESPONSE', 'Некорректный ответ защиты сессии.');
      this.csrf = data;
    }
    const controller = new AbortController();
    const abort = () => controller.abort();
    signal?.addEventListener('abort', abort, { once: true });
    if (signal?.aborted) controller.abort();
    let timedOut = false;
    const timer = setTimeout(() => {
      timedOut = true;
      controller.abort();
    }, this.timeout);
    try {
      const headers = { Accept: 'application/json' };
      if (body !== undefined) headers['Content-Type'] = 'application/json';
      if (method !== 'GET') headers['X-CSRF-Token'] = this.csrf.csrf_token;
      if (idempotencyKey) headers['Idempotency-Key'] = idempotencyKey;
      if (etag) headers['If-Match'] = etag;
      const response = await this.fetcher(ROOT + path, {
        method,
        headers,
        ...(body === undefined ? {} : { body: JSON.stringify(body) }),
        credentials: 'same-origin',
        cache: 'no-store',
        redirect: 'error',
        signal: controller.signal,
      });
      const requestId = response.headers.get('X-Request-ID');
      if (response.status === 204) return { data: null, etag: response.headers.get('ETag') };
      const json = response.headers.get('content-type')?.includes('application/json')
        ? await response.json().catch(() => null)
        : null;
      if (!response.ok) {
        const error = json?.error || {};
        if (response.status === 401 || error.code === 'CSRF_FAILED') this.clear();
        throw new ApiError(
          error.code || `HTTP_${response.status}`,
          error.message || 'Сервер не выполнил запрос.',
          {
            status: response.status,
            requestId: error.request_id || requestId,
            fieldErrors: error.field_errors || [],
            currentVersion: error.current_version,
            retryAfter: response.headers.get('Retry-After'),
            retryable: error.retryable === true,
          },
        );
      }
      if (!json || !Object.hasOwn(json, 'data') || !json.meta)
        throw new ApiError('INVALID_RESPONSE', 'Ответ не соответствует контракту API.', { requestId });
      return { data: json.data, meta: json.meta, etag: response.headers.get('ETag') };
    } catch (error) {
      if (signal?.aborted) throw new DOMException('Aborted', 'AbortError');
      if (error instanceof ApiError) throw error;
      throw new ApiError(
        timedOut ? 'TIMEOUT' : 'NETWORK_ERROR',
        timedOut ? 'Сервер не ответил вовремя.' : 'Не удалось связаться с сервером.',
      );
    } finally {
      clearTimeout(timer);
      signal?.removeEventListener('abort', abort);
    }
  }

  // Callers keep this action for an explicit retry, including its body and key.
  mutation(path, body, { etag, method = 'POST' } = {}) {
    if (!['POST', 'PATCH', 'PUT', 'DELETE'].includes(method)) throw new Error('Invalid mutation method');
    const frozen = body === undefined ? undefined : JSON.parse(JSON.stringify(body));
    const idempotencyKey = globalThis.crypto.randomUUID();
    return (signal) => this.request(path, { method, body: frozen, idempotencyKey, etag, signal });
  }
}

export function telegramLink(value) {
  try {
    const url = new URL(value);
    return url.protocol === 'https:' &&
      url.hostname === 't.me' &&
      !url.port &&
      !url.username &&
      !url.password &&
      /^\/[a-zA-Z0-9_]+$/.test(url.pathname)
      ? url.href
      : null;
  } catch {
    return null;
  }
}
