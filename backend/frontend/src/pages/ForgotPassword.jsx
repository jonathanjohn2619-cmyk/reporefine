import React, {useState} from 'react'
import {ArrowLeft, ArrowRight} from 'lucide-react'
import {Link} from 'react-router-dom'
import {api} from '../api'
import {AuthNotice, AuthShell, AuthSubmit, AuthTextField} from '../components/AuthForm'

export default function ForgotPassword() {
  const [email, setEmail] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [sent, setSent] = useState(false)

  async function submit(event) {
    event.preventDefault()
    setError('')
    setBusy(true)
    try {
      const result = await api.forgotPassword(email)
      setSent(true)
      setError(result.message)
    } catch (reason) {
      setError(reason.message || 'Unable to request a password reset.')
    } finally {
      setBusy(false)
    }
  }

  return <AuthShell footer={<Link to="/login"><ArrowLeft size={14}/> Back to sign in</Link>}>
    <div className="auth-heading">
      <div className="eyebrow">ACCOUNT RECOVERY</div>
      <h1>Forgot your password?</h1>
      <p>Enter your account email and we’ll send a time-limited reset link if it matches an account.</p>
    </div>
    <AuthNotice type={sent ? 'success' : 'error'}>{error}</AuthNotice>
    <form className="auth-form" onSubmit={submit}>
      <AuthTextField label="Email address" type="email" value={email} onChange={(event) => setEmail(event.target.value)} autoComplete="email"/>
      <AuthSubmit busy={busy}>Send reset link <ArrowRight size={16}/></AuthSubmit>
    </form>
  </AuthShell>
}
