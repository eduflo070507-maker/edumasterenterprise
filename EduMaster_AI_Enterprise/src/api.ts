export const API_BASE = (import.meta.env.VITE_API_URL || 'https://edumasterenterprise.onrender.com/api/v1').replace(/\/$/, '');
export type SessionUser = { id: string; organization_id: string; email: string; full_name: string; role: string; role_label: string; must_change_password?: boolean };
export type LoginResult = { access_token: string; token_type: string; expires_in: number; user: SessionUser };

export function getToken(): string | null { return localStorage.getItem('edumaster.access_token'); }
export function saveSession(result: LoginResult) {
  localStorage.setItem('edumaster.access_token', result.access_token);
  localStorage.setItem('edumaster.user', JSON.stringify(result.user));
}
export function clearSession() {
  localStorage.removeItem('edumaster.access_token');
  localStorage.removeItem('edumaster.user');
}
export function getSavedUser(): SessionUser | null {
  try { const raw = localStorage.getItem('edumaster.user'); return raw ? JSON.parse(raw) as SessionUser : null; } catch { return null; }
}
export async function api<T = any>(path: string, options: RequestInit = {}): Promise<T> {
  const token = getToken();
  const headers = new Headers(options.headers || {});
  if (!(options.body instanceof FormData) && options.body !== undefined) headers.set('Content-Type', 'application/json');
  if (token) headers.set('Authorization', `Bearer ${token}`);
  const response = await fetch(`${API_BASE}${path.startsWith('/') ? path : `/${path}`}`, { ...options, headers });
  if (!response.ok) {
    let message = `Error HTTP ${response.status}`;
    try { const body = await response.json(); message = body.detail || body.message || message; } catch { /* keep status */ }
    if (response.status === 401) { clearSession(); window.dispatchEvent(new CustomEvent('edumaster:session-expired')); }
    throw new Error(message);
  }
  const contentType = response.headers.get('content-type') || '';
  if (contentType.includes('application/pdf') || contentType.includes('text/csv') || contentType.includes('spreadsheetml') || contentType.includes('sqlite3')) return response.blob() as Promise<T>;
  return response.json() as Promise<T>;
}
export async function login(email: string, password: string) {
  return api<LoginResult>('/auth/login', { method: 'POST', body: JSON.stringify({ email, password }) });
}
export function downloadBlob(blob: Blob, filename: string) {
  const url = URL.createObjectURL(blob); const anchor = document.createElement('a');
  anchor.href = url; anchor.download = filename; anchor.click(); URL.revokeObjectURL(url);
}
