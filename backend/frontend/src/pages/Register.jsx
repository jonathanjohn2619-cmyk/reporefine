import React, {useState} from 'react'
import {ArrowRight} from 'lucide-react'
import {Link, useNavigate} from 'react-router-dom'
import {api} from '../api'
import {AuthNotice, AuthShell, AuthSubmit, AuthTextField, PasswordField} from '../components/AuthForm'

export default function Register() {
  const navigate = useNavigate()
  const [form, setForm] = useState({full_name: '', email: '', username: '', password: '', confirm_password: ''})
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const update = (key) => (event) => setForm((current) => ({...current, [key]: event.target.value}))

  async function submit(event) {
    event.preventDefault()
    setError('')
    if (form.password !== form.confirm_password) {
      setError('Your passwords do not match.')
      return
    }
    setBusy(true)
    try {
      await api.register(form)
      navigate('/login', {replace: true, state: {registered: true}})
    } catch (reason) {
      setError(reason.message || 'Unable to create your account.')
    } finally {
      setBusy(false)
    }
  }

  return <AuthShell footer={<>Already have an account? <Link to="/login">Sign in</Link></>}>
    <div className="auth-heading">
      <div className="eyebrow">GET STARTED</div>
      <h1>Create your account</h1>
      <p>Your private workspace for safer, verified code improvements.</p>
    </div>
    <AuthNotice>{error}</AuthNotice>
    <form className="auth-form" onSubmit={submit}>
      <AuthTextField label="Full name" value={form.full_name} onChange={update('full_name')} autoComplete="name" maxLength={120}/>
      <AuthTextField label="Email address" type="email" value={form.email} onChange={update('email')} autoComplete="email" maxLength={254}/>
      <AuthTextField label="Username" value={form.username} onChange={update('username')} autoComplete="username" minLength={3} maxLength={32} pattern="[A-Za-z0-9_\\-]+" title="Use letters, numbers, underscores, or hyphens."/>
      <PasswordField label="Password (12 characters minimum)" value={form.password} onChange={update('password')} autoComplete="new-password" minLength={12}/>
      <PasswordField label="Confirm password" value={form.confirm_password} onChange={update('confirm_password')} autoComplete="new-password" minLength={12}/>
      <AuthSubmit busy={busy}>Create account <ArrowRight size={16}/></AuthSubmit>
    </form>
  </AuthShell>
}
