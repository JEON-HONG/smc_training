import streamlit as st
import pandas as pd
import plotly.graph_objects as go
from datetime import date, timedelta
from io import BytesIO
import json
import copy

from config import (
    WARD_CONFIG, WARD_TYPE_ORDER, WARD_TO_TYPE, ALL_WARDS,
    get_billing_month, get_billing_quarter,
    DEFAULT_GRADE_CONFIG, DEFAULT_MEMO, GRADE_COLORS,
)
from grades import load_grade_config, save_grade_config, calc_grade
from database import init_db, upsert_record, delete_record, fetch_records, fetch_date_records

st.set_page_config(page_title="간호등급 관리", layout="wide", page_icon="🏥")
init_db()


# ── 사이드바 네비게이션 ──────────────────────────────────────────
PAGES = ["📋 데이터 입력", "🔍 일별 조회", "📊 월별/분기별 집계", "📈 추이 시각화", "⚙️ 등급 기준 설정"]
with st.sidebar:
    st.title("간호등급 관리")
    page = st.radio("메뉴", PAGES, label_visibility="collapsed")

# ── 공통 유틸 ────────────────────────────────────────────────────
def grade_color(grade: str) -> str:
    return GRADE_COLORS.get(grade, "#888888")

def styled_grade(grade: str) -> str:
    c = grade_color(grade)
    return f'<span style="color:{c};font-weight:bold">{grade}</span>'

def records_to_df(records: list[dict]) -> pd.DataFrame:
    if not records:
        return pd.DataFrame()
    df = pd.DataFrame(records)
    df["record_date"] = pd.to_datetime(df["record_date"])
    df["ratio"] = (df["patients"] / df["nurses"]).round(3)
    df["grade"] = df.apply(lambda r: calc_grade(r["ratio"], r["ward_type"]), axis=1)
    df["billing_month"] = df.apply(
        lambda r: get_billing_month(r["record_date"].date(), r["ward_type"]), axis=1
    )
    df["billing_quarter"] = df["billing_month"].apply(get_billing_quarter)
    return df

def df_to_excel(df: pd.DataFrame) -> bytes:
    buf = BytesIO()
    with pd.ExcelWriter(buf, engine="openpyxl") as writer:
        df.to_excel(writer, index=False, sheet_name="데이터")
    return buf.getvalue()


# ══════════════════════════════════════════════════════════════════
# 1. 데이터 입력
# ══════════════════════════════════════════════════════════════════
if page == PAGES[0]:
    st.header("📋 데이터 입력")
    st.caption("날짜를 선택하면 기존 데이터가 자동으로 불러와집니다. 수정 후 저장하면 덮어씁니다.")

    sel_date = st.date_input("날짜 선택", value=date.today())
    existing = fetch_date_records(sel_date)

    with st.form("input_form"):
        input_vals: dict[str, tuple[float, float]] = {}

        for wtype in WARD_TYPE_ORDER:
            st.subheader(wtype)
            wards = WARD_CONFIG[wtype]
            cols = st.columns(min(len(wards), 4))
            for i, ward in enumerate(wards):
                col = cols[i % 4]
                prev = existing.get(ward, {})
                with col:
                    st.markdown(f"**{ward}**")
                    p = st.number_input(
                        "실환자수", min_value=0.0, step=0.1, format="%.1f",
                        value=float(prev.get("patients", 0.0)),
                        key=f"p_{ward}"
                    )
                    n = st.number_input(
                        "간호사수", min_value=0.0, step=0.1, format="%.1f",
                        value=float(prev.get("nurses", 0.0)),
                        key=f"n_{ward}"
                    )
                    input_vals[ward] = (p, n)

        submitted = st.form_submit_button("💾 저장", use_container_width=True)

    if submitted:
        saved = 0
        for ward, (p, n) in input_vals.items():
            if p > 0 or n > 0:
                upsert_record(sel_date, ward, WARD_TO_TYPE[ward], p, n)
                saved += 1
        st.success(f"{saved}개 병동 데이터가 저장되었습니다. ({sel_date})")


# ══════════════════════════════════════════════════════════════════
# 2. 일별 데이터 조회
# ══════════════════════════════════════════════════════════════════
elif page == PAGES[1]:
    st.header("🔍 일별 데이터 조회")

    c1, c2, c3 = st.columns(3)
    with c1:
        start = st.date_input("시작일", value=date.today() - timedelta(days=30))
    with c2:
        end = st.date_input("종료일", value=date.today())
    with c3:
        type_filter = st.multiselect("병동 유형", WARD_TYPE_ORDER, default=WARD_TYPE_ORDER)

    records = fetch_records(start, end, type_filter or None)
    df = records_to_df(records)

    if df.empty:
        st.info("해당 기간에 데이터가 없습니다.")
    else:
        display = df[["id", "record_date", "ward_type", "ward_code",
                       "patients", "nurses", "ratio", "grade"]].copy()
        display.columns = ["ID", "날짜", "유형", "병동", "실환자수", "간호사수", "비율", "등급"]
        display["날짜"] = display["날짜"].dt.strftime("%Y-%m-%d")

        st.dataframe(
            display.drop(columns=["ID"]),
            use_container_width=True,
            hide_index=True,
        )
        st.caption(f"총 {len(df)}건")

        with st.expander("행 삭제"):
            del_id = st.number_input("삭제할 ID", min_value=1, step=1)
            if st.button("삭제"):
                delete_record(int(del_id))
                st.success(f"ID {del_id} 삭제되었습니다.")
                st.rerun()

        st.download_button(
            "📥 Excel 다운로드",
            data=df_to_excel(display.drop(columns=["ID"])),
            file_name=f"일별데이터_{start}_{end}.xlsx",
            mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        )


# ══════════════════════════════════════════════════════════════════
# 3. 월별 / 분기별 집계
# ══════════════════════════════════════════════════════════════════
elif page == PAGES[2]:
    st.header("📊 월별 / 분기별 집계")

    records = fetch_records()
    df = records_to_df(records)

    if df.empty:
        st.info("저장된 데이터가 없습니다.")
    else:
        tab_m, tab_q = st.tabs(["월별", "분기별"])

        def build_agg(df: pd.DataFrame, period_col: str) -> pd.DataFrame:
            agg = (
                df.groupby([period_col, "ward_type", "ward_code"])
                .agg(avg_patients=("patients", "mean"),
                     avg_nurses=("nurses", "mean"))
                .reset_index()
            )
            agg["avg_patients"] = agg["avg_patients"].round(2)
            agg["avg_nurses"]   = agg["avg_nurses"].round(2)
            agg["avg_ratio"]    = (agg["avg_patients"] / agg["avg_nurses"]).round(3)
            agg["grade"]        = agg.apply(
                lambda r: calc_grade(r["avg_ratio"], r["ward_type"]), axis=1
            )
            return agg

        def show_agg(agg: pd.DataFrame, period_col: str):
            type_filter = st.multiselect(
                "병동 유형 필터", WARD_TYPE_ORDER, default=WARD_TYPE_ORDER,
                key=f"filter_{period_col}"
            )
            sub = agg[agg["ward_type"].isin(type_filter)].copy()

            # 등급 색상 조건부 서식을 위한 스타일 함수
            def color_grade(val):
                c = GRADE_COLORS.get(val, "#888")
                return f"color: {c}; font-weight: bold"

            rename = {
                period_col: "기간", "ward_type": "유형", "ward_code": "병동",
                "avg_patients": "평균 실환자수", "avg_nurses": "평균 간호사수",
                "avg_ratio": "평균 비율", "grade": "산출 등급"
            }
            sub = sub.rename(columns=rename).sort_values(["기간", "유형", "병동"])

            styled = sub.style.applymap(color_grade, subset=["산출 등급"])
            st.dataframe(styled, use_container_width=True, hide_index=True)
            st.caption(f"총 {len(sub)}건")

            st.download_button(
                "📥 Excel 다운로드",
                data=df_to_excel(sub),
                file_name=f"집계_{period_col}.xlsx",
                mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                key=f"dl_{period_col}"
            )

        with tab_m:
            agg_m = build_agg(df, "billing_month")
            show_agg(agg_m, "billing_month")

        with tab_q:
            agg_q = build_agg(df, "billing_quarter")
            show_agg(agg_q, "billing_quarter")


# ══════════════════════════════════════════════════════════════════
# 4. 추이 시각화
# ══════════════════════════════════════════════════════════════════
elif page == PAGES[3]:
    st.header("📈 추이 시각화")

    records = fetch_records()
    df = records_to_df(records)

    if df.empty:
        st.info("저장된 데이터가 없습니다.")
    else:
        c1, c2, c3 = st.columns(3)
        with c1:
            period_unit = st.radio("기간 단위", ["월별", "분기별"], horizontal=True)
        with c2:
            metric = st.selectbox("지표", ["평균 비율", "평균 실환자수", "평균 간호사수"])
        with c3:
            type_sel = st.multiselect("병동 유형", WARD_TYPE_ORDER, default=WARD_TYPE_ORDER)

        period_col = "billing_month" if period_unit == "월별" else "billing_quarter"

        sub = df[df["ward_type"].isin(type_sel)]
        agg = (
            sub.groupby([period_col, "ward_type", "ward_code"])
            .agg(avg_patients=("patients", "mean"),
                 avg_nurses=("nurses", "mean"))
            .reset_index()
        )
        agg["avg_ratio"] = (agg["avg_patients"] / agg["avg_nurses"]).round(3)
        agg["grade"] = agg.apply(
            lambda r: calc_grade(r["avg_ratio"], r["ward_type"]), axis=1
        )

        metric_col = {"평균 비율": "avg_ratio",
                      "평균 실환자수": "avg_patients",
                      "평균 간호사수": "avg_nurses"}[metric]

        ward_sel = st.multiselect(
            "병동 선택 (비워두면 전체)",
            sorted(sub["ward_code"].unique().tolist()),
        )
        if ward_sel:
            agg = agg[agg["ward_code"].isin(ward_sel)]

        # ── Plotly 라인 차트
        fig = go.Figure()
        for ward in sorted(agg["ward_code"].unique()):
            wdf = agg[agg["ward_code"] == ward].sort_values(period_col)
            fig.add_trace(go.Scatter(
                x=wdf[period_col],
                y=wdf[metric_col],
                mode="lines+markers",
                name=ward,
                hovertemplate=(
                    f"<b>{ward}</b><br>"
                    f"기간: %{{x}}<br>"
                    f"{metric}: %{{y:.3f}}<br>"
                    "등급: %{customdata}<extra></extra>"
                ),
                customdata=wdf["grade"],
            ))

        fig.update_layout(
            height=480,
            xaxis_title=period_unit,
            yaxis_title=metric,
            legend_title="병동",
            hovermode="x unified",
        )
        st.plotly_chart(fig, use_container_width=True)

        # ── 요약 테이블
        rename = {
            period_col: "기간", "ward_type": "유형", "ward_code": "병동",
            "avg_patients": "평균 실환자수", "avg_nurses": "평균 간호사수",
            "avg_ratio": "평균 비율", "grade": "산출 등급"
        }
        tbl = agg.rename(columns=rename).sort_values(["기간", "유형", "병동"])

        def color_grade(val):
            c = GRADE_COLORS.get(val, "#888")
            return f"color: {c}; font-weight: bold"

        st.dataframe(
            tbl.style.applymap(color_grade, subset=["산출 등급"]),
            use_container_width=True,
            hide_index=True,
        )


# ══════════════════════════════════════════════════════════════════
# 5. 등급 기준 설정
# ══════════════════════════════════════════════════════════════════
elif page == PAGES[4]:
    st.header("⚙️ 등급 기준 설정")
    st.caption("각 유형별 등급 기준을 확인하고 수정할 수 있습니다. '저장' 후 모든 집계에 즉시 반영됩니다.")

    cfg = load_grade_config()
    memo_current = cfg.get("memo", "")
    last_updated = cfg.get("last_updated", "-")
    st.info(f"현재 기준: **{memo_current}** | 최종 수정: {last_updated}")

    tabs = st.tabs(WARD_TYPE_ORDER)
    new_cfg: dict = {}

    for tab, wtype in zip(tabs, WARD_TYPE_ORDER):
        with tab:
            rows = cfg.get(wtype, [])
            st.markdown(f"**{wtype}** — 비율 = 실입원환자수 ÷ 간호사수")
            st.markdown("등급이 좋을수록 비율이 낮습니다 (간호사가 더 충분).")

            new_rows = []
            header_cols = st.columns([2, 3, 3, 1])
            header_cols[0].markdown("**등급명**")
            header_cols[1].markdown("**비율 하한 (이상)**")
            header_cols[2].markdown("**비율 상한 (미만)**")
            header_cols[3].markdown("**색상**")

            for idx, row in enumerate(rows):
                c0, c1, c2, c3 = st.columns([2, 3, 3, 1])
                grade_name = c0.text_input(
                    "등급", value=row["grade"], key=f"gn_{wtype}_{idx}",
                    label_visibility="collapsed"
                )
                min_val = c1.number_input(
                    "하한", value=float(row["min"]), step=0.01, format="%.2f",
                    key=f"mn_{wtype}_{idx}", label_visibility="collapsed"
                )
                max_val = c2.number_input(
                    "상한", value=float(row["max"]) if row["max"] < 9999 else 99.0,
                    step=0.01, format="%.2f",
                    key=f"mx_{wtype}_{idx}", label_visibility="collapsed"
                )
                color = GRADE_COLORS.get(grade_name, "#888888")
                c3.markdown(
                    f'<div style="width:24px;height:24px;border-radius:4px;'
                    f'background:{color};margin-top:6px"></div>',
                    unsafe_allow_html=True
                )
                new_rows.append({
                    "grade": grade_name,
                    "min": round(min_val, 4),
                    "max": round(max_val if max_val < 99.0 else 9999.0, 4),
                })
            new_cfg[wtype] = new_rows

    st.divider()
    c_memo, c_btn1, c_btn2 = st.columns([4, 1, 1])
    new_memo = c_memo.text_input(
        "수정 메모 (고시 번호, 시행일 등)", value=memo_current,
        placeholder="예: 고시 제2024-XXX호 기준 (2025.1.1 시행)"
    )
    save_clicked  = c_btn1.button("💾 저장", use_container_width=True)
    reset_clicked = c_btn2.button("🔄 기본값 초기화", use_container_width=True)

    if save_clicked:
        save_grade_config(new_cfg, new_memo)
        st.success("등급 기준이 저장되었습니다.")
        st.rerun()

    if reset_clicked:
        save_grade_config(copy.deepcopy(DEFAULT_GRADE_CONFIG), DEFAULT_MEMO)
        st.success("기본값(건강보험 고시 기준)으로 초기화되었습니다.")
        st.rerun()
