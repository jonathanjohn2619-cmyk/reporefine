import React, {useEffect, useState} from 'react'
import {ArrowLeft, CheckCircle2, ChevronDown, Download, GitCompare, RotateCcw, XCircle} from 'lucide-react'
import {Link, useParams} from 'react-router-dom'
import ReactDiffViewer from 'react-diff-viewer-continued'
import {api} from '../api'
import {EmptyState, ErrorState, Loading, SeverityBadge, StatusBadge} from '../components/UI'

export default function RefactorViewer() {
  const {id, smellId} = useParams()
  const [smell, setSmell] = useState(null)
  const [refactor, setRefactor] = useState(null)
  const [open, setOpen] = useState(true)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')

  useEffect(() => {
    Promise.all([api.getSmells(id), api.getRefactors(id)])
      .then(([smells, refactors]) => {
        setSmell(smells.find((item) => String(item.id) === String(smellId)) || null)
        setRefactor(refactors.find((item) => String(item.smell_id) === String(smellId)) || null)
      })
      .catch((reason) => setError(reason.message || 'Unable to load this refactoring result.'))
      .finally(() => setLoading(false))
  }, [id, smellId])

  if (loading) return <div className="page"><Loading/></div>
  if (error) return <div className="page"><ErrorState message={error}/></div>
  if (!smell) return <div className="page"><EmptyState title="Finding not found" text="This issue may not belong to this analysis."/></div>
  if (!refactor) return <div className="page">
    <Link className="backlink" to={`/analysis/${id}/results`}><ArrowLeft size={14}/> Back to code analysis</Link>
    <EmptyState title="No refactoring attempts" text="The backend has no refactoring result for this finding yet."/>
  </div>

  const passed = refactor.test_status === 'passed'
  return <div className="page">
    <Link className="backlink" to={`/analysis/${id}/results`}><ArrowLeft size={14}/> Back to code analysis</Link>
    <div className="viewer-head">
      <div>
        <div className="eyebrow">REFACTOR VIEWER</div>
        <h1>{smell.type}</h1>
        <div className="heading-meta"><span className="mono">{smell.file}</span> · Lines {smell.start_line}–{smell.end_line} · {smell.function}</div>
      </div>
      <div className="viewer-status">
        <SeverityBadge severity={smell.severity}/>
        <StatusBadge status={refactor.status}/>
        <span className={`test-badge ${passed ? 'passed' : 'failed'}`}>
          {passed ? <CheckCircle2 size={12}/> : <XCircle size={12}/>} Tests {passed ? 'Passed' : 'Failed'}
        </span>
      </div>
    </div>
    <div className="meta-grid">
      <div><span>Issue</span><strong>{smell.type}</strong></div>
      <div><span>Retry count</span><strong>{refactor.retry_count ?? 0}</strong></div>
      <div><span>Refactor status</span><strong>{refactor.status || 'proposed'}</strong></div>
    </div>
    <section className="panel diff-panel">
      <div className="diff-title">
        <div><div className="eyebrow">CODE COMPARISON</div><h2>Original vs improved</h2></div>
        <div className="diff-label"><GitCompare size={14}/> review changes</div>
      </div>
      <div className="diff-wrap">
        <ReactDiffViewer
          oldValue={refactor.original_code || ''}
          newValue={refactor.refactored_code || ''}
          splitView
          useDarkTheme={document.documentElement.dataset.theme !== 'light'}
          showDiffOnly={false}
        />
      </div>
    </section>
    <section className="panel">
      <button className="collapsible" onClick={() => setOpen((value) => !value)}>
        <span><span className="terminal-mini">$_</span> Test output</span>
        <ChevronDown size={16} className={open ? 'rotated' : ''}/>
      </button>
      {open && <pre className="test-output">{refactor.test_output || 'No test output returned by the backend.'}</pre>}
    </section>
    <div className="viewer-actions">
      <button className="btn secondary" disabled><RotateCcw size={14}/> Reject Changes</button>
      <button className="btn primary" disabled><CheckCircle2 size={14}/> Accept Changes</button>
      <button className="btn ghost" disabled><Download size={14}/> Download Improved Code</button>
    </div>
  </div>
}
