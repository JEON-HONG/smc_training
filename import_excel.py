"""
import_excel.py — 기초데이터 엑셀을 hospital.db(SQLite)에 누적 import

사용법:
    python import_excel.py 기초데이터SAMPLE.xlsx
    python import_excel.py 기초데이터2026-05.xlsx
"""

import sys
import sqlite3
import pathlib
import pandas as pd


DB_PATH = pathlib.Path(__file__).parent / "hospital.db"


def init_db(conn: sqlite3.Connection) -> None:
    conn.executescript("""
        CREATE TABLE IF NOT EXISTS db1_inpatient (
            일자 TEXT,
            진료과코드 TEXT,
            진료과명 TEXT,
            재원_전체 INTEGER,
            재원_외래경유 INTEGER,
            재원_응급경유 INTEGER,
            실입원_전체 INTEGER,
            실입원_외래경유 INTEGER,
            실입원_응급경유 INTEGER,
            실퇴원_전체 INTEGER,
            실퇴원_외래경유 INTEGER,
            실퇴원_응급경유 INTEGER,
            수술_전체 INTEGER,
            수술_일반 INTEGER,
            수술_DSC INTEGER,
            수술_로봇 INTEGER,
            PRIMARY KEY (일자, 진료과코드)
        );

        CREATE TABLE IF NOT EXISTS db2_outpatient (
            일자 TEXT,
            진료과코드 TEXT,
            진료과명 TEXT,
            외래_전체 INTEGER,
            외래_신환 INTEGER,
            외래_과초진 INTEGER,
            외래_재초진 INTEGER,
            외래_재진 INTEGER,
            예약_전체 INTEGER,
            예약 INTEGER,
            당접 INTEGER,
            PRIMARY KEY (일자, 진료과코드)
        );

        CREATE TABLE IF NOT EXISTS db3_unit (
            일자 TEXT,
            진료과코드 TEXT,
            진료과명 TEXT,
            unit_전체 INTEGER,
            unit_오전 INTEGER,
            unit_오후 INTEGER,
            capa_전체 INTEGER,
            capa_오전 INTEGER,
            capa_오후 INTEGER,
            PRIMARY KEY (일자, 진료과코드)
        );

        CREATE TABLE IF NOT EXISTS db4_calendar (
            일자 TEXT PRIMARY KEY,
            입원일수 INTEGER,
            경영일수 INTEGER
        );
    """)
    conn.commit()


def to_int(val) -> int:
    try:
        return int(val)
    except (TypeError, ValueError):
        return 0


def parse_db1(xl: pd.ExcelFile) -> pd.DataFrame:
    df = xl.parse("DB1", header=None)
    # 헤더 행 탐색: '일자' 가 있는 행
    header_row = None
    for i, row in df.iterrows():
        if "일자" in row.values:
            header_row = i
            break
    if header_row is None:
        raise ValueError("DB1 시트에서 '일자' 헤더를 찾을 수 없습니다.")
    df.columns = df.iloc[header_row]
    df = df.iloc[header_row + 1:].reset_index(drop=True)
    df = df.dropna(subset=[df.columns[0]])  # 일자 없는 행 제거
    return df


def import_db1(conn: sqlite3.Connection, xl: pd.ExcelFile) -> tuple[int, int]:
    df = xl.parse("DB1", header=None)

    # 헤더 구조 파악: 2행 헤더 (대분류 + 소분류)
    # 실제 컬럼 위치를 직접 지정
    raw = xl.parse("DB1", header=[0, 1])

    # 컬럼명 평탄화
    cols = []
    for top, sub in raw.columns:
        top = str(top).strip()
        sub = str(sub).strip()
        if top.startswith("Unnamed"):
            cols.append(sub)
        elif sub.startswith("Unnamed"):
            cols.append(top)
        else:
            cols.append(f"{top}_{sub}")
    raw.columns = cols
    raw = raw.dropna(subset=[raw.columns[0]])

    added = updated = 0
    cur = conn.cursor()

    for _, row in raw.iterrows():
        일자 = str(row.iloc[0]).strip().split(".")[0]
        if not 일자.isdigit():
            continue
        진료과코드 = str(row.iloc[2]).strip()
        진료과명 = str(row.iloc[3]).strip()

        vals = [to_int(v) for v in row.iloc[4:]]
        # 컬럼 순서: 재원3 + 실입원3 + 실퇴원3 + 수술4 = 13개
        if len(vals) < 13:
            vals += [0] * (13 - len(vals))

        cur.execute("SELECT 1 FROM db1_inpatient WHERE 일자=? AND 진료과코드=?", (일자, 진료과코드))
        exists = cur.fetchone()

        cur.execute("""
            INSERT OR REPLACE INTO db1_inpatient VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
        """, (일자, 진료과코드, 진료과명, *vals[:13]))

        if exists:
            updated += 1
        else:
            added += 1

    conn.commit()
    return added, updated


def import_db2(conn: sqlite3.Connection, xl: pd.ExcelFile) -> tuple[int, int]:
    raw = xl.parse("DB2", header=[0, 1])

    cols = []
    for top, sub in raw.columns:
        top = str(top).strip()
        sub = str(sub).strip()
        if top.startswith("Unnamed"):
            cols.append(sub)
        elif sub.startswith("Unnamed"):
            cols.append(top)
        else:
            cols.append(f"{top}_{sub}")
    raw.columns = cols
    raw = raw.dropna(subset=[raw.columns[0]])

    added = updated = 0
    cur = conn.cursor()

    for _, row in raw.iterrows():
        일자 = str(row.iloc[0]).strip().split(".")[0]
        if not 일자.isdigit():
            continue
        진료과코드 = str(row.iloc[2]).strip()
        진료과명 = str(row.iloc[3]).strip()

        vals = [to_int(v) for v in row.iloc[4:]]
        if len(vals) < 8:
            vals += [0] * (8 - len(vals))

        cur.execute("SELECT 1 FROM db2_outpatient WHERE 일자=? AND 진료과코드=?", (일자, 진료과코드))
        exists = cur.fetchone()

        cur.execute("""
            INSERT OR REPLACE INTO db2_outpatient VALUES (?,?,?,?,?,?,?,?,?,?,?)
        """, (일자, 진료과코드, 진료과명, *vals[:8]))

        if exists:
            updated += 1
        else:
            added += 1

    conn.commit()
    return added, updated


def import_db3(conn: sqlite3.Connection, xl: pd.ExcelFile) -> tuple[int, int]:
    raw = xl.parse("DB3", header=[0, 1])

    cols = []
    for top, sub in raw.columns:
        top = str(top).strip()
        sub = str(sub).strip()
        if top.startswith("Unnamed"):
            cols.append(sub)
        elif sub.startswith("Unnamed"):
            cols.append(top)
        else:
            cols.append(f"{top}_{sub}")
    raw.columns = cols
    raw = raw.dropna(subset=[raw.columns[0]])

    added = updated = 0
    cur = conn.cursor()

    for _, row in raw.iterrows():
        일자 = str(row.iloc[0]).strip().split(".")[0]
        if not 일자.isdigit():
            continue
        진료과코드 = str(row.iloc[2]).strip()
        진료과명 = str(row.iloc[3]).strip()

        vals = [to_int(v) for v in row.iloc[4:]]
        if len(vals) < 6:
            vals += [0] * (6 - len(vals))

        cur.execute("SELECT 1 FROM db3_unit WHERE 일자=? AND 진료과코드=?", (일자, 진료과코드))
        exists = cur.fetchone()

        cur.execute("""
            INSERT OR REPLACE INTO db3_unit VALUES (?,?,?,?,?,?,?,?,?)
        """, (일자, 진료과코드, 진료과명, *vals[:6]))

        if exists:
            updated += 1
        else:
            added += 1

    conn.commit()
    return added, updated


def import_db4(conn: sqlite3.Connection, xl: pd.ExcelFile) -> tuple[int, int]:
    raw = xl.parse("DB4", header=None)
    # 행0: 대분류 헤더, 행1: 소분류 헤더, 행2~: 데이터
    raw = raw.iloc[2:].reset_index(drop=True)
    raw = raw.dropna(subset=[raw.columns[0]])

    added = updated = 0
    cur = conn.cursor()

    for _, row in raw.iterrows():
        일자 = str(row.iloc[0]).strip().split(".")[0]
        if not 일자.isdigit():
            continue
        입원일수 = to_int(row.iloc[2])
        경영일수 = to_int(row.iloc[3])

        cur.execute("SELECT 1 FROM db4_calendar WHERE 일자=?", (일자,))
        exists = cur.fetchone()

        cur.execute(
            "INSERT OR REPLACE INTO db4_calendar VALUES (?,?,?)",
            (일자, 입원일수, 경영일수),
        )
        if exists:
            updated += 1
        else:
            added += 1

    conn.commit()
    return added, updated


def main() -> None:
    if len(sys.argv) < 2:
        print("사용법: python import_excel.py <엑셀파일경로>")
        sys.exit(1)

    excel_path = pathlib.Path(sys.argv[1])
    if not excel_path.exists():
        print(f"파일을 찾을 수 없습니다: {excel_path}")
        sys.exit(1)

    print(f"파일 읽는 중: {excel_path}")
    xl = pd.ExcelFile(excel_path)

    conn = sqlite3.connect(DB_PATH)
    init_db(conn)

    print("\n[DB1] 입원·수술 데이터 import...")
    a, u = import_db1(conn, xl)
    print(f"  추가 {a}건, 갱신 {u}건")

    print("[DB2] 외래 데이터 import...")
    a, u = import_db2(conn, xl)
    print(f"  추가 {a}건, 갱신 {u}건")

    print("[DB3] UNIT·CAPA 데이터 import...")
    a, u = import_db3(conn, xl)
    print(f"  추가 {a}건, 갱신 {u}건")

    print("[DB4] 입원일수·경영일수 import...")
    a, u = import_db4(conn, xl)
    print(f"  추가 {a}건, 갱신 {u}건")

    conn.close()
    print(f"\n완료: {DB_PATH}")


if __name__ == "__main__":
    main()
