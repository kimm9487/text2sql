import { useCallback, useEffect, useState } from 'react'
import Header from '../components/Header'
import {
  addVerifiedQuery, deleteVerifiedQuery, getLogs, getUsers, getVerifiedQueries, reviewUser, verifyAudit,
} from '../lib/api'
import { COUNTRY_LABEL } from '../lib/format'
import type { AdminUser, AuditVerify, LogStats, QueryLog, User, VerifiedQuery } from '../types'

const STATUS_FILTERS: { key: string; label: string }[] = [
  { key: '', label: '전체' },
  { key: 'success', label: '성공' },
  { key: 'blocked', label: '차단' },
  { key: 'error', label: '실패' },
  { key: 'chat', label: '안내' },
]

const STATUS_BADGE: Record<string, string> = {
  success: 'badge-success', blocked: 'badge-danger', error: 'badge-warning', chat: '',
}
const STATUS_LABEL: Record<string, string> = { success: '성공', blocked: '차단', error: '실패', chat: '안내' }
const SOURCE_LABEL: Record<string, string> = { template: '템플릿', verified: '정답 쿼리', llm: 'LLM', none: '-' }
const ACCOUNT_LABEL: Record<string, string> = { pending: '승인 대기', active: '사용 중', rejected: '거절', locked: '잠김' }
const ACCOUNT_BADGE: Record<string, string> = { pending: 'badge-warning', active: 'badge-success', rejected: '', locked: 'badge-danger' }

type Section = 'logs' | 'users' | 'verified'

export default function AdminPage({ user, onLogout }: { user: User; onLogout: () => void }) {
  const [section, setSection] = useState<Section>('logs')
  const [status, setStatus] = useState('')
  const [stats, setStats] = useState<LogStats | null>(null)
  const [logs, setLogs] = useState<QueryLog[]>([])
  const [users, setUsers] = useState<AdminUser[]>([])
  const [verified, setVerified] = useState<VerifiedQuery[]>([])
  const [audit, setAudit] = useState<AuditVerify | null>(null)
  const [form, setForm] = useState({ question: '', sql: '', note: '' })
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')

  const loadLogs = useCallback(() => {
    getLogs(status || undefined)
      .then(r => { setStats(r.stats); setLogs(r.items) })
      .catch(e => setError(e.message))
  }, [status])
  const loadUsers = () => getUsers().then(r => setUsers(r.items)).catch(e => setError(e.message))
  const loadVerified = () => getVerifiedQueries().then(r => setVerified(r.items)).catch(e => setError(e.message))

  useEffect(() => { loadLogs() }, [loadLogs])
  useEffect(() => { loadUsers(); loadVerified() }, [])

  const runVerify = () => {
    setAudit(null)
    verifyAudit().then(setAudit).catch(e => setError(e.message))
  }

  const review = (u: AdminUser, action: 'approve' | 'reject' | 'unlock') => {
    setError('')
    reviewUser(u.id, action)
      .then(() => { setNotice(`${u.name}(${u.login_id}) — ${action === 'approve' ? '승인' : action === 'reject' ? '거절' : '잠금 해제'} 완료`); loadUsers(); loadLogs() })
      .catch(e => setError(e.message))
  }

  const saveVerified = () => {
    setError('')
    addVerifiedQuery({ question: form.question, sql: form.sql, country: 'ALL', note: form.note || undefined })
      .then(() => { setNotice(`정답 쿼리 등록: ${form.question}`); setForm({ question: '', sql: '', note: '' }); loadVerified() })
      .catch(e => setError(e.message))
  }

  const removeVerified = (q: VerifiedQuery) => {
    if (!window.confirm(`'${q.question}' 정답 쿼리를 삭제할까요?`)) return
    deleteVerifiedQuery(q.id).then(loadVerified).catch(e => setError(e.message))
  }

  const fromLog = (l: QueryLog) => {
    setForm({ question: l.question, sql: l.sql?.replace(/\nLIMIT 1000$/, '') ?? '', note: 'LLM 생성 SQL 검토 후 등록' })
    setSection('verified')
  }

  const pct = (n: number) => (stats && stats.total ? `${Math.round((n / stats.total) * 100)}%` : '-')
  const pending = users.filter(u => u.status === 'pending').length
  const locked = users.filter(u => u.status === 'locked').length

  return (
    <div className="app-shell">
      <Header user={user} onLogout={onLogout} />
      <div className="admin-page">
        <div className="admin-inner">
          <h1>관리자 대시보드</h1>
          <p className="muted" style={{ margin: 0, fontSize: 13 }}>조회 기록과 무결성, 계정 승인, 정답 쿼리를 관리합니다.</p>

          <div className="kpi-grid">
            <div className="card kpi"><div className="label">전체 질문</div><div className="value">{stats?.total ?? '-'}</div></div>
            <div className="card kpi"><div className="label">조회 성공</div><div className="value">{stats?.success ?? '-'} <span className="muted" style={{ fontSize: 13 }}>{stats && pct(stats.success)}</span></div></div>
            <div className="card kpi"><div className="label">보안 차단</div><div className="value" style={{ color: 'var(--danger)' }}>{stats?.blocked ?? '-'}</div></div>
            <div className="card kpi"><div className="label">템플릿 / 정답 / LLM</div><div className="value">{stats ? `${stats.template} / ${stats.verified} / ${stats.llm}` : '-'}</div></div>
            <div className="card kpi"><div className="label">승인 대기 / 잠김</div><div className="value">{pending} / <span style={{ color: locked ? 'var(--danger)' : undefined }}>{locked}</span></div></div>
          </div>

          <div className="admin-tabs">
            <button className={`tab ${section === 'logs' ? 'active' : ''}`} onClick={() => setSection('logs')}>조회 로그 · 무결성</button>
            <button className={`tab ${section === 'users' ? 'active' : ''}`} onClick={() => setSection('users')}>계정 관리 {pending > 0 && <span className="badge badge-warning">{pending}</span>}</button>
            <button className={`tab ${section === 'verified' ? 'active' : ''}`} onClick={() => setSection('verified')}>정답 쿼리 ({verified.length})</button>
          </div>

          {error && <div className="alert alert-danger" style={{ marginTop: 12 }}>{error}</div>}
          {notice && !error && <div className="alert alert-info" style={{ marginTop: 12 }}>{notice}</div>}

          {section === 'logs' && (
            <>
              <div className="section-head">
                <h2>감사 로그 무결성</h2>
                <span className="muted" style={{ fontSize: 12.5 }}>각 기록에 이전 기록의 해시를 넣어 체인으로 저장 (SHA-256)</span>
                <div style={{ flex: 1 }} />
                <button className="btn btn-sm btn-primary" onClick={runVerify}>무결성 검증</button>
              </div>
              {audit && (
                <div className={`alert ${audit.ok ? 'alert-success' : 'alert-danger'}`}>
                  {audit.ok
                    ? <>검증 통과 — 기록 {audit.checked.toLocaleString()}건의 해시 체인이 모두 일치합니다. 마지막 해시 <code className="mono">{audit.last_hash?.slice(0, 16)}…</code></>
                    : <>검증 실패 — {audit.broken_id}번 기록: {audit.reason}{audit.checked > 0 && ` · 앞의 ${audit.checked}건은 정상`}</>}
                </div>
              )}

              <div className="section-head">
                <h2>조회 로그</h2>
                <div className="country-chips">
                  {STATUS_FILTERS.map(f => (
                    <button key={f.key} className={`country-chip ${status === f.key ? 'active' : ''}`} onClick={() => setStatus(f.key)}>{f.label}</button>
                  ))}
                </div>
                <div style={{ flex: 1 }} />
                <button className="btn btn-sm" onClick={loadLogs}>새로고침</button>
              </div>
              <div className="table-wrap">
                <table className="data">
                  <thead>
                    <tr>
                      <th>#</th><th>시각</th><th>사용자</th><th>국가</th><th>질문</th><th>생성</th><th>상태</th><th>차단/실패 사유</th><th>행</th><th>해시</th><th />
                    </tr>
                  </thead>
                  <tbody>
                    {logs.length === 0 && (
                      <tr><td colSpan={11} className="muted" style={{ textAlign: 'center', padding: 24 }}>기록이 없습니다</td></tr>
                    )}
                    {logs.map(l => (
                      <tr key={l.id}>
                        <td className="num">{l.id}</td>
                        <td>{l.created_at}</td>
                        <td>{l.login_id}</td>
                        <td>{COUNTRY_LABEL[l.country] ?? l.country}</td>
                        <td className="question-cell" title={l.sql ?? ''}>{l.question}</td>
                        <td>{SOURCE_LABEL[l.sql_source ?? 'none'] ?? l.sql_source}</td>
                        <td><span className={`badge ${STATUS_BADGE[l.status]}`}>{STATUS_LABEL[l.status]}</span></td>
                        <td className="question-cell" title={l.block_reason ?? ''}>{l.block_reason ?? '-'}</td>
                        <td className="num">{l.row_count ?? '-'}</td>
                        <td className="mono hash-cell" title={`prev ${l.prev_hash}\nhash ${l.hash}`}>{l.hash?.slice(0, 8)}</td>
                        <td>
                          {l.sql_source === 'llm' && l.status === 'success' && (
                            <button className="btn btn-sm" onClick={() => fromLog(l)}>정답 등록</button>
                          )}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </>
          )}

          {section === 'users' && (
            <>
              <div className="section-head">
                <h2>계정</h2>
                <span className="muted" style={{ fontSize: 12.5 }}>가입 신청은 승인 후 로그인 가능 · 비밀번호 10회 실패 시 자동 잠금</span>
              </div>
              <div className="table-wrap">
                <table className="data">
                  <thead><tr><th>이름</th><th>부서</th><th>아이디</th><th>이메일</th><th>역할</th><th>상태</th><th>실패</th><th>신청/생성</th><th>처리</th><th /></tr></thead>
                  <tbody>
                    {users.map(u => (
                      <tr key={u.id}>
                        <td>{u.name}</td><td>{u.department}</td><td>{u.login_id}</td><td>{u.email ?? '-'}</td>
                        <td>{u.role === 'admin' ? '관리자' : '직원'}</td>
                        <td><span className={`badge ${ACCOUNT_BADGE[u.status]}`}>{ACCOUNT_LABEL[u.status]}</span></td>
                        <td className="num">{u.failed_count}/10</td>
                        <td>{u.created_at}</td>
                        <td className="muted">{u.reviewed_by ? `${u.reviewed_by} · ${u.reviewed_at}` : '-'}</td>
                        <td>
                          <div style={{ display: 'flex', gap: 6 }}>
                            {u.status === 'pending' && (
                              <>
                                <button className="btn btn-sm btn-primary" onClick={() => review(u, 'approve')}>승인</button>
                                <button className="btn btn-sm" onClick={() => review(u, 'reject')}>거절</button>
                              </>
                            )}
                            {u.status === 'locked' && <button className="btn btn-sm btn-primary" onClick={() => review(u, 'unlock')}>잠금 해제</button>}
                          </div>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </>
          )}

          {section === 'verified' && (
            <>
              <div className="section-head">
                <h2>정답 쿼리 등록</h2>
                <span className="muted" style={{ fontSize: 12.5 }}>등록 전에 SQL 검증기와 실제 실행을 거침 · RAG 예시로 쓰이고, 거의 같은 질문은 LLM 없이 재사용</span>
              </div>
              <div className="card verified-form">
                <input className="input" placeholder="질문 (예: 출생연도별 회원 수)" value={form.question} onChange={e => setForm(f => ({ ...f, question: e.target.value }))} />
                <textarea className="input mono" rows={5} placeholder="SELECT ..." value={form.sql} onChange={e => setForm(f => ({ ...f, sql: e.target.value }))} />
                <div style={{ display: 'flex', gap: 8 }}>
                  <input className="input" placeholder="메모 (지표 기준 등, 선택)" value={form.note} onChange={e => setForm(f => ({ ...f, note: e.target.value }))} />
                  <button className="btn btn-primary" disabled={form.question.trim().length < 2 || form.sql.trim().length < 10} onClick={saveVerified}>검증 후 등록</button>
                </div>
              </div>
              <div className="table-wrap" style={{ marginTop: 14 }}>
                <table className="data">
                  <thead><tr><th>#</th><th>질문</th><th>SQL</th><th>메모</th><th>등록</th><th /></tr></thead>
                  <tbody>
                    {verified.map(q => (
                      <tr key={q.id}>
                        <td className="num">{q.id}</td>
                        <td>{q.question}</td>
                        <td className="mono sql-cell" title={q.sql}>{q.sql.replace(/\s+/g, ' ')}</td>
                        <td className="muted">{q.note ?? '-'}</td>
                        <td>{q.created_by}</td>
                        <td><button className="btn btn-sm" onClick={() => removeVerified(q)}>삭제</button></td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </>
          )}
        </div>
      </div>
    </div>
  )
}
