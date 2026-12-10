const API_BASE = (import.meta.env.VITE_API_URL || 'http://localhost:8000').replace(/\/$/, '')

const TOKEN_KEY = 'rr-session-token'
export const getToken = () => localStorage.getItem(TOKEN_KEY)
export const setToken = (t) => t ? localStorage.setItem(TOKEN_KEY, t) : localStorage.removeItem(TOKEN_KEY)

async function request(path, options = {}) {
  const token = getToken()
  const headers = token ? { ...options.headers, Authorization: `Bearer ${token}` } : options.headers
  const response = await fetch(`${API_BASE}${path}`, { ...options, headers })
  if (!response.ok) {
    let message = `Request failed (${response.status})`
    try { const body = await response.json(); message = body.detail || body.message || message } catch {}
    throw new Error(message)
  }
  const type = response.headers.get('content-type') || ''
  return type.includes('application/json') ? response.json() : response.text()
}

export const api = {
  githubLogin: () => request('/api/auth/github/login'),
  me: () => request('/api/auth/me'),
  logout: () => request('/api/auth/logout', { method:'POST' }),
  getProjects: () => request('/api/projects'),
  createProject: (repoPath) => request('/api/projects', { method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({repo_path:repoPath}) }),
  getProject: (id) => request(`/api/projects/${id}`),
  getSmells: (id) => request(`/api/projects/${id}/smells`),
  getRefactors: (id) => request(`/api/projects/${id}/refactors`),
  getMetrics: (id) => request(`/api/projects/${id}/metrics`),
  getReport: (id) => request(`/api/projects/${id}/report`),
  uploadFiles: async (files) => {
    const form = new FormData(); files.forEach(file => form.append('files', file));
    return request('/api/uploads', { method:'POST', body:form })
  },
  importRepository: (url) => request('/api/repositories/import', { method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({url}) }),
  startAnalysis: (payload) => request('/api/analysis', { method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify(payload) }),
}

export async function downloadReport(id) {
  const token = getToken()
  const response = await fetch(`${API_BASE}/api/projects/${id}/report`, { headers: token ? { Authorization: `Bearer ${token}` } : undefined })
  if (!response.ok) throw new Error('Unable to download report')
  const blob = await response.blob()
  const url = URL.createObjectURL(blob)
  const anchor = document.createElement('a'); anchor.href=url; anchor.download=`reporefine-report-${id}.md`; anchor.click(); URL.revokeObjectURL(url)
}
