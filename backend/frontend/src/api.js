const useVercelApiProxy = import.meta.env.PROD && window.location.hostname.endsWith('.vercel.app')
const API_BASE = (
  useVercelApiProxy ? '' : import.meta.env.VITE_API_URL || (import.meta.env.PROD ? '' : 'http://localhost:8000')
).replace(/\/$/, '')

function parseGithubRepository(value) {
  let parsed
  try { parsed = new URL(value.trim()) } catch { throw new Error('Enter a valid GitHub repository URL.') }
  if (
    parsed.protocol !== 'https:' ||
    !['github.com', 'www.github.com'].includes(parsed.hostname.toLowerCase()) ||
    parsed.username ||
    parsed.password ||
    parsed.port ||
    parsed.search ||
    parsed.hash
  ) throw new Error('Use an HTTPS GitHub URL in the form https://github.com/owner/repository.')
  const parts = parsed.pathname.split('/').filter(Boolean)
  if (parts.length !== 2) throw new Error('Enter a URL with exactly an owner and repository name.')
  const [owner, rawRepo] = parts
  const repo = rawRepo.replace(/\.git$/i, '')
  if (
    !/^[A-Za-z0-9](?:[A-Za-z0-9-]{0,37}[A-Za-z0-9])?$/.test(owner) ||
    !/^[A-Za-z0-9_.-]{1,100}$/.test(repo) ||
    repo === '.' ||
    repo === '..'
  ) throw new Error('The owner or repository name in that URL is invalid.')
  return { owner, repo, url: `https://github.com/${owner}/${repo}` }
}

function csrfToken() {
  const prefix = 'reporefine_csrf='
  const item = document.cookie.split('; ').find((cookie) => cookie.startsWith(prefix))
  return item ? decodeURIComponent(item.slice(prefix.length)) : ''
}

async function request(path, options = {}) {
  const headers = { ...options.headers }
  if (['POST', 'PUT', 'PATCH', 'DELETE'].includes((options.method || 'GET').toUpperCase())) {
    const csrf = csrfToken()
    if (csrf) headers['X-CSRF-Token'] = csrf
  }
  const response = await fetch(`${API_BASE}${path}`, {
    ...options,
    headers,
    credentials: 'include',
  })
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
  register: (data) => request('/auth/register', { method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify(data) }),
  login: (data) => request('/auth/login', { method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify(data) }),
  me: () => request('/auth/me'),
  logout: () => request('/auth/logout', { method:'POST' }),
  forgotPassword: (email) => request('/auth/forgot-password', { method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({email}) }),
  resetPassword: (data) => request('/auth/reset-password', { method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify(data) }),
  getProjects: () => request('/api/projects'),
  createProject: (repoPath) => request('/api/projects', { method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({repo_path:repoPath}) }),
  getProject: async (id) => {
    const detail = await request(`/api/projects/${id}`)
    return {...detail.project, ...detail}
  },
  getProjectSourceFiles: async (id) => {
    const result = await request(`/api/projects/${id}/source-files`)
    return result.source_files || []
  },
  getSmells: async (id) => {
    const detail = await api.getProject(id)
    return (detail.smells || []).map((smell) => ({
      ...smell,
      file: smell.file_path,
      function: smell.function_name,
      start_line: smell.line_start,
      end_line: smell.line_end,
      type: String(smell.smell_type).replaceAll('_', ' '),
    }))
  },
  getRefactors: async (id) => {
    const detail = await api.getProject(id)
    return (detail.smells || []).flatMap((smell) => (smell.attempts || []).map((attempt) => ({
      ...attempt,
      smell_id: smell.id,
      refactored_code: attempt.new_code,
      test_status: attempt.tests_passed ? 'passed' : 'failed',
      retry_count: attempt.attempt_number,
      status: attempt.accepted ? 'accepted' : 'rejected',
    })))
  },
  getMetrics: async (id) => {
    const detail = await api.getProject(id)
    const metrics = detail.metrics
    return {
      before: {
        complexity: metrics?.avg_complexity_before ?? 0,
        duplicate_lines: metrics?.duplicate_lines_before ?? 0,
        long_functions: metrics?.long_functions_before ?? 0,
        tests_passing: metrics?.tests_total ?? 0,
      },
      after: {
        complexity: metrics?.avg_complexity_after ?? 0,
        duplicate_lines: metrics?.duplicate_lines_after ?? 0,
        long_functions: metrics?.long_functions_after ?? 0,
        tests_passing: metrics?.tests_passing ?? 0,
      },
    }
  },
  getReport: (id) => api.getProject(id),
  uploadFiles: async (files) => {
    const form = new FormData(); files.forEach(file => form.append('files', file, file.name));
    return request('/api/projects/upload', { method:'POST', body:form })
  },
  inspectFiles: async (files) => {
    const form = new FormData(); files.forEach(file => form.append('files', file, file.name));
    return request('/api/projects/inspect-upload', { method:'POST', body:form })
  },
  inspectRepository: (value) => {
    const repository = parseGithubRepository(value)
    return request('/api/github/public-repos/inspect', {
      method:'POST',
      headers:{'Content-Type':'application/json'},
      body:JSON.stringify({repository_url:repository.url}),
    })
  },
  importRepository: (value) => {
    const { owner, repo } = parseGithubRepository(value)
    return request(`/api/github/public-repos/${encodeURIComponent(owner)}/${encodeURIComponent(repo)}/scan`, {
      method:'POST',
      headers:{'Content-Type':'application/json'},
      body:JSON.stringify({save_run:true}),
    })
  },
}

export async function downloadReport(id) {
  const response = await fetch(`${API_BASE}/api/projects/${id}/report`, { credentials: 'include' })
  if (!response.ok) throw new Error('Unable to download report')
  const blob = await response.blob()
  const url = URL.createObjectURL(blob)
  const anchor = document.createElement('a'); anchor.href=url; anchor.download=`reporefine-report-${id}.md`; anchor.click(); URL.revokeObjectURL(url)
}
