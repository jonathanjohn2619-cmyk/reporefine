import React, {useState} from 'react'
import {Eye, EyeOff, LoaderCircle, Sparkles} from 'lucide-react'
import {Link} from 'react-router-dom'

export function AuthShell({children, footer}) {
  return <main className="auth-page">
    <section className="auth-card">
      <Link to="/" className="auth-brand" aria-label="RepoRefine">
        <span className="auth-brand-mark"><Sparkles size={18}/></span>
        <span><b>RepoRefine</b><small>Autonomous code refactoring</small></span>
      </Link>
      {children}
      {footer && <div className="auth-footer">{footer}</div>}
    </section>
    <p className="auth-caption">Thoughtful changes. Verified results.</p>
  </main>
}

export function PasswordField({label = 'Password', value, onChange, autoComplete, minLength}) {
  const [visible, setVisible] = useState(false)
  return <label className="auth-label">
    <span>{label}</span>
    <span className="auth-password-wrap">
      <input
        type={visible ? 'text' : 'password'}
        value={value}
        onChange={onChange}
        autoComplete={autoComplete}
        minLength={minLength}
        required
      />
      <button type="button" className="auth-eye" onClick={() => setVisible((shown) => !shown)} aria-label={visible ? 'Hide password' : 'Show password'}>
        {visible ? <EyeOff size={17}/> : <Eye size={17}/>}
      </button>
    </span>
  </label>
}

export function AuthNotice({type = 'error', children}) {
  if (!children) return null
  return <div className={`auth-notice ${type}`} role={type === 'error' ? 'alert' : 'status'}>{children}</div>
}

export function AuthSubmit({busy, children}) {
  return <button className="auth-submit" type="submit" disabled={busy}>
    {busy ? <><LoaderCircle size={16} className="auth-spinner"/> Please wait…</> : children}
  </button>
}

export function AuthTextField({label, type = 'text', value, onChange, autoComplete, ...props}) {
  return <label className="auth-label">
    <span>{label}</span>
    <input type={type} value={value} onChange={onChange} autoComplete={autoComplete} required {...props}/>
  </label>
}
