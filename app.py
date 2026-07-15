"""
app.py — FastAPI 백엔드
역할: 프론트에서 받은 {question, context}를 Ollama(qwen3.6:35b-a3b)로 전달하고
      SSE 스트리밍으로 토큰을 프론트에 반환한다.

실행: uvicorn app:app --host 0.0.0.0 --port 8000 --reload
"""

import asyncio
import base64 as _b64
import hashlib as _hl
import hmac as _hmac
import json
import logging
import os as _os
import pathlib
import re
import secrets as _sec
import sqlite3
import time as _time
from collections import defaultdict
from datetime import datetime
from typing import Any, AsyncGenerator

import httpx
import numpy as np
from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

# ── 설정 ──────────────────────────────────────────────────────────────
OLLAMA_BASE  = "http://121.138.151.6:11500"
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

# ── DB 경로 및 요일 한국어 레이블 ─────────────────────────────────────
DB_PATH    = pathlib.Path(__file__).parent / "hospital.db"
WEEKDAY_KR = ["월요일", "화요일", "수요일", "목요일", "금요일", "토요일", "일요일"]


def _build_docs_from_db() -> tuple[list[str], frozenset[str]]:
    """hospital.db에서 진료과·월·요일별 집계 근거줄을 자동 생성한다.
    Returns (docs, depts_seen).  DB가 없으면 ([], frozenset()) 반환.

    파생 지표 (연간·월별·월×요일별 3단계 생성):
      신환율     = 신환 ÷ 외래전체 × 100
      과초진율   = 과초진 ÷ 외래전체 × 100
      초진율     = (신환+과초진) ÷ 외래전체 × 100
      예약율     = 예약전체 ÷ 외래전체 × 100
      당접율     = 당접 ÷ 외래전체 × 100
      UNIT당외래 = 외래전체 ÷ unit전체  (일별 비율의 평균, DB2+DB3)
    """
    if not DB_PATH.exists():
        return [], frozenset()

    conn = sqlite3.connect(str(DB_PATH))
    docs: list[str] = []
    depts_seen: set[str] = set()

    def _dt(s: str) -> datetime | None:
        try:
            return datetime.strptime(str(s)[:8], "%Y%m%d")
        except Exception:
            return None

    # ── DB3 UNIT 맵: (일자8자리, 진료과명) → unit_전체 ───────────────────
    unit_map: dict[tuple[str, str], int] = {}
    try:
        for _dept, _일자, _u in conn.execute(
            "SELECT 진료과명, 일자, unit_전체 FROM db3_unit"
        ).fetchall():
            unit_map[(str(_일자)[:8], _dept)] = int(_u or 0)
    except Exception:
        pass

    # ── DB2 외래 (전체·신환·과초진·재진·예약전체·예약·당접) ──────────────
    try:
        rows2 = conn.execute(
            "SELECT 진료과명, 일자, 외래_전체, 외래_신환, 외래_과초진, 외래_재진, "
            "예약_전체, 예약, 당접 "
            "FROM db2_outpatient"
        ).fetchall()
    except Exception:
        rows2 = []

    # row = (전체, 신환, 과초진, 재진, 예약전체, 예약, 당접, unit)
    out: dict = defaultdict(lambda: defaultdict(lambda: defaultdict(list)))
    out_yr: dict = defaultdict(list)

    for dept, 일자, 전체, 신환, 과초진, 재진, 예약전체, 예약, 당접 in rows2:
        dt = _dt(일자)
        if not dt:
            continue
        depts_seen.add(dept)
        unit = unit_map.get((str(일자)[:8], dept), 0)
        row = (
            int(전체 or 0), int(신환 or 0), int(과초진 or 0), int(재진 or 0),
            int(예약전체 or 0), int(예약 or 0), int(당접 or 0), unit,
        )
        out[dept][dt.month][WEEKDAY_KR[dt.weekday()]].append(row)
        out_yr[dept].append(row)

    for dept in out_yr:
        yr = out_yr[dept]
        yr_t   = sum(r[0] for r in yr)
        yr_n   = sum(r[1] for r in yr)
        yr_f   = sum(r[2] for r in yr)
        yr_res = sum(r[4] for r in yr)
        yr_dj  = sum(r[6] for r in yr)
        docs.append(f"{dept} 2026년 외래 합계 {yr_t}명")
        docs.append(f"{dept} 2026년 신환 합계 {yr_n}명")
        if yr_t:
            docs.append(f"{dept} 2026년 신환율 {yr_n/yr_t*100:.1f}%")
            docs.append(f"{dept} 2026년 과초진율 {yr_f/yr_t*100:.1f}%")
            docs.append(f"{dept} 2026년 초진율 {(yr_n+yr_f)/yr_t*100:.1f}%")
            docs.append(f"{dept} 2026년 예약율 {yr_res/yr_t*100:.1f}%")
            docs.append(f"{dept} 2026년 당접율 {yr_dj/yr_t*100:.1f}%")
        yr_unit = [r[0]/r[7] for r in yr if r[7] > 0]
        if yr_unit:
            docs.append(f"{dept} 2026년 UNIT당외래 평균 {sum(yr_unit)/len(yr_unit):.1f}명")

        for m, wd_dict in out[dept].items():
            mo_all = [r for wdl in wd_dict.values() for r in wdl]
            mo_t   = sum(r[0] for r in mo_all)
            mo_n   = sum(r[1] for r in mo_all)
            mo_f   = sum(r[2] for r in mo_all)
            mo_r   = sum(r[3] for r in mo_all)
            mo_res = sum(r[4] for r in mo_all)
            mo_dj  = sum(r[6] for r in mo_all)
            docs.append(f"{dept} 2026년 {m}월 외래 합계 {mo_t}명")
            docs.append(f"{dept} 2026년 {m}월 신환 합계 {mo_n}명")
            docs.append(f"{dept} 2026년 {m}월 과초진 합계 {mo_f}명")
            docs.append(f"{dept} 2026년 {m}월 재진 합계 {mo_r}명")
            if mo_t:
                docs.append(f"{dept} 2026년 {m}월 신환율 {mo_n/mo_t*100:.1f}%")
                docs.append(f"{dept} 2026년 {m}월 과초진율 {mo_f/mo_t*100:.1f}%")
                docs.append(f"{dept} 2026년 {m}월 초진율 {(mo_n+mo_f)/mo_t*100:.1f}%")
                docs.append(f"{dept} 2026년 {m}월 예약율 {mo_res/mo_t*100:.1f}%")
                docs.append(f"{dept} 2026년 {m}월 당접율 {mo_dj/mo_t*100:.1f}%")
            mo_unit = [r[0]/r[7] for r in mo_all if r[7] > 0]
            if mo_unit:
                docs.append(f"{dept} 2026년 {m}월 UNIT당외래 평균 {sum(mo_unit)/len(mo_unit):.1f}명")

            for wd, wd_rows in wd_dict.items():
                cnt = len(wd_rows)
                if cnt == 0:
                    continue
                avg_t = round(sum(r[0] for r in wd_rows) / cnt)
                avg_n = round(sum(r[1] for r in wd_rows) / cnt)
                avg_f = round(sum(r[2] for r in wd_rows) / cnt)
                avg_r = round(sum(r[3] for r in wd_rows) / cnt)
                docs.append(f"{dept} 2026년 {m}월 {wd} 외래 평균 {avg_t}명")
                docs.append(f"{dept} 2026년 {m}월 {wd} 신환 평균 {avg_n}명")
                docs.append(f"{dept} 2026년 {m}월 {wd} 과초진 평균 {avg_f}명")
                docs.append(f"{dept} 2026년 {m}월 {wd} 재진 평균 {avg_r}명")
                # 파생 지표: 해당 요일 기간 합계 기반 비율
                wd_t   = sum(r[0] for r in wd_rows)
                wd_n   = sum(r[1] for r in wd_rows)
                wd_f   = sum(r[2] for r in wd_rows)
                wd_res = sum(r[4] for r in wd_rows)
                wd_dj  = sum(r[6] for r in wd_rows)
                if wd_t:
                    docs.append(f"{dept} 2026년 {m}월 {wd} 신환율 {wd_n/wd_t*100:.1f}%")
                    docs.append(f"{dept} 2026년 {m}월 {wd} 과초진율 {wd_f/wd_t*100:.1f}%")
                    docs.append(f"{dept} 2026년 {m}월 {wd} 초진율 {(wd_n+wd_f)/wd_t*100:.1f}%")
                    docs.append(f"{dept} 2026년 {m}월 {wd} 예약율 {wd_res/wd_t*100:.1f}%")
                    docs.append(f"{dept} 2026년 {m}월 {wd} 당접율 {wd_dj/wd_t*100:.1f}%")
                wd_unit = [r[0]/r[7] for r in wd_rows if r[7] > 0]
                if wd_unit:
                    docs.append(f"{dept} 2026년 {m}월 {wd} UNIT당외래 평균 {sum(wd_unit)/len(wd_unit):.1f}명")

    # ── 진료과 순위 DOCS (월별 + 월×요일별) ─────────────────────────────
    def _rank_doc(label: str, dept_val: dict, fmt: str) -> str | None:
        """dept_val = {dept: float}. 내림차순 전체 순위 줄을 반환."""
        if not dept_val:
            return None
        ranked = sorted(dept_val.items(), key=lambda x: x[1], reverse=True)
        parts = " ".join(
            f"{i+1}위 {d} {fmt.format(v)}"
            for i, (d, v) in enumerate(ranked)
        )
        return f"{label} 진료과순위: {parts}"

    months_set = sorted({m for dept in out for m in out[dept]})

    for m in months_set:
        # 월별 집계
        mo_dept: dict = {}
        for dept in out:
            if m not in out[dept]:
                continue
            mo_all = [r for wdl in out[dept][m].values() for r in wdl]
            if not mo_all:
                continue
            t   = sum(r[0] for r in mo_all)
            n   = sum(r[1] for r in mo_all)
            f   = sum(r[2] for r in mo_all)
            res = sum(r[4] for r in mo_all)
            dj  = sum(r[6] for r in mo_all)
            mo_dept[dept] = (t, n, f, res, dj)

        lb = f"2026년 {m}월"
        for line in [
            _rank_doc(f"{lb} 외래환자수", {d: v[0]                  for d, v in mo_dept.items()},              "{:.0f}명"),
            _rank_doc(f"{lb} 신환율",     {d: v[1]/v[0]*100         for d, v in mo_dept.items() if v[0]},     "{:.1f}%"),
            _rank_doc(f"{lb} 과초진율",   {d: v[2]/v[0]*100         for d, v in mo_dept.items() if v[0]},     "{:.1f}%"),
            _rank_doc(f"{lb} 초진율",     {d: (v[1]+v[2])/v[0]*100 for d, v in mo_dept.items() if v[0]},     "{:.1f}%"),
            _rank_doc(f"{lb} 예약율",     {d: v[3]/v[0]*100         for d, v in mo_dept.items() if v[0]},     "{:.1f}%"),
            _rank_doc(f"{lb} 당접율",     {d: v[4]/v[0]*100         for d, v in mo_dept.items() if v[0]},     "{:.1f}%"),
        ]:
            if line:
                docs.append(line)

        # 월×요일 집계
        wds_set = sorted({wd for dept in out for wd in out[dept].get(m, {})})
        for wd in wds_set:
            wd_dept: dict = {}
            for dept in out:
                if m not in out[dept] or wd not in out[dept][m]:
                    continue
                wd_rows = out[dept][m][wd]
                if not wd_rows:
                    continue
                t   = sum(r[0] for r in wd_rows)
                n   = sum(r[1] for r in wd_rows)
                f   = sum(r[2] for r in wd_rows)
                res = sum(r[4] for r in wd_rows)
                dj  = sum(r[6] for r in wd_rows)
                ur  = [r[0]/r[7] for r in wd_rows if r[7] > 0]
                wd_dept[dept] = (t, n, f, res, dj, sum(ur)/len(ur) if ur else None)

            lb2 = f"2026년 {m}월 {wd}"
            rank_lines = [
                _rank_doc(f"{lb2} 외래환자수", {d: v[0]                  for d, v in wd_dept.items()},             "{:.0f}명"),
                _rank_doc(f"{lb2} 신환율",     {d: v[1]/v[0]*100         for d, v in wd_dept.items() if v[0]},    "{:.1f}%"),
                _rank_doc(f"{lb2} 과초진율",   {d: v[2]/v[0]*100         for d, v in wd_dept.items() if v[0]},    "{:.1f}%"),
                _rank_doc(f"{lb2} 초진율",     {d: (v[1]+v[2])/v[0]*100 for d, v in wd_dept.items() if v[0]},    "{:.1f}%"),
                _rank_doc(f"{lb2} 예약율",     {d: v[3]/v[0]*100         for d, v in wd_dept.items() if v[0]},    "{:.1f}%"),
                _rank_doc(f"{lb2} 당접율",     {d: v[4]/v[0]*100         for d, v in wd_dept.items() if v[0]},    "{:.1f}%"),
                _rank_doc(f"{lb2} UNIT당외래", {d: v[5]                  for d, v in wd_dept.items() if v[5]},    "{:.1f}명"),
            ]
            docs.extend(line for line in rank_lines if line)

    # ── 월별 추이 DOCS (증가/감소/추이 복합 질문 대응) ──────────────────
    dept_mo: dict = defaultdict(dict)  # dept → {month: (t,n,f,res,dj)}
    for dept in out:
        for m in out[dept]:
            mo_all = [r for wdl in out[dept][m].values() for r in wdl]
            t   = sum(r[0] for r in mo_all)
            n   = sum(r[1] for r in mo_all)
            f   = sum(r[2] for r in mo_all)
            res = sum(r[4] for r in mo_all)
            dj  = sum(r[6] for r in mo_all)
            dept_mo[dept][m] = (t, n, f, res, dj)

    ordered_months = sorted({m for d in dept_mo for m in dept_mo[d]})

    # 진료과별 월별 외래환자수 추이 1줄 (특정 과 추이 질문 대응)
    for dept in dept_mo:
        vals = " ".join(
            f"{m}월 {dept_mo[dept].get(m, (0,))[0]}명"
            for m in ordered_months
        )
        docs.append(f"{dept} 2026년 월별 외래환자수 추이: {vals}")

    # 연속 월 증감 순위 및 최대증가/최대감소 요약
    mo_max_inc: list[str] = []
    mo_max_dec: list[str] = []
    for i in range(len(ordered_months) - 1):
        m1, m2 = ordered_months[i], ordered_months[i + 1]
        chg: dict[str, int] = {}
        for dept in dept_mo:
            v1 = dept_mo[dept].get(m1, (0,))[0]
            v2 = dept_mo[dept].get(m2, (0,))[0]
            chg[dept] = v2 - v1
        ranked_chg = sorted(chg.items(), key=lambda x: x[1], reverse=True)
        parts = " ".join(
            f"{j+1}위 {d} {v:+.0f}명" for j, (d, v) in enumerate(ranked_chg)
        )
        docs.append(f"2026년 {m1}월→{m2}월 외래환자수 증감 진료과순위: {parts}")
        if ranked_chg:
            mo_max_inc.append(f"{m1}→{m2}월 {ranked_chg[0][0]} {ranked_chg[0][1]:+.0f}명")
            mo_max_dec.append(f"{m1}→{m2}월 {ranked_chg[-1][0]} {ranked_chg[-1][1]:+.0f}명")

    # 전체기간 누적 증감 순위 (1월 → 마지막 월)
    if len(ordered_months) >= 2:
        m0, m_end = ordered_months[0], ordered_months[-1]
        overall: dict[str, int] = {
            d: dept_mo[d].get(m_end, (0,))[0] - dept_mo[d].get(m0, (0,))[0]
            for d in dept_mo
        }
        ranked_ov = sorted(overall.items(), key=lambda x: x[1], reverse=True)
        parts = " ".join(
            f"{j+1}위 {d} {v:+.0f}명" for j, (d, v) in enumerate(ranked_ov)
        )
        docs.append(f"2026년 {m0}월→{m_end}월 외래환자수 누적증감 진료과순위: {parts}")

    # 요약 2줄: "월별로 가장 많이 증가/감소한 진료과" 질문 직접 대응
    if mo_max_inc:
        docs.append(
            "2026년 1~6월 외래환자수 월별 최대증가진료과: " + " / ".join(mo_max_inc)
        )
    if mo_max_dec:
        docs.append(
            "2026년 1~6월 외래환자수 월별 최대감소진료과: " + " / ".join(mo_max_dec)
        )

    # ── DB1 입원 (재원·실입원·실퇴원·수술) ──────────────────────────────
    try:
        rows1 = conn.execute(
            "SELECT 진료과명, 일자, 재원_전체, 실입원_전체, 실퇴원_전체, 수술_전체 "
            "FROM db1_inpatient"
        ).fetchall()
    except Exception:
        rows1 = []

    inp_yr: dict = defaultdict(list)
    inp_mo: dict = defaultdict(lambda: defaultdict(list))

    for dept, 일자, 재원, 실입원, 실퇴원, 수술 in rows1:
        dt = _dt(일자)
        if not dt:
            continue
        depts_seen.add(dept)
        row = (int(재원 or 0), int(실입원 or 0), int(실퇴원 or 0), int(수술 or 0))
        inp_yr[dept].append(row)
        inp_mo[dept][dt.month].append(row)

    for dept in inp_yr:
        docs.append(f"{dept} 2026년 재원환자 합계 {sum(r[0] for r in inp_yr[dept])}명")
        docs.append(f"{dept} 2026년 실입원 합계 {sum(r[1] for r in inp_yr[dept])}명")
        docs.append(f"{dept} 2026년 실퇴원 합계 {sum(r[2] for r in inp_yr[dept])}명")
        docs.append(f"{dept} 2026년 수술 합계 {sum(r[3] for r in inp_yr[dept])}건")
        for m, mo_rows in inp_mo[dept].items():
            docs.append(f"{dept} 2026년 {m}월 재원환자 합계 {sum(r[0] for r in mo_rows)}명")
            docs.append(f"{dept} 2026년 {m}월 실입원 합계 {sum(r[1] for r in mo_rows)}명")
            docs.append(f"{dept} 2026년 {m}월 실퇴원 합계 {sum(r[2] for r in mo_rows)}명")
            docs.append(f"{dept} 2026년 {m}월 수술 합계 {sum(r[3] for r in mo_rows)}건")

    conn.close()
    return docs, frozenset(depts_seen)


# DOCS·KNOWN_DEPTS 초기화 — hospital.db 우선, 없으면 빈 기본값
_db_docs, _db_depts = _build_docs_from_db()
DOCS: list[str] = _db_docs if _db_docs else [
    "소화기내과 외래 합계 84", "외래 총계 266",  # DB 없을 때 최소 fallback
]

# 임베딩 캐시 (앱 메모리) — 첫 호출 시 채워지고 이후 재사용
_embed_cache: dict[str, np.ndarray] = {}   # text → 정규화된 벡터

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
)
logger = logging.getLogger(__name__)

# ── 인증 시스템 ────────────────────────────────────────────────────────
_SECRET_FILE = pathlib.Path(__file__).parent / ".secret_key"
if _SECRET_FILE.exists():
    _AUTH_SECRET = _SECRET_FILE.read_text().strip()
else:
    _AUTH_SECRET = _sec.token_hex(32)
    _SECRET_FILE.write_text(_AUTH_SECRET)

USERS_FILE = pathlib.Path(__file__).parent / "users.json"
_TOKEN_TTL  = 8 * 3600  # 8시간 유효


def _hash_pw(pw: str) -> str:
    salt = _os.urandom(16).hex()
    h = _hl.pbkdf2_hmac("sha256", pw.encode(), salt.encode(), 100_000).hex()
    return f"{salt}:{h}"


def _verify_pw(pw: str, stored: str) -> bool:
    try:
        salt, h = stored.split(":", 1)
        return _hl.pbkdf2_hmac("sha256", pw.encode(), salt.encode(), 100_000).hex() == h
    except Exception:
        return False


def _make_token(username: str, role: str) -> str:
    exp = int(_time.time()) + _TOKEN_TTL
    payload = _b64.b64encode(
        json.dumps({"u": username, "r": role, "exp": exp}).encode()
    ).decode()
    sig = _hmac.new(_AUTH_SECRET.encode(), payload.encode(), _hl.sha256).hexdigest()
    return f"{payload}.{sig}"


def _verify_token(token: str) -> dict | None:
    try:
        payload_b64, sig = token.rsplit(".", 1)
        exp_sig = _hmac.new(
            _AUTH_SECRET.encode(), payload_b64.encode(), _hl.sha256
        ).hexdigest()
        if not _hmac.compare_digest(sig, exp_sig):
            return None
        data = json.loads(_b64.b64decode(payload_b64))
        if data.get("exp", 0) < _time.time():
            return None
        return data
    except Exception:
        return None


def _load_users() -> dict:
    if USERS_FILE.exists():
        return json.loads(USERS_FILE.read_text(encoding="utf-8"))
    users = {
        "admin":   {"name": "부서장",  "role": "admin",  "pw": _hash_pw("Admin@1234")},
        "user1":   {"name": "부서원1", "role": "member", "pw": _hash_pw("Change@1234")},
        "user2":   {"name": "부서원2", "role": "member", "pw": _hash_pw("Change@1234")},
        "user3":   {"name": "부서원3", "role": "member", "pw": _hash_pw("Change@1234")},
    }
    USERS_FILE.write_text(json.dumps(users, ensure_ascii=False, indent=2), encoding="utf-8")
    return users


def _get_token(request: Request) -> dict | None:
    auth = request.headers.get("Authorization", "")
    if auth.startswith("Bearer "):
        return _verify_token(auth[7:])
    return None


def _require_auth(request: Request) -> dict:
    user = _get_token(request)
    if not user:
        raise HTTPException(status_code=401, detail="인증이 필요합니다.")
    return user


def _require_admin(request: Request) -> dict:
    user = _require_auth(request)
    if user.get("r") != "admin":
        raise HTTPException(status_code=403, detail="관리자 권한이 필요합니다.")
    return user


# ── FastAPI 앱 ─────────────────────────────────────────────────────────
app = FastAPI(title="병원 AI 챗봇 백엔드", version="1.0.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],        # 필요시 특정 도메인으로 제한
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.on_event("startup")
async def _startup_warmup():
    """서버 시작과 동시에 DOCS 임베딩을 백그라운드에서 워밍한다.
    첫 요청 전에 캐시가 완성되지 않아도 키워드 전용 검색으로 즉시 답변 가능.
    """
    asyncio.create_task(_ensure_evidence_embedded())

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
    """DOCS 전체를 임베딩·캐시한다 (startup 백그라운드에서 호출)."""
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

    임베딩 캐시가 아직 완성되지 않은 경우(서버 시작 직후 워밍 중)에는
    코사인 계산을 건너뛰고 키워드 매칭만으로 즉시 응답한다.

    점수 = kw_match_count * 10 + cosine(캐시 완성 시)
    반환: [{"line": "...", "score": 0.71}, ...] — cosine 값을 score 로 노출
    """
    tokens = _q_tokens(question)
    cache_ready = len(_embed_cache) >= len(DOCS)

    scored: list[tuple[float, float, str]] = []   # (hybrid, cos, line)

    if cache_ready:
        # 하이브리드: 키워드 + 코사인
        q_vec = await _embed(question)
        for line in DOCS:
            ev_vec = _embed_cache[line]
            cos    = float(np.dot(q_vec, ev_vec))
            kw     = _kw_score(tokens, line)
            scored.append((kw * 10.0 + cos, cos, line))
    else:
        # 워밍 중: 키워드 전용 (즉시 응답)
        logger.info("임베딩 워밍 중 (%d/%d) — 키워드 전용 검색", len(_embed_cache), len(DOCS))
        for line in DOCS:
            kw = _kw_score(tokens, line)
            scored.append((float(kw), 0.0, line))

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
        "retrieve | q=%s | tokens=%s | cache_ready=%s | top%d=%s",
        question, tokens, cache_ready, k,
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
        r = await client.get(f"{OLLAMA_BASE}/api/tags")   # OLLAMA_BASE 재사용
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
async def aggregate(request: Request, body: AggregateRequest):
    """
    요청: { "data": [{"구분":"...", "진료과":"...", "일자":"...", "건수":N}, ...] }
    응답: 진료과별 합계 / 일자별 합계 / 총계 / 검증
    (AI 모델 호출 없이 Python으로 직접 계산)
    """
    _require_auth(request)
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


# ── POST /api/aggchat/stream (SSE) ────────────────────────────────────
async def _stream_aggchat(question: str, bare: bool) -> AsyncGenerator[str, None]:
    """SSE 스트리밍: [하네스] sources 이벤트 → token 이벤트들 → done 이벤트"""
    # ── 화이트리스트 pre-check (하네스 모드만) ───────────────────────
    if not bare and _check_unknown_dept(question):
        logger.info("stream [HARNESS] 미지 진료과 → 즉시 거절 | 질문=%.60s", question)
        yield f"data: {json.dumps({'token': '확인되지 않습니다.'}, ensure_ascii=False)}\n\n"
        yield "event: done\ndata: {}\n\n"
        return

    sources: list[dict] = []

    if bare:
        system_content = "한국어로 간결하게 답한다."
        logger.info("aggchat stream [VIBE] | 질문=%.60s", question)
    else:
        try:
            sources = await _retrieve(question, k=TOP_K)
        except Exception as e:
            logger.error("임베딩 검색 오류: %s", e)
            sources = [{"line": line, "score": 0.0} for line in DOCS]

        evidence_block = "\n".join(f"- {d['line']}" for d in sources)
        system_content = (
            f"{AGGCHAT_SYSTEM}\n\n[근거]\n{evidence_block}"
        )
        logger.info(
            "aggchat stream [HARNESS] | 질문=%.60s | 근거=%s",
            question, [d["line"] for d in sources],
        )
        # 근거 줄을 sources 이벤트로 먼저 전송
        yield (
            f"event: sources\n"
            f"data: {json.dumps(sources, ensure_ascii=False)}\n\n"
        )

    messages = [
        {"role": "system", "content": system_content},
        {"role": "user",   "content": question},
    ]
    payload = {
        "model":    MODEL_NAME,
        "messages": messages,
        "stream":   True,
        "options":  {"temperature": 0.3, "top_p": 0.9},
    }

    err_msg: str | None = None
    async with _chat_sem:
        # 세마포어는 Ollama 스트림이 완전히 끝날 때까지만 잡는다.
        # done / error yield 는 블록 밖에서 수행해 다음 요청 대기 시간을 최소화한다.
        try:
            client = _get_client()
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
                        yield f"data: {json.dumps({'token': token}, ensure_ascii=False)}\n\n"

                    if done:
                        logger.info("aggchat stream 완료")
                        break   # ← async with 블록을 정상 종료 → 세마포어 즉시 해제

        except Exception as e:
            logger.error("aggchat stream 오류: %s", e)
            err_msg = str(e)

    # ── 세마포어 해제 후 종료 이벤트 전송 ──────────────────────────
    if err_msg:
        yield f"event: error\ndata: {json.dumps({'error': err_msg}, ensure_ascii=False)}\n\n"
    yield "event: done\ndata: {}\n\n"


@app.post("/api/aggchat/stream")
async def aggchat_stream(request: Request, body: AggChatRequest):
    """
    요청: { "question": "...", "bare": false }
    응답: SSE 스트림
      - event: sources  data: [{"line":"...", "score":0.71}, ...]  (하네스 모드만)
      - data: {"token": "..."}  (반복)
      - event: done  data: {}
    """
    _require_auth(request)
    return StreamingResponse(
        _stream_aggchat(body.question, body.bare),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
        },
    )


# ── POST /api/aggchat ──────────────────────────────────────────────────
AGGCHAT_SYSTEM = (
    "아래 [근거]에 질문의 답이 실제로 있으면 그 숫자를 출처와 함께 한국어로 짧게 답한다. "
    "[근거]가 비어 있거나 질문에 대한 값이 없으면 반드시 '확인되지 않습니다'라고만 답한다. "
    "숫자를 새로 만들거나 계산·추정하지 않는다. 근거에 적힌 값을 그대로 인용한다. "
    "근거에 없는 진료과나 지표는 절대로 언급하지 않는다."
)

# 화이트리스트: DB에서 읽은 실제 진료과명 (없으면 기본값)
KNOWN_DEPTS: frozenset[str] = _db_depts if _db_depts else frozenset({
    "소화기내과", "순환기내과", "외과", "정형외과", "신경외과", "내과",
})
_DEPT_RE = re.compile(r"[가-힣]{1,8}과")   # 한국어 진료과명 패턴 (내과·외과·○○과 등)
# 패턴에는 걸리지만 진료과명이 아닌 일반 명사
_GENERIC_TERMS = frozenset({"진료과", "외과계", "내과계", "진과"})


def _check_unknown_dept(question: str) -> bool:
    """질문에 진료과명이 포함되어 있는데 화이트리스트에 없으면 True 반환.
    '진료과' 같은 일반 명사는 제외한다.
    """
    for m in _DEPT_RE.finditer(question):
        dept = m.group()
        if dept in _GENERIC_TERMS:
            continue
        if dept not in KNOWN_DEPTS:
            return True
    return False


@app.post("/api/aggchat")
async def aggchat(request: Request, body: AggChatRequest):
    """
    요청: { "question": "..." }  (rows 는 옵션)
    처리:
      1단 — bge-m3 임베딩으로 DOCS 에서 top-k 근거 줄 검색
      2단 — 검색된 근거만 컨텍스트에 넣어 qwen3.6 호출 (stream:false)
    응답: { "answer": "...", "sources": ["채택된 근거 줄", ...] }
    """
    _require_auth(request)
    # ── 0단: 화이트리스트 pre-check (하네스 모드만) ─────────────────
    if not body.bare and _check_unknown_dept(body.question):
        logger.info("aggchat [HARNESS] 미지 진료과 → 즉시 거절 | 질문=%.60s", body.question)
        return {"answer": "확인되지 않습니다.", "sources": []}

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
async def chat(request: Request, body: ChatRequest):
    """
    요청: { "question": "...", "context": "..." }
    응답: SSE 스트림 — data: {"token": "..."} 또는 data: {"done": true}
    """
    _require_auth(request)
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


# ── 인증 API ────────────────────────────────────────────────────────────
class LoginRequest(BaseModel):
    username: str
    password: str


class UserCreateRequest(BaseModel):
    username: str
    name: str
    role: str = "member"
    password: str


class UserUpdateRequest(BaseModel):
    name: str | None = None
    role: str | None = None
    password: str | None = None


@app.post("/api/login")
async def login(body: LoginRequest):
    users = _load_users()
    u = users.get(body.username)
    if not u or not _verify_pw(body.password, u["pw"]):
        raise HTTPException(status_code=401, detail="아이디 또는 비밀번호가 올바르지 않습니다.")
    token = _make_token(body.username, u["role"])
    logger.info("로그인 성공 | user=%s role=%s", body.username, u["role"])
    return {"token": token, "name": u["name"], "role": u["role"]}


@app.get("/api/me")
async def me(request: Request):
    user = _require_auth(request)
    users = _load_users()
    u = users.get(user["u"], {})
    return {"username": user["u"], "name": u.get("name", ""), "role": user["r"]}


# ── 관리자 전용: 사용자 관리 ────────────────────────────────────────────
@app.get("/api/admin/users")
async def admin_list_users(request: Request):
    _require_admin(request)
    users = _load_users()
    return [{"username": k, "name": v["name"], "role": v["role"]} for k, v in users.items()]


@app.post("/api/admin/users")
async def admin_create_user(body: UserCreateRequest, request: Request):
    actor = _require_admin(request)
    users = _load_users()
    if body.username in users:
        raise HTTPException(status_code=409, detail="이미 존재하는 사용자입니다.")
    users[body.username] = {"name": body.name, "role": body.role, "pw": _hash_pw(body.password)}
    USERS_FILE.write_text(json.dumps(users, ensure_ascii=False, indent=2), encoding="utf-8")
    logger.info("AUDIT | 계정생성 | admin=%s | target=%s | name=%s | role=%s", actor["u"], body.username, body.name, body.role)
    return {"ok": True}


@app.put("/api/admin/users/{username}")
async def admin_update_user(username: str, body: UserUpdateRequest, request: Request):
    actor = _require_admin(request)
    users = _load_users()
    if username not in users:
        raise HTTPException(status_code=404, detail="사용자를 찾을 수 없습니다.")
    changed: list[str] = []
    if body.name is not None:
        users[username]["name"] = body.name
        changed.append("이름")
    if body.role is not None:
        users[username]["role"] = body.role
        changed.append("역할")
    if body.password is not None:
        users[username]["pw"] = _hash_pw(body.password)
        changed.append("비밀번호")
    USERS_FILE.write_text(json.dumps(users, ensure_ascii=False, indent=2), encoding="utf-8")
    logger.info("AUDIT | 계정수정 | admin=%s | target=%s | changed=%s", actor["u"], username, ",".join(changed))
    return {"ok": True}


@app.delete("/api/admin/users/{username}")
async def admin_delete_user(username: str, request: Request):
    actor = _require_admin(request)
    users = _load_users()
    if username not in users:
        raise HTTPException(status_code=404, detail="사용자를 찾을 수 없습니다.")
    admins = [k for k, v in users.items() if v["role"] == "admin"]
    if users[username]["role"] == "admin" and len(admins) <= 1:
        raise HTTPException(status_code=400, detail="마지막 관리자 계정은 삭제할 수 없습니다.")
    deleted_name = users[username].get("name", "")
    del users[username]
    USERS_FILE.write_text(json.dumps(users, ensure_ascii=False, indent=2), encoding="utf-8")
    logger.info("AUDIT | 계정삭제 | admin=%s | target=%s | name=%s", actor["u"], username, deleted_name)
    return {"ok": True}


# ── 직접 실행 ───────────────────────────────────────────────────────────
if __name__ == "__main__":
    import uvicorn
    uvicorn.run("app:app", host="0.0.0.0", port=APP_PORT, reload=True)
