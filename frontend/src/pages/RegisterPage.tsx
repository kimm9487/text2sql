import { useState, type FormEvent } from 'react'
import { Link } from 'react-router-dom'
import { register } from '../lib/api'

// 가입 신청 — 신청하면 '승인 대기' 상태로 저장되고, 관리자가 승인해야 로그인할 수 있다
export default function RegisterPage() {
  const [form, setForm] = useState({ department: '', name: '', email: '', login_id: '', password: '' })
  const [done, setDone] = useState('')
  const [error, setError] = useState('')
  const [loading, setLoading] = useState(false)

  const set = (k: keyof typeof form) => (e: React.ChangeEvent<HTMLInputElement>) => setForm(f => ({ ...f, [k]: e.target.value }))

  const submit = async (e: FormEvent) => {
    e.preventDefault()
    setError('')
    if (!/^[A-Za-z0-9_]{4,20}$/.test(form.login_id)) {
      setError('아이디는 영문·숫자·밑줄 4~20자로 입력해 주세요')
      return
    }
    if (form.password.length < 8) {
      setError('비밀번호는 8자 이상이어야 합니다')
      return
    }
    setLoading(true)
    try {
      const res = await register(form)
      setDone(res.message)
    } catch (err) {
      setError(err instanceof Error ? err.message : '신청에 실패했습니다')
    } finally {
      setLoading(false)
    }
  }

  return (
    <div className="auth-page">
      <div className="card auth-card">
        <div className="brand">
          <span className="brand-mark">SQL</span>
          <span>Text2SQL</span>
        </div>
        <h1>가입 신청</h1>
        <p className="muted" style={{ margin: 0, fontSize: 13 }}>
          신청하면 관리자가 승인한 뒤 로그인할 수 있습니다.
        </p>
        {done ? (
          <div className="alert alert-info" style={{ marginTop: 18 }}>{done}</div>
        ) : (
          <form onSubmit={submit}>
            <label>부서<input className="input" placeholder="예: 마케팅팀" value={form.department} onChange={set('department')} required /></label>
            <label>이름<input className="input" value={form.name} onChange={set('name')} required /></label>
            <label>이메일<input className="input" type="email" value={form.email} onChange={set('email')} required /></label>
            <label>아이디<input className="input" placeholder="영문·숫자 4~20자" value={form.login_id} onChange={set('login_id')} required autoComplete="username" /></label>
            <label>비밀번호<input className="input" type="password" placeholder="8자 이상" value={form.password} onChange={set('password')} required autoComplete="new-password" /></label>
            {error && <p className="auth-error">{error}</p>}
            <button className="btn btn-primary" style={{ height: 40 }} disabled={loading}>{loading ? '신청 중…' : '신청하기'}</button>
          </form>
        )}
        <p style={{ fontSize: 12.5, textAlign: 'center', margin: '14px 0 0' }}>
          <Link to="/login">로그인으로 돌아가기</Link>
        </p>
      </div>
    </div>
  )
}
