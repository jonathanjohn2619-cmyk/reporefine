import React, {useState} from 'react'
import {ArrowRight} from 'lucide-react'
import {Link, useNavigate, useSearchParams} from 'react-router-dom'
import {api} from '../api'
import {AuthNotice, AuthShell, AuthSubmit, PasswordField} from '../components/AuthForm'

export default function ResetPassword() {
  const [searchParams] = useSearchParams()
  const navigate = useNavigate()
  const token = searchParams.get('token') || ''
  const [password, setPassword] = useState('')
  const [confirmation, setConfirmation] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')

  async function submit(event) {
    event.preventDefault()
    setError('')
    if (!token) {
      setError('This reset link is incomplete. Request a new one.')
      return
    }
    if (password !== confirmation) {
      setError('Your passwords do not match.')
      return
    }
    setBusy(true)
    try {
      await api.resetPassword({token, password, confirm_password: confirmation})
      navigate('/login', {replace: true, state: {passwordReset: true}})
    } catch (reason) {
      setError(reason.message || 'Unable to reset your password.')
    } finally {
      setBusy(false)
    }
  }

  return <AuthShell footer={<Link to="/login">Back to sign in</Link>}>
    <div className="auth-heading">
      <div className="eyebrow">SECURE YOUR ACCOUNT</div>
      <h1>Set a new password</h1>
      <p>Choose a new password with at least 12 characters.</p>
    </div>
    <AuthNotice>{error}</AuthNotice>
    <form className="auth-form" onSubmit={submit}>
      <PasswordField label="New password" value={password} onChange={(event) => setPassword(event.target.value)} autoComplete="new-password" minLength={12}/>
      <PasswordField label="Confirm new password" value={confirmation} onChange={(event) => setConfirmation(event.target.value)} autoComplete="new-password" minLength={12}/>
      <AuthSubmit busy={busy}>Update password <ArrowRight size={16}/></AuthSubmit>
    </form>
  </AuthShell>
}
