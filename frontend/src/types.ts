export type Country = 'ALL' | 'KR' | 'JP' | 'TW'

export interface User {
  id: number
  login_id: string
  name: string
  department: string
  role: 'employee' | 'admin'
  email?: string | null
  status?: AccountStatus
}

export type AccountStatus = 'pending' | 'active' | 'rejected' | 'locked'

export interface AdminUser extends User {
  status: AccountStatus
  failed_count: number
  locked_at: string | null
  created_at: string
  reviewed_by: string | null
  reviewed_at: string | null
}

export type Row = Record<string, string | number | null>

export interface Step {
  key: string
  label: string
  status: 'ok' | 'blocked' | 'error' | 'info'
  detail: string
  ms: number
}

export interface ChartSpec {
  type: 'line' | 'bar' | 'pie'
  x: string
  y: string[]
  series: string | null
}

export interface SummaryCard {
  label: string
  value: number | string | null
  unit: string
}

export interface QueryResponse {
  question: string
  country: Country
  intent: 'sql' | 'chat' | 'weather' | null
  status: 'success' | 'blocked' | 'error' | 'chat'
  message: string | null
  sql_source: 'template' | 'verified' | 'llm' | null
  template: { name: string; title: string; notes: string[] } | null
  date_range: { start: string; end: string; label: string } | null
  sql: string | null
  columns: string[]
  rows: Row[]
  row_count: number
  truncated: boolean
  chart: ChartSpec | null
  summary: SummaryCard[]
  masked_count: number
  warnings: string[]
  llm: { model: string; latency_ms: number; input_tokens: number; output_tokens: number; calls: number } | null
  rag: RagInfo | null
  verified: { id: number; question: string; similarity: number } | null
  retried: boolean
  insights: string[]
  followups: string[]
  steps: Step[]
  elapsed_ms: number
  history_id?: number
}

export interface RagInfo {
  tables: string[]
  added_tables: string[]
  metrics: string[]
  examples: { id: number; question: string; score: number }[]
  prompt_chars: number
  full_schema_chars: number
}

export interface ChatMessage {
  id: number
  question: string
  country: Country
  loading: boolean
  ts?: number
  response?: QueryResponse
  error?: string
}

export interface HistoryItem {
  id: number
  created_at: string
  question: string
  country: Country
  response: QueryResponse
}

export interface VerifiedQuery {
  id: number
  question: string
  sql: string
  country: Country
  note: string | null
  created_by: string
  created_at: string
}

export interface AuditVerify {
  ok: boolean
  checked: number
  total: number
  broken_id: number | null
  reason: string | null
  last_hash: string | null
}

export interface QueryLog {
  id: number
  created_at: string
  login_id: string | null
  country: string
  question: string
  intent: string | null
  sql_source: string | null
  status: 'success' | 'blocked' | 'error' | 'chat'
  block_reason: string | null
  sql: string | null
  row_count: number | null
  elapsed_ms: number | null
  prev_hash: string | null
  hash: string | null
}

export interface LogStats {
  total: number
  success: number
  blocked: number
  error: number
  template: number
  verified: number
  llm: number
  today: number
  pending_users: number
  locked_users: number
}

export interface SchemaTable {
  table: string
  label: string
  description: string
  columns: { name: string; description: string }[]
}
