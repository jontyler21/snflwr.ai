// core/api.js — Admin session state + CSRF-aware fetch wrapper.

export const session = {
  get token() { return sessionStorage.getItem('sf_admin_token') || null; },
  get adminId() { return sessionStorage.getItem('sf_admin_id') || null; },
  get email() { return sessionStorage.getItem('sf_admin_email') || ''; },
  set({ token, adminId, email }) {
    if (token) sessionStorage.setItem('sf_admin_token', token);
    if (adminId) sessionStorage.setItem('sf_admin_id', adminId);
    if (email != null) sessionStorage.setItem('sf_admin_email', email);
  },
  clear() {
    sessionStorage.removeItem('sf_admin_token');
    sessionStorage.removeItem('sf_admin_id');
    sessionStorage.removeItem('sf_admin_email');
  },
};

function readCookie(name) {
  const parts = String(document.cookie || '').split(';');
  for (const part of parts) {
    const trimmed = part.trim();
    if (trimmed.startsWith(name + '=')) {
      return decodeURIComponent(trimmed.slice(name.length + 1));
    }
  }
  return '';
}

export async function api(method, path, body) {
  const headers = { 'Content-Type': 'application/json' };
  const token = session.token;
  if (token) headers['Authorization'] = 'Bearer ' + token;

  const upper = String(method || 'GET').toUpperCase();
  if (upper !== 'GET' && upper !== 'HEAD' && upper !== 'OPTIONS') {
    const csrf = readCookie('csrf_token');
    if (csrf) headers['X-CSRF-Token'] = csrf;
  }

  const opts = { method: upper, headers };
  if (body !== undefined) opts.body = JSON.stringify(body);

  const res = await fetch(path, opts);
  if (res.status === 401 && !path.includes('/login')) {
    session.clear();
    window.dispatchEvent(new CustomEvent('sf-admin:expired'));
    throw new Error('Session expired — please sign in again.');
  }
  return res;
}

function formatDetail(detail) {
  if (!detail) return '';
  if (typeof detail === 'string') return detail;
  if (Array.isArray(detail)) {
    return detail.map((item) => (item && item.msg) || String(item)).join('; ');
  }
  return String(detail);
}

export async function apiJson(method, path, body) {
  const res = await api(method, path, body);
  let data = null;
  try {
    data = await res.json();
  } catch (_) {
    data = null;
  }
  if (!res.ok) {
    const detailText = formatDetail(data && (data.detail || data.message));
    const err = new Error(detailText || 'Request failed (' + res.status + ')');
    err.status = res.status;
    err.detail = detailText;
    throw err;
  }
  return data;
}
