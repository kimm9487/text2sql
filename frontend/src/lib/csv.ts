import type { Row } from '../types'

// 결과 표를 CSV 로 저장 — 엑셀에서 한글이 깨지지 않게 BOM 을 붙인다.
// 화면에 보이는 값(마스킹된 값) 그대로 저장한다.
function escapeCell(v: Row[string]): string {
  if (v === null || v === undefined) return ''
  const s = String(v)
  // 수식 주입 방지: =, +, -, @ 로 시작하는 문자열은 앞에 ' 를 붙인다 (숫자는 그대로)
  const safe = typeof v === 'string' && /^[=+\-@]/.test(s) ? `'${s}` : s
  return /[",\n\r]/.test(safe) ? `"${safe.replace(/"/g, '""')}"` : safe
}

export function toCsv(columns: string[], rows: Row[]): string {
  const lines = [columns.map(c => escapeCell(c)).join(',')]
  for (const r of rows) lines.push(columns.map(c => escapeCell(r[c])).join(','))
  return lines.join('\r\n')
}

export function downloadCsv(filename: string, columns: string[], rows: Row[]) {
  const blob = new Blob(['\ufeff' + toCsv(columns, rows)], { type: 'text/csv;charset=utf-8' })
  const url = URL.createObjectURL(blob)
  const a = document.createElement('a')
  a.href = url
  a.download = filename
  a.click()
  URL.revokeObjectURL(url)
}

export function csvFileName(question: string): string {
  const base = question.replace(/[\\/:*?"<>|\s]+/g, '_').slice(0, 40) || 'result'
  const d = new Date()
  const stamp = `${d.getFullYear()}${String(d.getMonth() + 1).padStart(2, '0')}${String(d.getDate()).padStart(2, '0')}`
  return `${base}_${stamp}.csv`
}
