"""
RAG 검색 평가 — 템플릿에 없는 질문 30개에 대해 '필요한 테이블을 모두 골랐는지' 비교한다.

  python scripts/eval_rag.py

비교 대상: 벡터(글자 n-gram TF-IDF)만 / BM25 만 / 하이브리드(RRF)
지표
  - 정답 포함률: 질문에 필요한 테이블이 검색 결과(상위 3개 중 유사도 기준 통과 + JOIN 경로 보완)에 전부 들어간 비율
  - 1순위 적중률: 검색 1순위 테이블이 필요한 테이블 중 하나인 비율
  - 프롬프트 길이: 스키마 전체 대비 RAG 결과 글자 수
  - 불필요 포함: 필요 없는 테이블이 하나라도 섞인 질문 수 (낮을수록 좋음, 정밀도 대신 보는 값)
정답 쿼리 예시는 평가에서 빼고(스키마·지표 문서만) 검색 자체의 성능만 본다.
※ 유사도 기준(TABLE_MIN_REL)도 이 30개로 정했기 때문에 실제 성능보다 좋게 나올 수 있다.
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.database.schema_info import schema_prompt_text  # noqa: E402
from app.pipeline import rag  # noqa: E402

# (질문, 필요한 테이블)
CASES: list[tuple[str, set[str]]] = [
    ("결제수단별 매출", {"payments"}),
    ("환불된 결제 건수", {"payments"}),
    ("카드로 결제한 금액 합계", {"payments"}),
    ("인앱결제 비율", {"payments"}),
    ("평균 결제 금액이 가장 높은 국가", {"payments"}),
    ("성별 회원 수", {"members"}),
    ("가입 경로별 신규 회원", {"members"}),
    ("휴면 회원은 몇 명이야", {"members"}),
    ("1990년대생 회원 수", {"members"}),
    ("카카오로 가입한 회원 중 탈퇴한 사람", {"members"}),
    ("기기별 로그인 수", {"login_logs"}),
    ("아이폰으로 접속한 회원 수", {"login_logs"}),
    ("시간대별 접속 기록", {"login_logs"}),
    ("작가별 매출 순위", {"authors", "coin_usages", "contents"}),
    ("필명별 작품 수", {"authors", "contents"}),
    ("완결된 작품 수", {"contents"}),
    ("회차당 코인이 가장 비싼 작품", {"contents"}),
    ("판타지 장르 작품 목록", {"contents"}),
    ("독점 계약 파트너사 목록", {"partners"}),
    ("정산 비율이 높은 업체", {"partners"}),
    ("일본 업체의 작품 수", {"partners", "contents"}),
    ("구매 회차 수가 가장 많은 작품", {"coin_usages", "contents"}),
    ("코인을 가장 많이 쓴 회원", {"coin_usages", "members"}),
    ("여성 회원의 결제 금액", {"members", "payments"}),
    ("가입 경로별 결제 금액", {"members", "payments"}),
    ("안드로이드 사용자의 성별 비율", {"login_logs", "members"}),
    ("독점 계약 업체 작품의 코인 사용량", {"partners", "contents", "coin_usages"}),
    ("작가별 소속 업체", {"authors", "partners"}),
    ("연령대별 코인 사용", {"members", "coin_usages"}),
    ("결제는 했지만 작품을 구매하지 않은 회원 수", {"payments", "coin_usages", "members"}),
]


def evaluate(mode: str) -> dict:
    index = rag.HybridIndex(rag.schema_docs() + rag.metric_docs())
    full, top1, chars, extra, misses = 0, 0, 0, 0, []
    for q, need in CASES:
        picked, tables = rag.select_tables(index, q, mode)
        if need <= set(tables):
            full += 1
        else:
            misses.append((q, sorted(need - set(tables))))
        if picked and picked[0] in need:
            top1 += 1
        if set(tables) - need:
            extra += 1
        chars += sum(len(rag.table_prompt(t)) for t in tables)
    n = len(CASES)
    return {"mode": mode, "recall": full / n, "top1": top1 / n, "avg_chars": chars / n, "extra": extra,
            "misses": misses}


def main() -> None:
    full_chars = len(schema_prompt_text())
    print(f"평가 질문 {len(CASES)}개, 스키마 전체 {full_chars:,}자\n")
    print(f"{'방식':<8} {'정답 포함률':>10} {'1순위 적중':>10} {'평균 스키마 글자':>14} {'불필요 포함':>10}")
    for mode in ("vector", "bm25", "hybrid"):
        r = evaluate(mode)
        print(f"{mode:<8} {r['recall']:>10.0%} {r['top1']:>10.0%} {r['avg_chars']:>10,.0f}자 ({r['avg_chars'] / full_chars:.0%})"
              f" {r['extra']:>6}/{len(CASES)}")
        for q, miss in r["misses"]:
            print(f"   놓침: {q} → {', '.join(miss)}")


if __name__ == "__main__":
    main()
