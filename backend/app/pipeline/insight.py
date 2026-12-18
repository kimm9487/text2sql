"""
결과 인사이트 + 후속 질문 추천 — 숫자는 전부 코드가 계산한다 (LLM 미사용).

LLM 에게 결과 해석을 맡기면 표에 없는 숫자나 틀린 비율을 지어낼 수 있다(숫자 환각).
그래서 비중·증감률·최댓값 같은 숫자는 코드가 계산하고, 문장도 정해진 틀에 채워 넣는다.

후속 질문은 '템플릿으로 바로 답할 수 있는 질문'만 추천해서, 눌렀을 때 LLM 없이도 결과가 나오게 한다.
"""
from __future__ import annotations

from datetime import date

from app.pipeline.chart import numeric_columns
from app.pipeline.date_parser import DateRange

_COUNTRY_NAME = {"KR": "한국", "JP": "일본", "TW": "대만"}


def _fmt(v: float) -> str:
    if isinstance(v, float) and not v.is_integer():
        return f"{v:,.1f}"
    return f"{int(v):,}"


def _pct(part: float, whole: float) -> str:
    return f"{part / whole * 100:.1f}%"


def build_insights(columns: list[str], rows: list[dict], chart: dict | None,
                   dr: DateRange | None = None, today: date | None = None) -> list[str]:
    if len(rows) < 2:
        return []
    nums = numeric_columns(columns, rows)
    if not nums:
        return []
    y = nums[0]
    out: list[str] = []

    if chart and chart["type"] == "line":
        x, series = chart["x"], chart.get("series")
        if series:
            totals: dict[str, float] = {}
            for r in rows:
                totals[str(r.get(series))] = totals.get(str(r.get(series)), 0) + (r.get(y) or 0)
            whole = sum(totals.values())
            if whole > 0:
                top = max(totals, key=totals.get)
                out.append(f"기간 전체 {y} 합계는 {_fmt(whole)}이고, {top}이(가) {_pct(totals[top], whole)}로 가장 큽니다.")
            return out
        first, last = rows[0], rows[-1]
        fv, lv = first.get(y) or 0, last.get(y) or 0
        if fv:
            change = (lv - fv) / fv * 100
            word = "증가" if change >= 0 else "감소"
            out.append(f"{y}은(는) {first.get(x)} {_fmt(fv)}에서 {last.get(x)} {_fmt(lv)}로 {abs(change):.1f}% {word}했습니다.")
        peak = max(rows, key=lambda r: r.get(y) or 0)
        low = min(rows, key=lambda r: r.get(y) or 0)
        out.append(f"가장 높은 {x}은(는) {peak.get(x)} ({_fmt(peak.get(y) or 0)}), "
                   f"가장 낮은 {x}은(는) {low.get(x)} ({_fmt(low.get(y) or 0)})입니다.")
        avg = sum(r.get(y) or 0 for r in rows) / len(rows)
        out.append(f"{len(rows)}개 {x}의 평균 {y}은(는) {_fmt(round(avg, 1))}입니다.")
        if dr and today and dr.end >= today:
            out.append(f"마지막 {x}({last.get(x)})은(는) 아직 진행 중인 기간이라 값이 작게 보일 수 있습니다.")
        return out

    labels = [c for c in columns if c not in nums]
    if not labels:
        return []
    label = labels[0]
    values = [(r.get(label), r.get(y) or 0) for r in rows]
    if any(v < 0 for _, v in values):
        return []
    whole = sum(v for _, v in values)
    if whole <= 0:
        return []
    ranked = sorted(values, key=lambda t: t[1], reverse=True)
    top_name, top_v = ranked[0]
    out.append(f"{y} 합계 {_fmt(whole)} 중 1위 {_COUNTRY_NAME.get(str(top_name), top_name)}이(가) "
               f"{_pct(top_v, whole)}({_fmt(top_v)})를 차지합니다.")
    if len(ranked) >= 4:
        top3 = sum(v for _, v in ranked[:3])
        out.append(f"상위 3개 항목이 전체의 {_pct(top3, whole)}입니다.")
    low_name, low_v = ranked[-1]
    if top_v and low_v:
        out.append(f"가장 낮은 {_COUNTRY_NAME.get(str(low_name), low_name)}은(는) {_fmt(low_v)}로, "
                   f"1위의 {low_v / top_v * 100:.0f}% 수준입니다.")
    return out


# 템플릿별 후속 질문 — {p} 자리에 해석한 기간 표현(예: '지난달')이 들어간다
_FOLLOWUPS: dict[str, list[str]] = {
    "revenue_total": ["{p} 국가별 매출", "최근 6개월 월별 매출 추이", "{p} 장르별 매출 비중"],
    "revenue_by_country": ["최근 6개월 월별 매출 추이", "{p} 매출 상위 5개 작품", "{p} 장르별 매출 비중"],
    "revenue_trend": ["{p} 국가별 매출", "{p} 매출 상위 5개 파트너사", "{p} 신규 가입자 수"],
    "partner_revenue": ["{p} 매출 상위 5개 작품", "{p} 장르별 매출 비중", "{p} 국가별 매출"],
    "content_revenue": ["{p} 장르별 매출 비중", "{p} 매출 상위 5개 파트너사", "{p} 국가별 매출"],
    "genre_revenue": ["{p} 매출 상위 5개 작품", "{p} 매출 상위 5개 파트너사", "{p} 국가별 매출"],
    "new_members": ["{p} 탈퇴 회원 수", "최근 30일 DAU 추이", "{p} 국가별 매출"],
    "withdrawn_members": ["{p} 신규 가입자 수", "최근 30일 DAU 추이", "회원 상태별 회원 수"],
    "active_users": ["{p} 신규 가입자 수", "{p} 탈퇴 회원 수", "기기별 로그인 수"],
}
_DEFAULT_FOLLOWUPS = ["지난달 국가별 매출", "최근 6개월 월별 매출 추이", "지난달 장르별 매출 비중"]


def suggest_followups(question: str, template_name: str | None, dr: DateRange | None) -> list[str]:
    period = dr.label if dr else "지난달"
    base = _FOLLOWUPS.get(template_name or "", _DEFAULT_FOLLOWUPS)
    out = []
    for q in base:
        q = q.replace("{p}", period).strip()
        if q != question.strip() and q not in out:
            out.append(q)
    return out[:3]
