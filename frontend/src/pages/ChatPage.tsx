import { useEffect, useState } from 'react'
import Header from '../components/Header'
import GuideModal from '../components/GuideModal'
import CountrySelector from '../components/chat/CountrySelector'
import MessageInput from '../components/chat/MessageInput'
import MessageList from '../components/chat/MessageList'
import ResultsPanel from '../components/results/ResultsPanel'
import { clearHistory, getExamples, getHealth, getHistory, runQuery } from '../lib/api'
import type { ChatMessage, Country, HistoryItem, User } from '../types'

// 대화 기록은 서버에 저장된다 (사용자별, 30일이 지나면 서버에서 자동 삭제)
function toMessage(h: HistoryItem): ChatMessage {
  return {
    id: h.id,
    ts: new Date(h.created_at.replace(' ', 'T')).getTime(),
    question: h.question,
    country: h.country,
    loading: false,
    response: h.response,
  }
}

export default function ChatPage({ user, onLogout }: { user: User; onLogout: () => void }) {
  const [messages, setMessages] = useState<ChatMessage[]>([])
  const [selectedId, setSelectedId] = useState<number | null>(null)
  const [country, setCountry] = useState<Country>('ALL')
  const [examples, setExamples] = useState<string[]>([])
  const [llmEnabled, setLlmEnabled] = useState<boolean | null>(null)
  const [showGuide, setShowGuide] = useState(false)
  const loading = messages.some(m => m.loading)

  useEffect(() => {
    getExamples().then(r => setExamples(r.items)).catch(() => setExamples([]))
    getHealth().then(r => setLlmEnabled(r.llm.enabled)).catch(() => setLlmEnabled(null))
    getHistory()
      .then(r => {
        const list = r.items.map(toMessage)
        setMessages(prev => (prev.length ? prev : list))
        setSelectedId(prev => prev ?? (list.length ? list[list.length - 1].id : null))
      })
      .catch(() => undefined)
    // 이전 버전이 브라우저에 남긴 기록은 지운다 (서버 저장으로 바뀜)
    localStorage.removeItem(`t2s_messages_${user.login_id}`)
  }, [user.login_id])

  const ask = async (question: string) => {
    const id = Date.now()
    setMessages(prev => [...prev, { id, ts: id, question, country, loading: true }])
    setSelectedId(id)
    try {
      const response = await runQuery(question, country)
      setMessages(prev => prev.map(m => (m.id === id ? { ...m, loading: false, response, country: response.country } : m)))
    } catch (err) {
      const error = err instanceof Error ? err.message : '요청에 실패했습니다'
      setMessages(prev => prev.map(m => (m.id === id ? { ...m, loading: false, error } : m)))
    }
  }

  const clearAll = () => {
    if (!window.confirm('서버에 저장된 내 대화 기록을 모두 지울까요?')) return
    clearHistory().catch(() => undefined)
    setMessages([])
    setSelectedId(null)
  }

  const selected = messages.find(m => m.id === selectedId) ?? null

  return (
    <div className="app-shell">
      <Header user={user} onLogout={onLogout}>
        {llmEnabled !== null && (
          <span className={`badge ${llmEnabled ? 'badge-success' : ''}`} title="템플릿에 없는 질문은 LLM 이 SQL 을 작성">
            LLM {llmEnabled ? '연결됨' : '미연결 (템플릿만)'}
          </span>
        )}
        <button className="btn btn-sm" onClick={() => setShowGuide(true)}>조회 가능한 데이터</button>
      </Header>

      <div className="chat-layout">
        <section className="chat-panel">
          <div className="message-scroll">
            <MessageList
              messages={messages}
              selectedId={selectedId}
              examples={examples}
              onSelect={setSelectedId}
              onExample={ask}
            />
          </div>
          <div className="composer">
            <div className="composer-top">
              <CountrySelector value={country} onChange={setCountry} />
              <div style={{ flex: 1 }} />
              {messages.length > 0 && <button className="btn btn-sm btn-ghost" onClick={clearAll} disabled={loading} title="기록은 30일 보관 후 자동 삭제">기록 지우기</button>}
            </div>
            <MessageInput disabled={loading} onSubmit={ask} />
          </div>
        </section>
        <ResultsPanel message={selected} onAsk={ask} busy={loading} />
      </div>

      {showGuide && <GuideModal onClose={() => setShowGuide(false)} />}
    </div>
  )
}
