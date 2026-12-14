import React, {useEffect, useState} from 'react'
import {CheckCircle2, ChevronDown, Clock3, RotateCcw, XCircle} from 'lucide-react'
import {Link, useParams} from 'react-router-dom'
import {api} from '../api'
import {EmptyState, ErrorState, Loading} from '../components/UI'

export default function Testing() {
  const {id} = useParams()
  const [project, setProject] = useState(null)
  const [refactors, setRefactors] = useState([])
  const [open, setOpen] = useState(null)
  const [error, setError] = useState('')

  useEffect(() => {
    Promise.all([api.getProject(id), api.getRefactors(id)])
      .then(([details, attempts]) => {
        setProject(details)
        setRefactors(attempts)
      })
      .catch((reason) => setError(reason.message || 'Unable to load validation details.'))
  }, [id])

  if (error) return <div className="page"><ErrorState message={error}/></div>
  if (!project) return <div className="page"><Loading/></div>

  const passed = project.tests_passed ?? refactors.filter((item) => item.test_status === 'passed').length
  const failed = project.tests_failed ?? refactors.filter((item) => item.test_status === 'failed').length
  return <div className="page">
    <div className="run-heading">
      <div>
        <div className="eyebrow">VALIDATE</div>
        <h1>Testing &amp; validation</h1>
        <div className="heading-meta">Only backend-reported test outcomes are shown here.</div>
      </div>
      <Link className="btn secondary" to={`/analysis/${id}/results`}>Back to results</Link>
    </div>
    <div className="test-overview">
      <div className="validation-card"><CheckCircle2 size={20}/><span>Passed</span><strong>{passed}</strong></div>
      <div className="validation-card fail"><XCircle size={20}/><span>Failed</span><strong>{failed}</strong></div>
      <div className="validation-card"><Clock3 size={20}/><span>Status</span><strong>{failed > 0 ? 'Attention' : project.status === 'completed' ? 'Validated' : 'Running'}</strong></div>
    </div>
    <section className="panel">
      <div className="section-head">
        <div><div className="eyebrow">TEST RUNS</div><h2>Validation output</h2><p>Failures keep a proposed refactor from being treated as validated.</p></div>
      </div>
      {refactors.length ? <div className="test-list">
        {refactors.map((refactor, index) => {
          const successful = refactor.test_status === 'passed'
          return <div className="test-item" key={refactor.id}>
            <div className={`test-status ${successful ? 'ok' : 'bad'}`}>
              {successful ? <CheckCircle2 size={17}/> : <XCircle size={17}/>}
            </div>
            <div className="test-main">
              <div><b>Refactor #{refactor.id || index + 1}</b><span>{refactor.status} · retries {refactor.retry_count ?? 0}</span></div>
              <button className="icon-btn" onClick={() => setOpen(open === index ? null : index)} aria-label="Toggle test output">
                <ChevronDown size={16} className={open === index ? 'rotated' : ''}/>
              </button>
              {open === index && <pre className="test-output">{refactor.test_output || 'No test output returned by the backend.'}</pre>}
            </div>
          </div>
        })}
      </div> : <EmptyState title="No test runs returned" text="The backend has not provided validation results for this analysis."/>}
    </section>
    {failed > 0 && <div className="architecture-note warning"><RotateCcw size={16}/><span>Validation failed. Review the refactoring attempt before accepting it.</span></div>}
  </div>
}
