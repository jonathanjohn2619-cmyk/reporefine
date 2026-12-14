import React, {useEffect, useMemo, useState} from 'react'
import {ArrowUpRight, Code2, Download, Filter, RefreshCw, Search} from 'lucide-react'
import {Link, useNavigate, useParams} from 'react-router-dom'
import {api} from '../api'
import {EmptyState, ErrorState, Loading, SeverityBadge, StatusBadge} from '../components/UI'

export default function Results() {
  const {id} = useParams()
  const nav = useNavigate()
  const [project, setProject] = useState(null)
  const [smells, setSmells] = useState([])
  const [sourceFiles, setSourceFiles] = useState([])
  const [type, setType] = useState('all')
  const [severity, setSeverity] = useState('all')
  const [sort, setSort] = useState('severity')
  const [error, setError] = useState('')
  const [query, setQuery] = useState('')

  useEffect(() => {
    Promise.all([api.getProject(id), api.getProjectSourceFiles(id)]).then(([detail, files]) => {
      const data = detail.project || detail
      setProject({...data, total_smells: detail.total_smells ?? detail.smells?.length ?? 0})
      setSourceFiles(files)
      setSmells((detail.smells || []).map((smell) => ({
        id: smell.id,
        file: smell.file_path,
        function: smell.function_name,
        start_line: smell.line_start,
        end_line: smell.line_end,
        type: String(smell.smell_type).replaceAll('_', ' '),
        severity: smell.severity,
        status: smell.status,
      })))
    }).catch((reason) => setError(reason.message))
  }, [id])

  const filtered = useMemo(() => smells.filter((smell) =>
    (type === 'all' || smell.type === type) &&
    (severity === 'all' || smell.severity === severity) &&
    `${smell.file} ${smell.function} ${smell.type}`.toLowerCase().includes(query.toLowerCase())
  ).sort((left, right) => String(left[sort] || '').localeCompare(String(right[sort] || ''))), [
    smells, type, severity, query, sort,
  ])
  const hasImportSnapshots = sourceFiles.some((file) => file.source_code !== null || file.refactored_code !== null)
  const refactoredFileCount = hasImportSnapshots
    ? sourceFiles.filter((file) => file.source_code !== file.refactored_code).length
    : project?.accepted_attempts ?? 0
  const needsReviewCount = hasImportSnapshots
    ? sourceFiles.filter((file) => file.validation_passed === false).length
    : project?.rejected_attempts ?? 0

  if (error) return <div className="page"><ErrorState message={error}/></div>
  if (!project) return <div className="page"><Loading/></div>

  return <div className="page">
    <div className="run-heading">
      <div>
        <div className="eyebrow">CODE ANALYSIS RESULTS</div>
        <h1>{project.repo_path || `Run #${id}`}</h1>
        <div className="heading-meta">Detected {project.total_smells ?? smells.length} code smells · {refactoredFileCount} source file(s) refactored</div>
      </div>
      <div className="heading-actions">
        <Link className="btn secondary" to={`/analysis/${id}/testing`}>Testing <ArrowUpRight size={14}/></Link>
        <a className="btn secondary" href={`${import.meta.env.VITE_API_URL || 'http://localhost:8000'}/api/projects/${id}/download`} target="_blank" rel="noreferrer"><Download size={14}/> Download source</a>
        <button className="btn primary" onClick={() => window.location.reload()}>Refresh <RefreshCw size={14}/></button>
      </div>
    </div>

    <div className="summary-grid">
      <div className="summary-card"><div className="summary-icon"><Code2 size={17}/></div><div><div className="summary-value">{project.total_smells ?? smells.length}</div><div className="summary-label">Total smells</div></div></div>
      <div className="summary-card"><div className="summary-icon"><CheckMark/></div><div><div className="summary-value">{refactoredFileCount}</div><div className="summary-label">{hasImportSnapshots ? 'Files refactored' : 'Accepted refactors'}</div></div></div>
      <div className="summary-card"><div className="summary-icon"><Filter size={17}/></div><div><div className="summary-value">{needsReviewCount}</div><div className="summary-label">{hasImportSnapshots ? 'Files needing review' : 'Rejected / reverted'}</div></div></div>
      <div className="summary-card"><div className="summary-icon"><CheckMark/></div><div><div className="summary-value">{project.tests_passed ?? 0}</div><div className="summary-label">Tests executed</div></div></div>
    </div>

    {hasImportSnapshots && <section className="panel imported-files-panel">
      <div className="section-head">
        <div><div className="eyebrow">SOURCE FILES</div><h2>Imported code and refactoring output</h2><p>Changes are statically validated. Imported source is not executed by the backend.</p></div>
      </div>
      <div className="imported-files-list">{sourceFiles.map((file) => <details className="imported-file" key={file.id}>
        <summary>
          <span className="mono">{file.file_path}</span>
          <span className="imported-file-meta">{file.language} · {file.validation_passed === true ? 'Static validation passed' : file.validation_passed === false ? 'Review validation result' : 'Validation unavailable'}</span>
        </summary>
        {file.error_message && <div className="inline-error">{file.error_message}</div>}
        <div className="imported-code-grid">
          <div><b>Original source</b><pre>{file.source_code ?? 'Source content not retained for this legacy project.'}</pre></div>
          <div><b>Refactored source</b><pre>{file.refactored_code ?? 'No refactored source available.'}</pre></div>
        </div>
      </details>)}</div>
    </section>}

    <section className="panel">
      <div className="section-head"><div><div className="eyebrow">DETECTED ISSUES</div><h2>Code smells</h2><p>Review each finding before accepting a refactor.</p></div></div>
      <div className="filter-bar">
        <div className="input-wrap"><Search size={15}/><input placeholder="Search file, function or category…" value={query} onChange={(event) => setQuery(event.target.value)}/></div>
        <select value={type} onChange={(event) => setType(event.target.value)}><option value="all">All types</option><option>duplicate code</option><option>long function</option><option>high complexity</option></select>
        <select value={severity} onChange={(event) => setSeverity(event.target.value)}><option value="all">All severity</option><option>low</option><option>medium</option><option>high</option></select>
        <select value={sort} onChange={(event) => setSort(event.target.value)}><option value="severity">Sort severity</option><option value="file">Sort file</option><option value="function">Sort function</option><option value="start_line">Sort line</option></select>
      </div>
      {filtered.length ? <div className="table-card"><div className="table-scroll"><table>
        <thead><tr><th>File</th><th>Function / location</th><th>Category</th><th>Severity</th><th>Status</th></tr></thead>
        <tbody>{filtered.map((smell) => <tr key={smell.id} onClick={() => nav(`/runs/${id}/smells/${smell.id}`)}>
          <td><span className="mono">{smell.file}</span></td>
          <td><b>{smell.function || '—'}</b><small className="cell-sub">Lines {smell.start_line}–{smell.end_line}</small></td>
          <td>{smell.type}</td><td><SeverityBadge severity={smell.severity}/></td><td><StatusBadge status={smell.status}/></td>
        </tr>)}</tbody>
      </table></div></div> : <EmptyState title="No matching smells" text="Try clearing the filters or search term."/>}
    </section>
  </div>
}

function CheckMark() {
  return <span style={{fontWeight: 800}}>✓</span>
}
