"""
RAG 검색 — 템플릿에 없는 질문을 LLM 에 넘길 때, 스키마 전체 대신 질문과 관련된 것만 골라 넣는다.

중간 버전은 테이블 7개 설명을 통째로 프롬프트에 넣었다. 테이블이 수십~수백 개가 되면
프롬프트가 너무 길어지고 관련 없는 테이블 때문에 LLM 이 헷갈리므로 검색 방식으로 바꿨다.

검색 대상 문서 (kind)
  - schema  : 테이블 설명 (schema_info.TABLES)
  - metric  : 지표 정의 (매출·작품 매출·DAU 기준)
  - example : 관리자가 검증한 정답 쿼리 (질문 + SQL) — app_db.verified_queries

검색 방식 — 하이브리드
  1) 벡터 검색 : 글자 2~3-gram TF-IDF 벡터의 코사인 유사도
                 (한국어는 조사·어미가 붙어 단어 모양이 자주 바뀌어서 글자 단위가 잘 맞음)
  2) 키워드 검색: BM25 (단어 + 한글 2글자 조각)
  3) 두 순위를 RRF(Reciprocal Rank Fusion, k=60)로 합친다.
  회사 버전은 ChromaDB + 임베딩 모델을 쓰지만, 과제 버전은 설치 없이 바로 실행되도록
  같은 구조(벡터 + BM25 + RRF)를 파이썬으로 직접 구현했다.

검색 후 처리
  - 상위 3개 테이블 중 1순위보다 유사도가 크게 낮은 것(30% 미만)은 뺀다
  - 고른 테이블끼리 JOIN 경로가 없으면 중간 테이블을 자동으로 추가 (예: coin_usages ↔ partners 사이 contents)
  - 정답 쿼리 중 질문이 거의 같은 것이 있으면 LLM 없이 그 SQL 을 재사용 (find_reusable)
"""
from __future__ import annotations

import math
import re
import unicodedata
from collections import Counter, deque
from dataclasses import dataclass, field

from app.database.schema_info import TABLES

RRF_K = 60
TOP_TABLES = 3
TABLE_MIN_REL = 0.3         # 2·3순위 테이블은 1순위 벡터 유사도의 30% 이상일 때만 넣음 (관련 없는 테이블 제외)
TOP_METRICS = 2
TOP_EXAMPLES = 3
EXAMPLE_MIN_SIM = 0.15      # 벡터 유사도가 이보다 낮은 정답 쿼리는 예시로 넣지 않음
REUSE_MIN_SIM = 0.75        # 질문이 이 이상 같으면 정답 쿼리를 그대로 재사용

# 테이블 연결 (FK) — JOIN 경로 계산용
RELATIONS: list[tuple[str, str, str]] = [
    ("authors", "partners", "authors.partner_id = partners.partner_id"),
    ("contents", "authors", "contents.author_id = authors.author_id"),
    ("contents", "partners", "contents.partner_id = partners.partner_id"),
    ("payments", "members", "payments.member_id = members.member_id"),
    ("coin_usages", "members", "coin_usages.member_id = members.member_id"),
    ("coin_usages", "contents", "coin_usages.content_id = contents.content_id"),
    ("login_logs", "members", "login_logs.member_id = members.member_id"),
]

# 지표 정의 — 같은 '매출'이라도 기준 테이블이 달라서 LLM 이 자주 틀리는 부분
METRICS: list[dict] = [
    {"id": "platform_revenue", "title": "플랫폼 매출",
     "text": "플랫폼 매출 결제 금액 충전 매출 = payments 에서 status = 'paid' 인 amount 합계. 환불(refunded)은 제외. "
             "국가별 결제수단별 월별 매출"},
    {"id": "content_revenue", "title": "작품·업체·작가 매출",
     "text": "작품 매출 업체 매출 파트너사 매출 작가 매출 장르 매출 = coin_usages.coins 합계 × 100 (원). "
             "작품 판매 회차 구매 코인 사용 기준"},
    {"id": "active_users", "title": "DAU·MAU",
     "text": "DAU MAU 활성 사용자 접속자 방문자 = login_logs 의 COUNT(DISTINCT member_id). 로그인 기록 기준"},
    {"id": "member_status", "title": "회원 상태",
     "text": "회원 상태 활성 휴면 탈퇴 = members.status (active/dormant/withdrawn). 탈퇴일은 withdrawn_at, 가입일은 joined_at"},
]


@dataclass
class RagDoc:
    id: str
    kind: str                 # schema / metric / example
    title: str
    text: str
    meta: dict = field(default_factory=dict)


@dataclass
class Hit:
    doc: RagDoc
    score: float              # RRF 점수
    vector_sim: float         # 코사인 유사도 (0~1)
    vector_rank: int | None
    bm25_rank: int | None


# ── 토큰화 ──────────────────────────────────────────────────────────────

_WORD_RE = re.compile(r"[0-9a-z_]+|[가-힣]+")


def normalize(text: str) -> str:
    return unicodedata.normalize("NFKC", text or "").lower()


def words(text: str) -> list[str]:
    return _WORD_RE.findall(normalize(text))


def char_ngrams(text: str, ns: tuple[int, ...] = (2, 3)) -> list[str]:
    """벡터용 — 단어마다 글자 2~3-gram. 한 글자·두 글자 단어는 그대로 넣는다."""
    out: list[str] = []
    for w in words(text):
        if len(w) <= 2:
            out.append(w)
        for n in ns:
            out.extend(w[i:i + n] for i in range(len(w) - n + 1))
    return out


def bm25_tokens(text: str) -> list[str]:
    """BM25 용 — 단어 + 한글 단어의 2글자 조각 ('결제수단별' → 결제수단별, 결제, 제수, 수단, 단별)."""
    out: list[str] = []
    for w in words(text):
        out.append(w)
        if re.fullmatch(r"[가-힣]{3,}", w):
            out.extend(w[i:i + 2] for i in range(len(w) - 1))
    return out


# ── 검색기 ──────────────────────────────────────────────────────────────

class TfidfIndex:
    """글자 n-gram TF-IDF 벡터 + 코사인 유사도."""

    def __init__(self, texts: list[str]):
        grams = [Counter(char_ngrams(t)) for t in texts]
        n = len(texts)
        df = Counter(g for c in grams for g in c)
        self.idf = {g: math.log((n + 1) / (d + 1)) + 1.0 for g, d in df.items()}
        self.vectors = [self._vec(c) for c in grams]

    def _vec(self, counts: Counter) -> dict[str, float]:
        v = {g: (1 + math.log(c)) * self.idf.get(g, 0.0) for g, c in counts.items()}
        norm = math.sqrt(sum(x * x for x in v.values())) or 1.0
        return {g: x / norm for g, x in v.items() if x}

    def scores(self, query: str) -> list[float]:
        q = self._vec(Counter(char_ngrams(query)))
        return [sum(w * d.get(g, 0.0) for g, w in q.items()) for d in self.vectors]


class BM25Index:
    def __init__(self, texts: list[str], k1: float = 1.5, b: float = 0.75):
        self.docs = [Counter(bm25_tokens(t)) for t in texts]
        self.lens = [sum(d.values()) for d in self.docs]
        self.avg = (sum(self.lens) / len(self.lens)) if self.lens else 0.0
        n = len(texts)
        df = Counter(tok for d in self.docs for tok in d)
        self.idf = {t: math.log(1 + (n - c + 0.5) / (c + 0.5)) for t, c in df.items()}
        self.k1, self.b = k1, b

    def scores(self, query: str) -> list[float]:
        q = set(bm25_tokens(query))
        out = []
        for d, ln in zip(self.docs, self.lens):
            s = 0.0
            for t in q:
                f = d.get(t)
                if not f:
                    continue
                s += self.idf[t] * f * (self.k1 + 1) / (f + self.k1 * (1 - self.b + self.b * ln / (self.avg or 1)))
            out.append(s)
        return out


def _ranks(scores: list[float]) -> dict[int, int]:
    """점수 > 0 인 문서만 1부터 순위를 매긴다."""
    order = sorted((i for i, s in enumerate(scores) if s > 0), key=lambda i: scores[i], reverse=True)
    return {i: r for r, i in enumerate(order, start=1)}


class HybridIndex:
    def __init__(self, docs: list[RagDoc]):
        self.docs = docs
        texts = [f"{d.title} {d.text}" for d in docs]
        self.tfidf = TfidfIndex(texts)
        self.bm25 = BM25Index(texts)

    def search(self, query: str, k: int, kind: str | None = None, mode: str = "hybrid") -> list[Hit]:
        """mode: hybrid | vector | bm25 (vector/bm25 단독은 비교 평가용)."""
        idx = [i for i, d in enumerate(self.docs) if kind is None or d.kind == kind]
        vec_all = self.tfidf.scores(query)
        bm_all = self.bm25.scores(query)
        vec_rank = _ranks([vec_all[i] if i in idx else 0.0 for i in range(len(self.docs))])
        bm_rank = _ranks([bm_all[i] if i in idx else 0.0 for i in range(len(self.docs))])

        fused: dict[int, float] = {}
        for i in idx:
            s = 0.0
            if mode in ("hybrid", "vector") and i in vec_rank:
                s += 1.0 / (RRF_K + vec_rank[i])
            if mode in ("hybrid", "bm25") and i in bm_rank:
                s += 1.0 / (RRF_K + bm_rank[i])
            if s > 0:
                fused[i] = s
        top = sorted(fused, key=lambda i: fused[i], reverse=True)[:k]
        return [Hit(self.docs[i], fused[i], vec_all[i], vec_rank.get(i), bm_rank.get(i)) for i in top]


# ── 문서 만들기 ─────────────────────────────────────────────────────────

def schema_docs() -> list[RagDoc]:
    docs = []
    for table, info in TABLES.items():
        cols = " ".join(f"{c} {d}" for c, d in info["columns"].items())
        docs.append(RagDoc(f"schema:{table}", "schema", f"{table} {info['label']}",
                           f"{info['description']} {cols}", {"table": table}))
    return docs


def metric_docs() -> list[RagDoc]:
    return [RagDoc(f"metric:{m['id']}", "metric", m["title"], m["text"], {"metric": m["id"]}) for m in METRICS]


def example_docs(examples: list[dict]) -> list[RagDoc]:
    """examples: app_db.list_verified_queries() 결과."""
    return [
        RagDoc(f"example:{e['id']}", "example", e["question"], e.get("note") or "",
               {"id": e["id"], "question": e["question"], "sql": e["sql"], "country": e.get("country", "ALL")})
        for e in examples
    ]


def build_index(examples: list[dict]) -> HybridIndex:
    # 문서가 수십 개라 요청마다 새로 만들어도 수 ms — 정답 쿼리를 등록하면 바로 반영된다
    return HybridIndex(schema_docs() + metric_docs() + example_docs(examples))


# ── JOIN 경로 보완 ──────────────────────────────────────────────────────

def _graph() -> dict[str, set[str]]:
    g: dict[str, set[str]] = {t: set() for t in TABLES}
    for a, b, _ in RELATIONS:
        g[a].add(b)
        g[b].add(a)
    return g


def _path(a: str, b: str) -> list[str]:
    g = _graph()
    prev: dict[str, str | None] = {a: None}
    q = deque([a])
    while q:
        cur = q.popleft()
        if cur == b:
            break
        for nxt in g[cur]:
            if nxt not in prev:
                prev[nxt] = cur
                q.append(nxt)
    if b not in prev:
        return []
    out, cur = [], b
    while cur is not None:
        out.append(cur)
        cur = prev[cur]
    return out[::-1]


def connect_tables(tables: list[str]) -> list[str]:
    """고른 테이블끼리 JOIN 할 수 있게 사이에 필요한 테이블을 추가한다 (순서 유지)."""
    result = list(tables)
    for i in range(1, len(tables)):
        for t in _path(tables[0], tables[i]):
            if t not in result:
                result.append(t)
    return result


def join_lines(tables: list[str]) -> list[str]:
    s = set(tables)
    return [cond for a, b, cond in RELATIONS if a in s and b in s]


# ── 진입점 ──────────────────────────────────────────────────────────────

@dataclass
class RagContext:
    tables: list[str]
    added_tables: list[str]               # JOIN 경로 때문에 추가된 테이블
    metrics: list[dict]
    examples: list[dict]                  # {id, question, sql, score}
    prompt_text: str

    def to_dict(self, full_schema_chars: int) -> dict:
        return {
            "tables": self.tables,
            "added_tables": self.added_tables,
            "metrics": [m["title"] for m in self.metrics],
            "examples": [{"id": e["id"], "question": e["question"], "score": round(e["score"], 2)}
                         for e in self.examples],
            "prompt_chars": len(self.prompt_text),
            "full_schema_chars": full_schema_chars,
        }


def table_prompt(table: str) -> str:
    info = TABLES[table]
    lines = [f"### {table} — {info['label']}: {info['description']}"]
    lines += [f"- {c}: {d}" for c, d in info["columns"].items()]
    return "\n".join(lines)


def select_tables(index: HybridIndex, question: str, mode: str = "hybrid") -> tuple[list[str], list[str]]:
    """(검색으로 고른 테이블, JOIN 경로까지 보완한 최종 테이블)."""
    hits = index.search(question, TOP_TABLES, "schema", mode=mode)
    if not hits:
        return [], []
    top = hits[0].vector_sim
    picked = [h.doc.meta["table"] for i, h in enumerate(hits) if i == 0 or h.vector_sim >= TABLE_MIN_REL * top]
    return picked, connect_tables(picked)


def retrieve(question: str, examples: list[dict], index: HybridIndex | None = None) -> RagContext:
    index = index or build_index(examples)
    picked, tables = select_tables(index, question)
    metrics = [next(m for m in METRICS if m["id"] == h.doc.meta["metric"])
               for h in index.search(question, TOP_METRICS, "metric")]
    ex_hits = [h for h in index.search(question, TOP_EXAMPLES, "example") if h.vector_sim >= EXAMPLE_MIN_SIM]
    ex = [{**h.doc.meta, "score": h.vector_sim} for h in ex_hits]

    parts = ["## 관련 테이블 (RAG 검색 결과)"] + [table_prompt(t) for t in tables]
    joins = join_lines(tables)
    if joins:
        parts.append("## JOIN 조건\n" + "\n".join(f"- {j}" for j in joins))
    if metrics:
        parts.append("## 지표 정의\n" + "\n".join(f"- {m['title']}: {m['text']}" for m in metrics))
    if ex:
        parts.append("## 검증된 비슷한 질문과 정답 SQL (참고용)\n" +
                     "\n\n".join(f"질문: {e['question']}\n```sql\n{e['sql']}\n```" for e in ex))
    return RagContext(tables, [t for t in tables if t not in picked], metrics, ex, "\n\n".join(parts))


# ── 정답 쿼리 재사용 ────────────────────────────────────────────────────

_FILLERS = ("알려주세요", "보여주세요", "알려줘", "보여줘", "알려", "보여", "조회해줘", "조회", "뽑아줘", "구해줘",
            "해줘", "주세요", "좀", "현황", "얼마야", "얼마", "어때", "은", "는", "이", "가", "을", "를")


def _core(question: str) -> str:
    q = "".join(words(question))
    for f in sorted(_FILLERS, key=len, reverse=True):
        if len(f) >= 2:
            q = q.replace(f, "")
    return q


def question_similarity(a: str, b: str) -> float:
    """요청 표현(알려줘·보여줘 등)을 뺀 핵심 글자의 2-gram 자카드 유사도."""
    ga = {x[i:i + 2] for x in [_core(a)] for i in range(len(x) - 1)}
    gb = {x[i:i + 2] for x in [_core(b)] for i in range(len(x) - 1)}
    if not ga or not gb:
        return 0.0
    return len(ga & gb) / len(ga | gb)


def find_reusable(question: str, country: str, has_period: bool, examples: list[dict]) -> dict | None:
    """기간 표현이 없고, 국가가 같고, 숫자(TOP 5 등)가 같고, 질문이 거의 같은 정답 쿼리."""
    if has_period:
        return None
    digits = re.findall(r"\d+", question)
    best, best_sim = None, 0.0
    for e in examples:
        if e.get("country", "ALL") != country or re.findall(r"\d+", e["question"]) != digits:
            continue
        sim = question_similarity(question, e["question"])
        if sim > best_sim:
            best, best_sim = e, sim
    if best and best_sim >= REUSE_MIN_SIM:
        return {**best, "similarity": round(best_sim, 2)}
    return None
