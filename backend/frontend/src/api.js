const API_BASE = (import.meta.env.VITE_API_URL || 'http://localhost:8000').replace(/\/$/, '')

async function request(path, options = {}) {
  const response = await fetch(`${API_BASE}${path}`, options)
  if (!response.ok) {
    let message = `Request failed (${response.status})`
    try { const body = await response.json(); message = body.detail || body.message || message } catch {}
    throw new Error(message)
  }
  const type = response.headers.get('content-type') || ''
  return type.includes('application/json') ? response.json() : response.text()
}

export const api = {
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
  const response = await fetch(`${API_BASE}/api/projects/${id}/report`)
  if (!response.ok) throw new Error('Unable to download report')
  const blob = await response.blob()
  const url = URL.createObjectURL(blob)
  const anchor = document.createElement('a'); anchor.href=url; anchor.download=`reporefine-report-${id}.md`; anchor.click(); URL.revokeObjectURL(url)
}
