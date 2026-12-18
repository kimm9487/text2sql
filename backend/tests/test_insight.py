from datetime import date

from app.pipeline.date_parser import DateRange
from app.pipeline.insight import build_insights, suggest_followups
from app.pipeline.templates import resolve_template
from tests.conftest import TEST_TODAY


def test_share_insight_numbers_are_computed():
    rows = [{"국가": "KR", "매출": 600}, {"국가": "JP", "매출": 300}, {"국가": "TW", "매출": 100}]
    out = build_insights(["국가", "매출"], rows, {"type": "bar", "x": "국가", "y": ["매출"], "series": None})
    assert out[0] == "매출 합계 1,000 중 1위 한국이(가) 60.0%(600)를 차지합니다."
    assert "1위의 17% 수준" in out[-1]


def test_trend_insight_and_partial_period_note():
    rows = [{"월": "2026-08", "매출": 100}, {"월": "2026-09", "매출": 150}, {"월": "2026-10", "매출": 50}]
    spec = {"type": "line", "x": "월", "y": ["매출"], "series": None}
    dr = DateRange(date(2026, 8, 1), TEST_TODAY, "최근 3개월")
    out = build_insights(["월", "매출"], rows, spec, dr, TEST_TODAY)
    assert out[0] == "매출은(는) 2026-08 100에서 2026-10 50로 50.0% 감소했습니다."
    assert "2026-09 (150)" in out[1]
    assert "진행 중인 기간" in out[-1]


def test_no_insight_for_single_row_or_text_only():
    assert build_insights(["매출"], [{"매출": 1}], None) == []
    assert build_insights(["이름"], [{"이름": "a"}, {"이름": "b"}], None) == []


def test_followups_are_answerable_by_templates():
    dr = DateRange(date(2026, 9, 1), date(2026, 9, 30), "지난달")
    names = ["revenue_total", "revenue_by_country", "revenue_trend", "partner_revenue", "content_revenue",
             "genre_revenue", "new_members", "withdrawn_members", "active_users", None]
    for name in names:
        for q in suggest_followups("지난달 국가별 매출", name, dr):
            assert q != "지난달 국가별 매출"
            if q in ("회원 상태별 회원 수", "기기별 로그인 수"):
                continue  # 이 둘은 검증된 정답 쿼리로 답함
            assert resolve_template(q, "ALL", TEST_TODAY), q
