import React, {useState} from 'react'
import {ArrowRight, GitBranch} from 'lucide-react'
import {Link, useLocation, useNavigate} from 'react-router-dom'
import {useAuth} from '../auth'
import {AuthNotice, AuthShell, AuthSubmit, AuthTextField, PasswordField} from '../components/AuthForm'

export default function Login() {
  const {login, loginWithPassword} = useAuth()
  const location = useLocation()
  const navigate = useNavigate()
  const [identifier, setIdentifier] = useState('')
  const [password, setPassword] = useState('')
  const [remember, setRemember] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const message = location.state?.registered
    ? 'Your account is ready. Sign in to continue.'
    : location.state?.passwordReset
      ? 'Your password has been updated. Sign in with your new password.'
      : ''

  async function submit(event) {
    event.preventDefault()
    setError('')
    setBusy(true)
    try {
      await loginWithPassword({username_or_email: identifier, password, remember_me: remember})
      navigate(location.state?.from?.pathname || '/', {replace: true})
    } catch (reason) {
      setError(reason.message || 'Unable to sign in. Please try again.')
    } finally {
      setBusy(false)
    }
  }

  return <AuthShell footer={<>New to RepoRefine? <Link to="/register">Create an account</Link></>}>
    <div className="auth-heading">
      <div className="eyebrow">WELCOME BACK</div>
      <h1>Sign in to your workspace</h1>
      <p>Continue reviewing your analysis and refactoring history.</p>
    </div>
    <AuthNotice type="success">{message}</AuthNotice>
    <AuthNotice>{error}</AuthNotice>
    <form className="auth-form" onSubmit={submit}>
      <AuthTextField label="Email address or username" value={identifier} onChange={(event) => setIdentifier(event.target.value)} autoComplete="username"/>
      <PasswordField label="Password" value={password} onChange={(event) => setPassword(event.target.value)} autoComplete="current-password"/>
      <div className="auth-options">
        <label className="auth-checkbox"><input type="checkbox" checked={remember} onChange={(event) => setRemember(event.target.checked)}/>Remember me</label>
        <Link to="/forgot-password">Forgot password?</Link>
      </div>
      <AuthSubmit busy={busy}>Sign in <ArrowRight size={16}/></AuthSubmit>
    </form>
    <div className="auth-divider"><span>or continue with</span></div>
    <button className="auth-github" type="button" onClick={() => login().catch((reason) => setError(reason.message))}>
      <GitBranch size={17}/> Continue with GitHub
    </button>
  </AuthShell>
}
