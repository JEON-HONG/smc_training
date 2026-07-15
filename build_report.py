"""
build_report.py — hospital.db에서 기간별 진료과 집계 → report_data.json 생성

사용법:
    # 월별 비교 모드 (당월/전월/전년동기/누계/전년누계 자동 계산)
    python build_report.py --year 2026 --month 4
    python build_report.py --year 2026 --month 4 --dept IG,CS

    # 기간 직접 지정 모드 (기존)
    python build_report.py --from 20260401 --to 20260430
"""

import argparse
import calendar
import json
import pathlib
import sqlite3
from datetime import date, timedelta

DB_PATH = pathlib.Path(__file__).parent / "hospital.db"
OUT_PATH = pathlib.Path(__file__).parent / "report_data.json"

DEPT_ORDER = [
    "소화기내과", "순환기내과", "호흡기내과", "내분비내과", "신장내과",
    "류마티스내과", "감염내과", "외과", "심장혈관흉부외과", "신경외과", "정형외과",
]


def dept_sort_key(row):
    name = row.get("진료과명", "")
    try:
        return DEPT_ORDER.index(name)
    except ValueError:
        return len(DEPT_ORDER)


# ─── 기간 계산 헬퍼 ────────────────────────────────────────
def month_range(year: int, month: int) -> tuple[str, str]:
    """YYYYMMDD 문자열 (시작, 끝) 반환"""
    last = calendar.monthrange(year, month)[1]
    return f"{year:04d}{month:02d}01", f"{year:04d}{month:02d}{last:02d}"


def ytd_range(year: int, month: int) -> tuple[str, str]:
    """해당 연도 1월 1일 ~ 해당 월 말일"""
    last = calendar.monthrange(year, month)[1]
    return f"{year:04d}0101", f"{year:04d}{month:02d}{last:02d}"


def prev_month(year: int, month: int) -> tuple[int, int]:
    if month == 1:
        return year - 1, 12
    return year, month - 1


# ─── DB 쿼리 공통 ────────────────────────────────────────
def safe_avg(total, days, decimals=1):
    if not days:
        return None
    return round(total / days, decimals)


def query_calendar(conn, date_from: str, date_to: str) -> tuple[int, int]:
    row = conn.execute("""
        SELECT COALESCE(SUM(입원일수),0), COALESCE(SUM(경영일수),0)
        FROM db4_calendar WHERE 일자 BETWEEN ? AND ?
    """, (date_from, date_to)).fetchone()
    return (row[0], row[1]) if row else (0, 0)


def query_period(conn, date_from: str, date_to: str, depts=None) -> dict:
    """한 기간의 진료과별 지표를 딕셔너리로 반환 {진료과코드: {field:value, ...}}"""
    dept_filter = ""
    p = [date_from, date_to]
    if depts:
        ph = ",".join("?" * len(depts))
        dept_filter = f" AND 진료과코드 IN ({ph})"
        p += depts

    입원일수, 경영일수 = query_calendar(conn, date_from, date_to)

    # DB1
    ip_rows = conn.execute(f"""
        SELECT 진료과코드, 진료과명,
            SUM(재원_전체), SUM(재원_외래경유), SUM(재원_응급경유),
            SUM(실입원_전체), SUM(실입원_외래경유), SUM(실입원_응급경유),
            SUM(실퇴원_전체), SUM(실퇴원_외래경유), SUM(실퇴원_응급경유),
            SUM(수술_전체), SUM(수술_일반), SUM(수술_DSC), SUM(수술_로봇)
        FROM db1_inpatient WHERE 일자 BETWEEN ? AND ?{dept_filter}
        GROUP BY 진료과코드, 진료과명
    """, p).fetchall()

    # DB2
    op_rows = conn.execute(f"""
        SELECT 진료과코드, 진료과명,
            SUM(외래_전체), SUM(외래_신환), SUM(외래_과초진),
            SUM(외래_재초진), SUM(외래_재진),
            SUM(예약_전체), SUM(예약), SUM(당접)
        FROM db2_outpatient WHERE 일자 BETWEEN ? AND ?{dept_filter}
        GROUP BY 진료과코드, 진료과명
    """, p).fetchall()

    # DB3
    unit_rows = conn.execute(f"""
        SELECT 진료과코드, 진료과명,
            SUM(unit_전체), SUM(unit_오전), SUM(unit_오후),
            SUM(capa_전체), SUM(capa_오전), SUM(capa_오후)
        FROM db3_unit WHERE 일자 BETWEEN ? AND ?{dept_filter}
        GROUP BY 진료과코드, 진료과명
    """, p).fetchall()

    result = {}

    for r in ip_rows:
        code, name = r[0], r[1]
        재원합, 재원외, 재원응, 실입, 실입외, 실입응, 실퇴, 실퇴외, 실퇴응, 수술, 수일, 수DSC, 수봇 = r[2:]
        result[code] = {
            "진료과명": name,
            "재원_전체_평균":     safe_avg(재원합, 입원일수),
            "재원_외래경유_평균": safe_avg(재원외, 입원일수),
            "재원_응급경유_평균": safe_avg(재원응, 입원일수),
            "재원_전체_합":       재원합,
            "실입원_전체":        실입,  "실입원_외래경유": 실입외, "실입원_응급경유": 실입응,
            "실입원_전체_평균":   safe_avg(실입, 입원일수),
            "실퇴원_전체":        실퇴,  "실퇴원_외래경유": 실퇴외,
            "실퇴원_전체_평균":   safe_avg(실퇴, 입원일수),
            "수술_전체":          수술,  "수술_일반": 수일, "수술_DSC": 수DSC, "수술_로봇": 수봇,
            "수술_전체_평균":     safe_avg(수술, 경영일수),
        }

    for r in op_rows:
        code, name = r[0], r[1]
        외, 신, 과초, 재초, 재진, 예약전, 예약, 당접 = r[2:]
        d = result.setdefault(code, {"진료과명": name})
        d.update({
            "외래_전체": 외, "외래_신환": 신, "외래_과초진": 과초,
            "외래_재초진": 재초, "외래_재진": 재진,
            "외래_전체_평균": safe_avg(외, 경영일수),
            "외래_신환_평균": safe_avg(신, 경영일수),
            "외래_과초진_평균": safe_avg(과초, 경영일수),
            "예약_전체": 예약전, "예약": 예약, "당접": 당접,
        })

    for r in unit_rows:
        code, name = r[0], r[1]
        u전, u오전, u오후, c전, c오전, c오후 = r[2:]
        d = result.setdefault(code, {"진료과명": name})
        d.update({
            "unit_전체": u전, "unit_오전": u오전, "unit_오후": u오후,
            "capa_전체": c전, "capa_오전": c오전, "capa_오후": c오후,
        })

    return result, 입원일수, 경영일수


DOW_MAP = {"0":"일", "1":"월", "2":"화", "3":"수", "4":"목", "5":"금", "6":"토"}
DOW_ORDER = ["월", "화", "수", "목", "금", "토", "일"]

def _dow_expr(col="일자"):
    """SQLite에서 일자(YYYYMMDD) → 요일 번호(0=일..6=토) 변환식"""
    return f"strftime('%w', substr({col},1,4)||'-'||substr({col},5,2)||'-'||substr({col},7,2))"


def query_weekday_summary(conn, date_from: str, date_to: str, depts=None) -> dict:
    """
    당월 기간의 요일별 × 진료과별 집계.
    반환 구조:
      {
        "요일순서": ["월","화",...,"일"],
        "진료과": {
          "소화기내과": {"월": {field: val, ...}, "화": {...}, ...},
          ...
        },
        "전체합계": {"월": {field: val, ...}, ...}
      }
    """
    dept_filter = ""
    p = [date_from, date_to]
    if depts:
        ph = ",".join("?" * len(depts))
        dept_filter = f" AND 진료과코드 IN ({ph})"
        p += depts

    dow = _dow_expr()

    # 입원 지표 (DB1)
    ip_rows = conn.execute(f"""
        SELECT 진료과코드, 진료과명, {dow} as dow,
            SUM(재원_전체),
            SUM(실입원_전체), SUM(실입원_외래경유), SUM(실입원_응급경유),
            SUM(실퇴원_전체), SUM(실퇴원_외래경유), SUM(실퇴원_응급경유),
            SUM(수술_전체), SUM(수술_일반), SUM(수술_DSC), SUM(수술_로봇),
            COUNT(DISTINCT 일자)
        FROM db1_inpatient
        WHERE 일자 BETWEEN ? AND ?{dept_filter}
        GROUP BY 진료과코드, 진료과명, dow
        ORDER BY 진료과명, dow
    """, p).fetchall()

    # 외래 지표 (DB2)
    op_rows = conn.execute(f"""
        SELECT 진료과코드, {dow} as dow,
            SUM(외래_전체), SUM(외래_신환), SUM(외래_과초진),
            SUM(예약_전체), SUM(예약), SUM(당접)
        FROM db2_outpatient
        WHERE 일자 BETWEEN ? AND ?{dept_filter}
        GROUP BY 진료과코드, dow
    """, p).fetchall()

    # op 맵: {코드: {dow_num: {...}}}
    op_map: dict = {}
    for r in op_rows:
        code, dow_num = r[0], r[1]
        op_map.setdefault(code, {})[dow_num] = {
            "외래_전체": r[2], "외래_신환": r[3], "외래_과초진": r[4],
            "예약_전체": r[5], "예약": r[6], "당접": r[7],
        }

    # 결과 조립
    result: dict = {}  # {dept_name: {요일: {field: val}}}
    total: dict = {}   # {요일: {field: val}}

    for r in ip_rows:
        code, name, dow_num = r[0], r[1], r[2]
        요일 = DOW_MAP.get(dow_num, "?")
        days = r[13]  # 해당 요일 날짜 수

        ip_vals = {
            "재원_전체_합": r[3],
            "재원_전체_평균": round(r[3] / days, 1) if days else None,
            "실입원_전체": r[4], "실입원_외래경유": r[5], "실입원_응급경유": r[6],
            "실퇴원_전체": r[7], "실퇴원_외래경유": r[8], "실퇴원_응급경유": r[9],
            "수술_전체": r[10], "수술_일반": r[11], "수술_DSC": r[12], "수술_로봇": None,
            "날짜수": days,
        }
        op_vals = op_map.get(code, {}).get(dow_num, {})

        merged = {**ip_vals, **op_vals}
        result.setdefault(name, {})[요일] = merged

        # 전체 합계
        if 요일 not in total:
            total[요일] = {k: 0 for k in merged if k not in ("재원_전체_평균", "날짜수")}
            total[요일]["재원_전체_평균"] = None
            total[요일]["날짜수"] = 0
        for k, v in merged.items():
            if k in ("재원_전체_평균",): continue
            if isinstance(v, (int, float)) and v is not None:
                total[요일][k] = total[요일].get(k, 0) + v

    return {
        "요일순서": DOW_ORDER,
        "진료과": result,
        "전체합계": total,
    }


def get_dept_list(conn) -> list:
    rows = conn.execute(
        "SELECT DISTINCT 진료과코드, 진료과명 FROM db1_inpatient"
    ).fetchall()
    dept_list = [{"code": r[0], "name": r[1]} for r in rows]
    dept_list.sort(key=lambda d: dept_sort_key({"진료과명": d["name"]}))
    return dept_list


# ─── 월별 비교 모드 ────────────────────────────────────────
def build_monthly(conn, year: int, month: int, depts=None) -> dict:
    py, pm = prev_month(year, month)

    periods = {
        "당월":     month_range(year, month),
        "전월":     month_range(py, pm),
        "전년동기": month_range(year - 1, month),
        "누계":     ytd_range(year, month),
        "전년누계": ytd_range(year - 1, month),
    }

    period_data = {}
    period_days = {}
    for label, (df, dt) in periods.items():
        data, 입원일수, 경영일수 = query_period(conn, df, dt, depts)
        period_data[label] = data
        period_days[label] = {"입원일수": 입원일수, "경영일수": 경영일수, "from": df, "to": dt}

    # 진료과 목록 수집 (당월 기준, 나머지 보완)
    all_codes = set()
    for pd_data in period_data.values():
        all_codes.update(pd_data.keys())

    dept_list = get_dept_list(conn)
    known_names = {d["code"]: d["name"] for d in dept_list}

    # 진료과별 5개 기간 데이터 통합
    by_dept = {}
    for code in all_codes:
        name = known_names.get(code, period_data["당월"].get(code, {}).get("진료과명", code))
        entry = {"진료과코드": code, "진료과명": name}
        for label, pd_data in period_data.items():
            entry[label] = pd_data.get(code, {})
        by_dept[code] = entry

    # 고정 순서로 정렬
    sorted_depts = sorted(by_dept.values(), key=dept_sort_key)

    # 당월 기준 요일별 집계
    당월_from, 당월_to = periods["당월"]
    weekday_data = query_weekday_summary(conn, 당월_from, 당월_to, depts)

    return {
        "mode": "monthly",
        "year": year,
        "month": month,
        "dept_list": dept_list,
        "period_days": period_days,
        "periods": {label: (df, dt) for label, (df, dt) in periods.items()},
        "data": sorted_depts,
        "weekday_data": weekday_data,
        "generated_at": __import__("datetime").datetime.now().strftime("%Y-%m-%d %H:%M"),
    }


# ─── 기간 직접 지정 모드 (기존 호환) ─────────────────────────
def build_range(conn, date_from: str, date_to: str, depts=None) -> dict:
    data, 입원일수, 경영일수 = query_period(conn, date_from, date_to, depts)
    dept_list = get_dept_list(conn)

    inpatient = []
    outpatient = []
    unit = []
    for code, row in data.items():
        inpatient.append({k: v for k, v in row.items()
                          if k in ("진료과코드","진료과명","재원_전체_평균","재원_외래경유_평균",
                                   "재원_응급경유_평균","재원_전체_합","실입원_전체","실입원_외래경유",
                                   "실입원_응급경유","실입원_전체_평균","실퇴원_전체","실퇴원_외래경유",
                                   "실퇴원_전체_평균","수술_전체","수술_일반","수술_DSC","수술_로봇",
                                   "수술_전체_평균")} | {"진료과코드": code})
        outpatient.append({k: v for k, v in row.items()
                           if k in ("진료과코드","진료과명","외래_전체","외래_신환","외래_과초진",
                                    "외래_재초진","외래_재진","외래_전체_평균","외래_신환_평균",
                                    "외래_과초진_평균","예약_전체","예약","당접")} | {"진료과코드": code})
        unit.append({k: v for k, v in row.items()
                     if k in ("진료과코드","진료과명","unit_전체","unit_오전","unit_오후",
                              "capa_전체","capa_오전","capa_오후")} | {"진료과코드": code})

    inpatient.sort(key=dept_sort_key)
    outpatient.sort(key=dept_sort_key)
    unit.sort(key=dept_sort_key)

    return {
        "mode": "range",
        "meta": {
            "date_from": date_from, "date_to": date_to, "depts": depts,
            "입원일수": 입원일수, "경영일수": 경영일수,
            "generated_at": __import__("datetime").datetime.now().strftime("%Y-%m-%d %H:%M"),
        },
        "dept_list": dept_list,
        "inpatient": inpatient,
        "outpatient": outpatient,
        "unit": unit,
    }


# ─── main ────────────────────────────────────────
def main():
    parser = argparse.ArgumentParser(description="진료과별 실적 집계")
    parser.add_argument("--year",  type=int, help="조회 연도 (월별 모드)")
    parser.add_argument("--month", type=int, help="조회 월 (월별 모드)")
    parser.add_argument("--from",  dest="date_from", help="시작일 YYYYMMDD (기간 모드)")
    parser.add_argument("--to",    dest="date_to",   help="종료일 YYYYMMDD (기간 모드)")
    parser.add_argument("--dept",  default="", help="진료과코드 (쉼표 구분)")
    args = parser.parse_args()

    depts = [d.strip() for d in args.dept.split(",") if d.strip()] or None

    if not DB_PATH.exists():
        print(f"hospital.db 없음: {DB_PATH}\nimport_excel.py 먼저 실행하세요.")
        raise SystemExit(1)

    conn = sqlite3.connect(DB_PATH)

    if args.year and args.month:
        print(f"[월별 비교] {args.year}년 {args.month}월")
        result = build_monthly(conn, args.year, args.month, depts)
        print(f"  기간: 당월/전월/전년동기/누계/전년누계 5개 기간 생성")
        print(f"  진료과: {'전체' if not depts else ', '.join(depts)}")
        print(f"  데이터: {len(result['data'])}개 진료과")
    elif args.date_from and args.date_to:
        print(f"[기간 직접] {args.date_from} ~ {args.date_to}")
        result = build_range(conn, args.date_from, args.date_to, depts)
    else:
        parser.error("--year/--month 또는 --from/--to 중 하나를 지정하세요.")

    conn.close()

    OUT_PATH.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"저장 완료: {OUT_PATH}")


if __name__ == "__main__":
    main()
