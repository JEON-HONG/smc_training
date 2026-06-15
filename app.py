"""
app.py — FastAPI 백엔드
역할: 프론트에서 받은 {question, context}를 Ollama(qwen3.6:35b-a3b)로 전달하고
      SSE 스트리밍으로 토큰을 프론트에 반환한다.

실행: uvicorn app:app --host 0.0.0.0 --port 8000 --reload
"""

import asyncio
import json
import logging
from typing import Any, AsyncGenerator

import httpx
import numpy as np
from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

# ── 설정 ──────────────────────────────────────────────────────────────
OLLAMA_BASE  = "http://121.138.151.6:11434"
OLLAMA_URL   = f"{OLLAMA_BASE}/api/chat"
EMBED_URL    = f"{OLLAMA_BASE}/api/embeddings"
EMBED_MODEL  = "bge-m3:latest"
MODEL_NAME   = "qwen3.6:35b-a3b"
TIMEOUT_SEC  = 300
APP_PORT     = 8000

# 임베딩 유사도 임계값 — 명백히 무관한 잡음만 걸러내는 낮은 값
# (top-k 는 임계값 미만이어도 최소 1줄 보장)
SIM_THRESHOLD = 0.3
TOP_K         = 2

# Ollama 채팅 동시 호출 제한 (대형 모델은 1건씩 순차 처리)
# 임베딩은 가벼우므로 별도 세마포어 없이 처리
_chat_sem = asyncio.Semaphore(1)

# 공유 httpx 클라이언트 — 연결 풀을 재사용해 "All connection attempts failed" 방지
_http_limits = httpx.Limits(max_connections=4, max_keepalive_connections=2)
_http_client: httpx.AsyncClient | None = None


def _get_client() -> httpx.AsyncClient:
    """앱 수명 동안 재사용하는 공유 AsyncClient 반환."""
    global _http_client
    if _http_client is None or _http_client.is_closed:
        _http_client = httpx.AsyncClient(timeout=TIMEOUT_SEC, limits=_http_limits)
    return _http_client

SYSTEM_PROMPT = (
    "참고 자료에만 근거해 한국어로 간결히 답한다. "
    "자료에 없으면 '확인되지 않습니다'라고 한다."
)

# ── 근거 줄 (Python 집계값 — 모델이 새로 계산하지 않는다) ────────────
# [외래] 소화기내과 84 · 순환기내과 60 · 외과 45 · 정형외과 55 · 신경외과 22
#        01일 95 · 02일 90 · 03일 81  → 외래 총계 266
# [입원] 내과 9 · 외과 14 · 정형외과 11 → 입원 총계 34
DOCS: list[str] = [
    # ── 외래 ──────────────────────────────────────────
    "소화기내과 외래 합계 84",
    "순환기내과 외래 합계 60",
    "외과 외래 합계 45",
    "정형외과 외래 합계 55",
    "신경외과 외래 합계 22",
    "외래 총계 266",
    "외래 최다 진료과 소화기내과 84",
    "외래 최소 진료과 신경외과 22",
    "01일 외래 합계 95",
    "02일 외래 합계 90",
    "03일 외래 합계 81",
    # ── 입원 ──────────────────────────────────────────
    "내과 입원 합계 9",
    "외과 입원 합계 14",
    "정형외과 입원 합계 11",
    "입원 총계 34",
    "입원 최다 진료과 외과 14",
    "입원 최소 진료과 내과 9",
]

# 임베딩 캐시 (앱 메모리) — 첫 호출 시 채워지고 이후 재사용
_embed_cache: dict[str, np.ndarray] = {}   # text → 정규화된 벡터

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
)
logger = logging.getLogger(__name__)

# ── FastAPI 앱 ─────────────────────────────────────────────────────────
app = FastAPI(title="병원 AI 챗봇 백엔드", version="1.0.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],        # 필요시 특정 도메인으로 제한
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# ── 요청 스키마 ────────────────────────────────────────────────────────
class ChatRequest(BaseModel):
    question: str
    context: str = ""           # 프론트가 직렬화한 데이터 컨텍스트


class AggregateRecord(BaseModel):
    구분: str = ""
    진료과: str
    일자: str
    건수: Any = None   # null / 빈문자열 / 숫자 / 비숫자 문자열 모두 허용


class AggregateRequest(BaseModel):
    data: list[AggregateRecord]


class AggChatRequest(BaseModel):
    question: str
    bare: bool = False          # True → 바이브 모드: 임베딩/근거 없이 모델 단독 호출
    rows: list[AggregateRecord] = []



# ── 임베딩 헬퍼 ───────────────────────────────────────────────────────
async def _embed(text: str) -> np.ndarray:
    """단건 텍스트를 bge-m3 로 임베딩하고 정규화된 벡터를 반환."""
    if text in _embed_cache:
        return _embed_cache[text]

    client = _get_client()
    r = await client.post(EMBED_URL, json={"model": EMBED_MODEL, "prompt": text})
    r.raise_for_status()
    raw = np.array(r.json()["embedding"], dtype=np.float32)

    vec = raw / (np.linalg.norm(raw) + 1e-9)   # L2 정규화
    _embed_cache[text] = vec
    return vec


async def _ensure_evidence_embedded() -> None:
    """앱 시작 후 첫 호출 시 DOCS 전체를 임베딩·캐시한다."""
    uncached = [line for line in DOCS if line not in _embed_cache]
    if not uncached:
        return
    logger.info("근거 줄 임베딩 시작 (%d줄)…", len(uncached))
    for line in uncached:
        await _embed(line)
    logger.info("근거 줄 임베딩 완료 (총 %d줄 캐시)", len(_embed_cache))


def _q_tokens(question: str) -> list[str]:
    """질문을 공백으로 분리하고 조사·구두점을 제거한 2자 이상 토큰 목록 반환.

    strip_chars: 체언 뒤에 붙는 조사(격조사·접속조사·보조사) 및 구두점.
    예) '외래랑' → '외래', '입원에서' → '입원', '몇건?' → '몇건'
    """
    strip_chars = "?!.,~()[]은는이가을를의도에서로부터까지랑이랑와과하고"
    return [t.strip(strip_chars) for t in question.split()
            if len(t.strip(strip_chars)) >= 2]


def _kw_score(tokens: list[str], line: str) -> int:
    """토큰 중 근거줄에 부분문자열로 포함되는 개수를 반환."""
    return sum(1 for t in tokens if t in line)


async def _retrieve(question: str, k: int = TOP_K) -> list[dict]:
    """
    근거줄 검색 — 키워드 매칭(primary) + 코사인 유사도(secondary).

    점수 = kw_match_count * 10 + cosine
    반환: [{"line": "...", "score": 0.71}, ...] — cosine 값을 score 로 노출
    """
    await _ensure_evidence_embedded()
    q_vec  = await _embed(question)
    tokens = _q_tokens(question)

    scored: list[tuple[float, float, str]] = []   # (hybrid, cos, line)
    for line in DOCS:
        ev_vec = _embed_cache[line]
        cos    = float(np.dot(q_vec, ev_vec))
        kw     = _kw_score(tokens, line)
        hybrid = kw * 10.0 + cos
        scored.append((hybrid, cos, line))

    scored.sort(key=lambda x: x[0], reverse=True)

    top = [
        {"line": line, "score": round(cos, 3)}
        for hybrid, cos, line in scored[:k]
        if hybrid >= SIM_THRESHOLD
    ]
    if not top:
        hybrid0, cos0, line0 = scored[0]
        top = [{"line": line0, "score": round(cos0, 3)}]

    logger.info(
        "retrieve | q=%s | tokens=%s | top%d=%s",
        question, tokens, k,
        [(d["line"], d["score"]) for d in top],
    )
    return top


# ── 집계 헬퍼 (숫자는 Python이 계산, 모델 호출 없음) ──────────────────
def _compute_agg(records: list[AggregateRecord]) -> dict:
    """
    rows → { dept_sum, date_sum, total, max_depts, min_depts,
              zero_count, excluded_count, sources }
    sources: 사람이 읽는 근거 줄 목록 (모델 컨텍스트용)
    """
    from collections import defaultdict

    dept_sum: dict[str, int] = defaultdict(int)
    date_sum: dict[str, int] = defaultdict(int)
    zero_count = 0
    excluded_count = 0

    for rec in records:
        raw = rec.건수
        if raw is None or (isinstance(raw, str) and raw.strip() == ""):
            건수 = 0
            zero_count += 1
        elif isinstance(raw, (int, float)):
            건수 = int(raw)
        else:
            try:
                건수 = int(float(str(raw).strip()))
            except ValueError:
                excluded_count += 1
                continue
        dept_sum[rec.진료과] += 건수
        date_sum[rec.일자]   += 건수

    total = sum(dept_sum.values())

    # 최다·최소 진료과
    max_val  = max(dept_sum.values(), default=0)
    min_val  = min(dept_sum.values(), default=0)
    max_depts = [d for d, v in dept_sum.items() if v == max_val]
    min_depts = [d for d, v in dept_sum.items() if v == min_val]

    # 근거 줄 생성
    sources: list[str] = []
    for dept, val in dept_sum.items():
        sources.append(f"{dept} 외래 합계 {val}")
    sources.append(f"총계 {total}")
    sources.append(f"최다 {' · '.join(max_depts)} {max_val}")
    sources.append(f"최소 {' · '.join(min_depts)} {min_val}")
    if zero_count:
        sources.append(f"0으로 처리한 항목 {zero_count}건")
    if excluded_count:
        sources.append(f"집계 제외 {excluded_count}건 (비숫자)")

    return {
        "dept_sum":      dict(dept_sum),
        "date_sum":      dict(date_sum),
        "total":         total,
        "max_depts":     max_depts,
        "max_val":       max_val,
        "min_depts":     min_depts,
        "min_val":       min_val,
        "zero_count":    zero_count,
        "excluded_count": excluded_count,
        "sources":       sources,
    }


# ── /health ────────────────────────────────────────────────────────────
@app.get("/health")
async def health_check():
    """서버 및 Ollama 연결 상태 확인"""
    try:
        client = _get_client()
        r = await client.get("http://121.138.151.6:11434/api/tags")
        models = [m["name"] for m in r.json().get("models", [])]
        ollama_ok = MODEL_NAME in models
    except Exception as e:
        return {
            "status": "degraded",
            "ollama": "unreachable",
            "error": str(e),
        }

    return {
        "status": "ok" if ollama_ok else "degraded",
        "ollama": "reachable",
        "model": MODEL_NAME,
        "model_available": ollama_ok,
    }


# ── SSE 스트리밍 제너레이터 ────────────────────────────────────────────
async def stream_ollama(question: str, context: str) -> AsyncGenerator[str, None]:
    """Ollama에서 토큰을 받아 SSE 형식으로 yield."""
    messages = [
        {"role": "system", "content": SYSTEM_PROMPT},
    ]

    # 컨텍스트가 있으면 user 메시지에 함께 전달
    user_content = (
        f"[참고 자료]\n{context}\n\n[질문]\n{question}"
        if context.strip()
        else question
    )
    messages.append({"role": "user", "content": user_content})

    payload = {
        "model": MODEL_NAME,
        "messages": messages,
        "stream": True,
        "options": {
            "temperature": 0.6,
            "top_p": 0.95,
        },
    }

    logger.info("Ollama 요청 시작 | 질문: %.80s …", question)

    try:
        async with httpx.AsyncClient(timeout=TIMEOUT_SEC) as client:
            async with client.stream("POST", OLLAMA_URL, json=payload) as resp:
                resp.raise_for_status()
                async for raw_line in resp.aiter_lines():
                    if not raw_line.strip():
                        continue
                    try:
                        chunk = json.loads(raw_line)
                    except json.JSONDecodeError:
                        continue

                    token = chunk.get("message", {}).get("content", "")
                    done  = chunk.get("done", False)

                    if token:
                        # SSE 포맷: "data: <JSON>\n\n"
                        yield f"data: {json.dumps({'token': token}, ensure_ascii=False)}\n\n"

                    if done:
                        logger.info("Ollama 응답 완료")
                        yield f"data: {json.dumps({'done': True})}\n\n"
                        return

    except httpx.HTTPStatusError as e:
        logger.error("Ollama HTTP 오류: %s", e)
        yield f"data: {json.dumps({'error': f'Ollama 오류: {e.response.status_code}'})}\n\n"
    except httpx.RequestError as e:
        logger.error("Ollama 연결 오류: %s", e)
        yield f"data: {json.dumps({'error': 'Ollama에 연결할 수 없습니다.'})}\n\n"
    except Exception as e:
        logger.error("예상치 못한 오류: %s", e)
        yield f"data: {json.dumps({'error': str(e)})}\n\n"

    yield f"data: {json.dumps({'done': True})}\n\n"


# ── POST /api/aggregate ────────────────────────────────────────────────
@app.post("/api/aggregate")
async def aggregate(body: AggregateRequest):
    """
    요청: { "data": [{"구분":"...", "진료과":"...", "일자":"...", "건수":N}, ...] }
    응답: 진료과별 합계 / 일자별 합계 / 총계 / 검증
    (AI 모델 호출 없이 Python으로 직접 계산)
    """
    from collections import defaultdict

    dept_sum: dict[str, int] = defaultdict(int)
    date_sum: dict[str, int] = defaultdict(int)
    zero_count    = 0   # null / 빈값 → 0 처리한 건수
    excluded_count = 0  # 비숫자 문자열 → 집계 제외 건수

    for rec in body.data:
        raw = rec.건수

        # ── 케이스 1: None 또는 빈 문자열 → 0으로 처리
        if raw is None or (isinstance(raw, str) and raw.strip() == ""):
            건수 = 0
            zero_count += 1

        # ── 케이스 2: 이미 정수/실수
        elif isinstance(raw, (int, float)):
            건수 = int(raw)

        # ── 케이스 3: 숫자로 변환 가능한 문자열
        else:
            try:
                건수 = int(float(str(raw).strip()))
            except ValueError:
                # 비숫자 문자열(예: "결측") → 집계 제외
                excluded_count += 1
                continue

        dept_sum[rec.진료과] += 건수
        date_sum[rec.일자]   += 건수

    dept_total = sum(dept_sum.values())
    date_total = sum(date_sum.values())
    total      = dept_total   # 진료과별 합산을 총계로 사용

    return {
        "진료과별": [{"진료과": k, "합계": v} for k, v in dept_sum.items()],
        "일자별":   [{"일자": k, "합계": v} for k, v in sorted(date_sum.items())],
        "총계": total,
        "검증": {
            "진료과합_총합": dept_total,
            "일자합_총합":   date_total,
            "총계":          total,
            "일치": dept_total == date_total == total,
        },
        "품질": {
            "영처리건수":  zero_count,
            "제외건수":    excluded_count,
        },
    }


# ── POST /api/aggchat ──────────────────────────────────────────────────
AGGCHAT_SYSTEM = (
    "아래 [근거] 에 질문의 답이 실제로 있으면 그 숫자를 출처와 함께 한국어로 짧게 답한다. "
    "[근거] 에 질문에 대한 값이 없으면 '자료에서 확인되지 않습니다'라고 답한다. "
    "숫자를 새로 만들거나 계산·추정하지 않는다. 근거에 적힌 값을 그대로 인용한다."
)


@app.post("/api/aggchat")
async def aggchat(body: AggChatRequest):
    """
    요청: { "question": "..." }  (rows 는 옵션)
    처리:
      1단 — bge-m3 임베딩으로 DOCS 에서 top-k 근거 줄 검색
      2단 — 검색된 근거만 컨텍스트에 넣어 qwen3.6 호출 (stream:false)
    응답: { "answer": "...", "sources": ["채택된 근거 줄", ...] }
    """
    # ── 1단: 임베딩 검색 (하네스 모드만) ────────────────────────────
    sources: list[dict] = []

    if body.bare:
        # 바이브 모드 — 근거 없이 모델이 알고 있는 대로 답변
        logger.info("aggchat [VIBE] | 질문=%.60s", body.question)
        system_content = "한국어로 간결하게 답한다."
    else:
        # 하네스 모드 — 임베딩 검색 후 근거 주입
        try:
            sources = await _retrieve(body.question, k=TOP_K)
        except Exception as e:
            logger.error("임베딩 검색 오류: %s", e)
            sources = [{"line": line, "score": 0.0} for line in DOCS]
        logger.info(
            "aggchat [HARNESS] | 질문=%.60s | 근거=%s",
            body.question, [d["line"] for d in sources],
        )
        evidence_block = "\n".join(f"- {d['line']}" for d in sources)
        system_content = f"{AGGCHAT_SYSTEM}\n\n[근거]\n{evidence_block}"

    # ── 2단: 채팅 모델 호출 ──────────────────────────────────────────
    messages = [
        {"role": "system", "content": system_content},
        {"role": "user",   "content": body.question},
    ]
    payload = {
        "model":    MODEL_NAME,
        "messages": messages,
        "stream":   False,
        "options":  {"temperature": 0.3, "top_p": 0.9},
    }

    # 세마포어로 Ollama 채팅 호출 직렬화 + 최대 3회 재시도
    MAX_RETRY   = 3
    RETRY_DELAY = 3.0   # 초
    data: dict | None = None
    last_err: Exception | None = None

    async with _chat_sem:
        for attempt in range(1, MAX_RETRY + 1):
            try:
                client = _get_client()
                resp   = await client.post(OLLAMA_URL, json=payload)
                resp.raise_for_status()
                data   = resp.json()
                break   # 성공 시 루프 탈출
            except httpx.HTTPStatusError as e:
                logger.error("aggchat HTTP 오류(시도 %d): %s", attempt, e)
                last_err = e
                break   # HTTP 오류는 재시도 의미 없음
            except (httpx.ConnectError, httpx.RemoteProtocolError, httpx.RequestError) as e:
                logger.warning("aggchat 연결 오류(시도 %d/%d): %s", attempt, MAX_RETRY, e)
                last_err = e
                if attempt < MAX_RETRY:
                    await asyncio.sleep(RETRY_DELAY)

    if data is None:
        msg = (
            "잠시 후 다시 시도해 주세요. (AI 서버 일시 과부하)"
            if isinstance(last_err, (httpx.ConnectError, httpx.RemoteProtocolError))
            else f"Ollama 오류: {last_err}"
        )
        logger.error("aggchat 최종 실패: %s", last_err)
        return {"answer": msg, "sources": sources}

    answer = data.get("message", {}).get("content", "").strip()
    logger.info("aggchat 응답 완료 | answer=%.80s …", answer)
    return {"answer": answer, "sources": sources}


# ── POST /api/chat ──────────────────────────────────────────────────────
@app.post("/api/chat")
async def chat(body: ChatRequest):
    """
    요청: { "question": "...", "context": "..." }
    응답: SSE 스트림 — data: {"token": "..."} 또는 data: {"done": true}
    """
    logger.info(
        "채팅 요청 | question=%.60s | context_len=%d",
        body.question,
        len(body.context),
    )
    return StreamingResponse(
        stream_ollama(body.question, body.context),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",   # nginx 버퍼링 비활성화
        },
    )


# ── 직접 실행 ───────────────────────────────────────────────────────────
if __name__ == "__main__":
    import uvicorn
    uvicorn.run("app:app", host="0.0.0.0", port=APP_PORT, reload=True)
