from app.database import app_db
from app.pipeline import rag
from app.pipeline.llm_sql import build_user_prompt
from app.database.schema_info import schema_prompt_text
from tests.conftest import TEST_TODAY


def _examples():
    return app_db.list_verified_queries()


def test_retrieve_picks_related_tables():
    ctx = rag.retrieve("결제수단별 환불 금액", _examples())
    assert ctx.tables[0] == "payments"
    ctx = rag.retrieve("기기별 로그인 회원 수", _examples())
    assert "login_logs" in ctx.tables


def test_join_path_is_completed():
    # coin_usages 와 partners 는 바로 연결되지 않음 → contents 가 자동으로 들어가야 JOIN 가능
    assert rag.connect_tables(["coin_usages", "partners"]) == ["coin_usages", "partners", "contents"]
    joins = rag.join_lines(["coin_usages", "partners", "contents"])
    assert "coin_usages.content_id = contents.content_id" in joins
    assert "contents.partner_id = partners.partner_id" in joins


def test_examples_are_retrieved_with_sql():
    ctx = rag.retrieve("작가별 매출 순위 알려줘", _examples())
    assert ctx.examples and ctx.examples[0]["question"] == "작가별 매출 TOP 10"
    assert "authors" in ctx.prompt_text and "JOIN" in ctx.prompt_text


def test_rag_prompt_is_shorter_than_full_schema():
    ctx = rag.retrieve("성별 회원 수", _examples())
    prompt = build_user_prompt("성별 회원 수", "ALL", None, TEST_TODAY, rag=ctx)
    assert "payments" not in ctx.tables
    assert len(ctx.prompt_text) < len(schema_prompt_text()) + 2000
    assert "## 관련 테이블 (RAG 검색 결과)" in prompt


def test_hybrid_modes_return_results():
    index = rag.build_index(_examples())
    for mode in ("vector", "bm25", "hybrid"):
        hits = index.search("국가별 결제 금액", 3, "schema", mode=mode)
        assert hits and hits[0].doc.meta["table"] == "payments"


def test_find_reusable_rules():
    ex = _examples()
    hit = rag.find_reusable("결제수단별 매출 알려줘", "ALL", False, ex)
    assert hit and hit["question"] == "결제수단별 매출"
    assert rag.find_reusable("결제수단별 매출 알려줘", "ALL", True, ex) is None   # 기간이 있으면 재사용 안 함
    assert rag.find_reusable("결제수단별 매출 알려줘", "JP", False, ex) is None   # 국가가 다르면 재사용 안 함
    assert rag.find_reusable("작가별 매출 TOP 5", "ALL", False, ex) is None      # 숫자가 다르면 재사용 안 함
    assert rag.find_reusable("성별 탈퇴 회원 수", "ALL", False, ex) is None       # 조건이 다르면 재사용 안 함


def test_seed_verified_queries_are_valid():
    from app.database.sqlite_client import execute_select
    from app.pipeline.sql_validator import validate_sql
    for e in _examples():
        v = validate_sql(e["sql"])
        assert v.ok, (e["question"], v.errors)
        assert execute_select(v.sql).rows, e["question"]
