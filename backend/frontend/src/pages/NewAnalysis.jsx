import React, {useRef, useState} from 'react'
import {FileArchive, FileCode2, GitBranch, Info, Link2, Loader2, Plus, Trash2, UploadCloud, X} from 'lucide-react'
import {useLocation, useNavigate} from 'react-router-dom'
import {api} from '../api'

const MAX_SELECTED_FILES = 100
const MAX_UPLOAD_BYTES = 5_000_000

function initialMode(search) {
  const requested = new URLSearchParams(search).get('mode')
  return ['github', 'zip', 'files'].includes(requested) ? requested : 'github'
}

export default function NewAnalysis() {
  const nav = useNavigate()
  const loc = useLocation()
  const [mode, setMode] = useState(() => initialMode(loc.search))
  const [url, setUrl] = useState('')
  const [files, setFiles] = useState([])
  const [readyInfo, setReadyInfo] = useState(null)
  const [busy, setBusy] = useState(false)
  const [busyAction, setBusyAction] = useState('')
  const [error, setError] = useState('')
  const [success, setSuccess] = useState('')
  const fileRef = useRef()
  const inspectionId = useRef(0)

  function changeMode(nextMode) {
    inspectionId.current += 1
    setBusy(false)
    setBusyAction('')
    setMode(nextMode)
    setFiles([])
    setReadyInfo(null)
    setError('')
    setSuccess('')
  }

  function validateSelection(picked, selectedMode) {
    if (!picked.length) throw new Error('Choose at least one file to inspect.')
    if (picked.length > MAX_SELECTED_FILES) {
      throw new Error(`Select no more than ${MAX_SELECTED_FILES} files at a time.`)
    }
    const unsupported = picked.find((file) => {
      const name = file.name.toLowerCase()
      return selectedMode === 'zip' ? !name.endsWith('.zip') : !name.endsWith('.py') && !name.endsWith('.pyw')
    })
    if (unsupported) {
      throw new Error(selectedMode === 'zip'
        ? `'${unsupported.name}' is not a ZIP archive.`
        : `'${unsupported.name}' is not a supported Python source file.`)
    }
    if (selectedMode === 'files' && picked.some((file) => file.size === 0)) {
      throw new Error('Empty source files cannot be analyzed.')
    }
    const totalBytes = picked.reduce((sum, file) => sum + file.size, 0)
    if (totalBytes > MAX_UPLOAD_BYTES) {
      throw new Error('Selected uploads exceed the 5 MB compressed/upload limit.')
    }
  }

  async function inspectUploads(picked) {
    const requestId = ++inspectionId.current
    setBusy(false)
    setBusyAction('')
    setFiles(picked)
    setReadyInfo(null)
    setError('')
    setSuccess('')
    try {
      validateSelection(picked, mode)
    } catch (reason) {
      setError(reason.message)
      return
    }
    setBusy(true)
    setBusyAction('inspect')
    try {
      const inspected = await api.inspectFiles(picked)
      if (requestId !== inspectionId.current) return
      setReadyInfo(inspected)
      setSuccess(`Detected ${inspected.files_detected} supported Python source file(s).`)
    } catch (reason) {
      if (requestId === inspectionId.current) setError(reason.message || 'Unable to inspect these files.')
    } finally {
      if (requestId === inspectionId.current) {
        setBusy(false)
        setBusyAction('')
      }
    }
  }

  async function inspectRepository() {
    const requestId = ++inspectionId.current
    setReadyInfo(null)
    setError('')
    setSuccess('')
    setBusy(true)
    setBusyAction('inspect')
    try {
      const inspected = await api.inspectRepository(url)
      if (requestId !== inspectionId.current) return
      setReadyInfo(inspected)
      setSuccess(`Found ${inspected.files_detected} Python source file(s) in ${inspected.repository} (${inspected.branch}).`)
    } catch (reason) {
      if (requestId === inspectionId.current) setError(reason.message || 'Unable to inspect this GitHub repository.')
    } finally {
      if (requestId === inspectionId.current) {
        setBusy(false)
        setBusyAction('')
      }
    }
  }

  async function startAnalysis() {
    if (!readyInfo) return
    setError('')
    setSuccess('')
    setBusy(true)
    setBusyAction('analysis')
    try {
      const result = mode === 'github'
        ? await api.importRepository(url)
        : await api.uploadFiles(files)
      const id = result?.id || result?.project_id
      if (!id) throw new Error('The API did not return a project ID.')
      nav(`/analysis/${id}/workflow`, {
        state: {
          importSummary: {
            files: result.files_detected ?? result.files_analyzed ?? readyInfo.files_detected,
            totalFiles: result.total_python_files_found ?? readyInfo.total_supported_files ?? readyInfo.files_detected,
            filesTruncated: result.files_truncated ?? readyInfo.files_truncated ?? false,
            languages: result.languages_detected || readyInfo.languages_detected,
            summary: result.summary,
            repository: result.repository,
            branch: result.branch,
          },
        },
      })
    } catch (reason) {
      setError(reason.message || 'Analysis could not be started.')
    } finally {
      setBusy(false)
      setBusyAction('')
    }
  }

  function handleFileChange(event) {
    const picked = [...event.target.files]
    event.target.value = ''
    inspectUploads(picked)
  }

  function handleDrop(event) {
    event.preventDefault()
    inspectUploads([...event.dataTransfer.files])
  }

  function removeFile(index) {
    inspectUploads(files.filter((_, fileIndex) => fileIndex !== index))
  }

  const languages = readyInfo?.languages_detected
    ? Object.entries(readyInfo.languages_detected).map(([name, count]) => `${name} (${count})`).join(', ')
    : 'Not detected'

  return <div className="page">
    <div className="page-section-head">
      <div>
        <div className="eyebrow">NEW ANALYSIS</div>
        <h1>Bring code into the pipeline.</h1>
        <p>Import a public GitHub repository or upload Python source. Code is inspected and transformed statically; uploaded source is never executed.</p>
      </div>
    </div>
    <div className="source-tabs">
      {[
        ['github', 'GitHub repository', GitBranch],
        ['zip', 'ZIP archive', FileArchive],
        ['files', 'Source files', FileCode2],
      ].map(([id, label, Icon]) => <button key={id} className={mode === id ? 'active' : ''} onClick={() => changeMode(id)}>
        <Icon size={16}/>{label}
      </button>)}
    </div>
    <section className="panel source-panel">
      {mode === 'github' ? <>
        <label className="field-label" htmlFor="github-url">Public GitHub URL</label>
        <div className="input-wrap"><Link2 size={16}/><input id="github-url" value={url} onChange={(event) => {
          inspectionId.current += 1
          setBusy(false)
          setBusyAction('')
          setUrl(event.target.value)
          setReadyInfo(null)
          setError('')
          setSuccess('')
        }} placeholder="https://github.com/owner/repository"/></div>
        <div className="info-note"><Info size={15}/><span>Supports repository URLs with optional .git suffix and trailing slash. Private repositories need public access to use this import.</span></div>
      </> : <>
        <input
          ref={fileRef}
          type="file"
          hidden
          multiple
          accept={mode === 'zip' ? '.zip,application/zip' : '.py,.pyw,text/x-python'}
          onChange={handleFileChange}
        />
        <div className="dropzone" onClick={() => fileRef.current?.click()} onDragOver={(event) => event.preventDefault()} onDrop={handleDrop}>
          <UploadCloud size={28}/>
          <b>{mode === 'zip' ? 'Drop ZIP archives here' : 'Drop Python source files here'}</b>
          <span>or click to browse · {mode === 'zip' ? 'ZIP only' : 'Python source only'}</span>
          <button type="button" className="btn secondary"><Plus size={14}/> Browse files</button>
        </div>
        {files.length > 0 && <div className="file-list">
          {files.map((file, index) => <div className="file-row" key={`${file.name}-${index}`}>
            <FileCode2 size={15}/>
            <span>{file.name}<small>{(file.size / 1024).toFixed(1)} KB</small></span>
            <button type="button" className="icon-btn" aria-label={`Remove ${file.name}`} onClick={(event) => {
              event.stopPropagation()
              removeFile(index)
            }}><Trash2 size={14}/></button>
          </div>)}
        </div>}
      </>}

      {busy && <div className="upload-progress"><Loader2 size={15} className="spin"/>{busyAction === 'analysis' ? 'Running analysis, refactoring, and static validation…' : 'Inspecting input and detecting supported source files…'}</div>}
      {error && <div className="inline-error"><X size={15}/>{error}</div>}
      {success && <div className="inline-success">{success}</div>}

      {readyInfo?.files?.length > 0 && <div className="detected-files">
        <b>Files ready for analysis</b>
        <div>{readyInfo.files.slice(0, 8).map((file) => <span className="detected-file" key={file.path}>{file.path}</span>)}</div>
        {readyInfo.files.length > 8 && <small>and {readyInfo.files.length - 8} more</small>}
        {readyInfo.files_truncated && <small>Import is capped at {readyInfo.files.length} files; repository contains {readyInfo.total_supported_files} supported files.</small>}
      </div>}

      <div className="project-summary">
        <div><span>Detected languages</span><b>{languages}</b></div>
        <div><span>Supported source files</span><b>{readyInfo?.files_detected ?? 'Inspect input first'}</b></div>
        <div><span>Pipeline</span><b>Analyse · Refactor · Validate</b></div>
      </div>
      <div className="form-actions">
        {mode === 'github' && !readyInfo
          ? <button className="btn secondary" disabled={busy || !url.trim()} onClick={inspectRepository}>
              {busy && busyAction === 'inspect' ? <><Loader2 size={14} className="spin"/> Inspecting…</> : <>Inspect Repository <GitBranch size={14}/></>}
            </button>
          : <button className="btn primary" disabled={busy || !readyInfo} onClick={startAnalysis}>
              {busy && busyAction === 'analysis' ? <><Loader2 size={14} className="spin"/> Running…</> : <>Start Analysis <Plus size={14}/></>}
            </button>}
      </div>
    </section>
  </div>
}
