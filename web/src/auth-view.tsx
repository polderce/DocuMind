import { useRef, useState } from 'react'
import type { FormEvent } from 'react'
import { Link, useLocation, useNavigate } from 'react-router'
import type { AuthSession } from './session'
import { Brand, ErrorNote } from './ui'

export function AuthView({ auth, register, notice }: {
  auth: AuthSession
  register: boolean
  notice?: string
}) {
  const location = useLocation()
  const navigate = useNavigate()
  const [email, setEmail] = useState((location.state?.email as string | undefined) ?? '')
  const [password, setPassword] = useState('')
  const [pending, setPending] = useState(false)
  const [error, setError] = useState<unknown>()
  const [validation, setValidation] = useState('')
  const submitting = useRef(false)

  async function submit(event: FormEvent) {
    event.preventDefault()
    if (submitting.current) return
    const length = Array.from(password).length
    if (length < (register ? 15 : 1) || length > 128) {
      setValidation(register ? 'Use 15–128 characters for your password.' : 'Enter a password of up to 128 characters.')
      return
    }
    submitting.current = true
    setPending(true)
    setValidation('')
    setError(undefined)
    try {
      const credentials = { email: email.trim().toLowerCase(), password }
      if (register) {
        await auth.register(credentials)
        navigate('/login', {
          replace: true,
          state: { email: credentials.email, registered: true, from: location.state?.from },
        })
      } else {
        await auth.login(credentials)
      }
    } catch (failure) {
      setError(failure)
    } finally {
      submitting.current = false
      setPending(false)
    }
  }

  return (
    <main className="auth-page">
      <section className="auth-card">
        <Brand />
        <h1>{register ? 'Create your account' : 'Welcome back'}</h1>
        <p>{register ? 'Create a private workspace for your documents.' : 'Sign in to your private document workspace.'}</p>
        {notice && <p className="notice" role="status">{notice}</p>}
        {location.state?.registered && <p className="notice success" role="status">Account created. Sign in to get started.</p>}
        <form className="stack" onSubmit={submit}>
          <label>Email address<input type="email" autoComplete="email" required maxLength={254} value={email} onChange={(event) => setEmail(event.target.value)} /></label>
          <label>
            Password
            <input type="password" autoComplete={register ? 'new-password' : 'current-password'} required value={password} onChange={(event) => setPassword(event.target.value)} aria-describedby={register ? 'password-hint' : undefined} />
          </label>
          {register && <p className="field-hint" id="password-hint">Use 15–128 characters.</p>}
          {validation && <ErrorNote>{validation}</ErrorNote>}
          {error != null && <ErrorNote error={error} />}
          <button type="submit" className="btn primary" disabled={pending}>
            {pending ? (register ? 'Creating account…' : 'Signing in…') : (register ? 'Create account' : 'Sign in')}
          </button>
        </form>
        <p className="auth-switch">
          {register ? 'Already have an account?' : 'New to DocuMind?'}{' '}
          {!pending && <Link to={register ? '/login' : '/register'} state={{ email, from: location.state?.from }}>
            {register ? 'Sign in' : 'Create an account'}
          </Link>}
        </p>
      </section>
    </main>
  )
}
