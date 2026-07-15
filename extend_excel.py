"""
extend_excel.py
기초데이터SAMPLE.xlsx 에 2026-01-01~03-31, 2026-05-01~06-30 무작위 데이터를 추가하여
2026-01-01~06-30 (181일) 전체 데이터로 확장한다.
"""
import shutil
import numpy as np
import pandas as pd
from datetime import date, timedelta
from openpyxl import load_workbook

np.random.seed(2026)

PATH   = r'C:\Claude_workspace\기초데이터SAMPLE.xlsx'
BACKUP = r'C:\Claude_workspace\기초데이터SAMPLE_backup_orig.xlsx'
OUT    = r'C:\Claude_workspace\기초데이터SAMPLE_확장.xlsx'

shutil.copy(PATH, BACKUP)
print(f'원본 백업: {BACKUP}')

# ── 기준 상수 ───────────────────────────────────────────────
WEEKDAY_KO = ['월','화','수','목','금','토','일']
def wday(d): return WEEKDAY_KO[d.weekday()]
def is_we(d): return d.weekday() >= 5

def date_range(start, end):
    out, d = [], start
    while d <= end:
        out.append(d); d += timedelta(1)
    return out

# 새로 생성할 날짜 (Jan-Mar + May-Jun)
NEW_DATES = (
    date_range(date(2026,1,1), date(2026,3,31)) +
    date_range(date(2026,5,1), date(2026,6,30))
)
print(f'생성 대상: {len(NEW_DATES)}일')

DEPTS = [
    ('IG','소화기내과'),('IC','순환기내과'),('IP','호흡기내과'),
    ('IE','내분비내과'),('IN','신장내과'),('IR','류마티스내과'),
    ('ID','감염내과'),('GS','외과'),('TS','심장혈관흉부외과'),
    ('NS','신경외과'),('OS','정형외과'),
]
DEPT_ORDER = {c:i for i,(c,_) in enumerate(DEPTS)}

# ── DB1 기준값 (4월 평균: 재원외래, 재원응급, 실입원외래, 실입원응급,
#                          실퇴원외래, 실퇴원응급, 수술일반, 수술DSC, 수술로봇) ──
DB1_BASE = {
    'IG':[24.5,39.0,34.0,63.0,19.5,34.0,68.0,22.5,32.0],
    'IC':[25.5,40.0,35.0,64.0,20.5,35.0,69.0,23.5,33.0],
    'IP':[26.5,41.0,36.0,65.0,21.5,36.0,70.0,24.5,34.0],
    'IE':[27.5,42.0,37.0,66.0,22.5,37.0,71.0,25.5,35.0],
    'IN':[28.5,43.0,38.0,67.0,23.5,38.0,72.0,26.5,36.0],
    'IR':[29.5,44.0,39.0,68.0,24.5,39.0,73.0,27.5,37.0],
    'ID':[30.5,45.0,40.0,69.0,25.5,40.0,74.0,28.5,38.0],
    'GS':[31.5,46.0,41.0,70.0,26.5,41.0,75.0,29.5,39.0],
    'TS':[32.5,47.0,42.0,71.0,27.5,42.0,76.0,30.5,40.0],
    'NS':[33.5,48.0,43.0,72.0,28.5,43.0,77.0,31.5,41.0],
    'OS':[34.5,49.0,44.0,73.0,29.5,44.0,78.0,32.5,42.0],
}

# ── DB2 기준값 (신환, 과초진, 재초진, 재진, 예약, 당접) ──
DB2_BASE = {
    'IG':[19.5,24.5,24.5,34.5,49.5,24.5],
    'IC':[17.5,22.5,22.5,32.5,47.5,22.5],
    'IP':[15.5,20.5,20.5,30.5,45.5,20.5],
    'IE':[13.5,18.5,18.5,28.5,43.5,18.5],
    'IN':[11.5,16.5,16.5,26.5,41.5,16.5],
    'IR':[ 9.5,14.5,14.5,24.5,39.5,14.5],
    'ID':[ 7.5,12.5,12.5,22.5,37.5,12.5],
    'GS':[ 5.5,10.5,10.5,20.5,35.5,10.5],
    'TS':[ 3.5, 8.5, 8.5,18.5,33.5, 8.5],
    'NS':[ 2.0, 6.5, 6.5,16.5,31.5, 6.5],
    'OS':[ 2.0, 4.5, 4.5,14.5,29.5, 4.5],
}

# ── 난수 헬퍼 ───────────────────────────────────────────────
def rnd(mean, factor=1.0, lo=0):
    """mean × factor × U[0.7,1.3] → 정수, 최솟값 lo 보장"""
    v = mean * factor * np.random.uniform(0.7, 1.3)
    return max(lo, int(round(v)))

# ── DB1 생성 ────────────────────────────────────────────────
def gen_db1():
    rows = []
    for d in NEW_DATES:
        we = is_we(d)
        for code, name in DEPTS:
            m = DB1_BASE[code]
            wf_r  = 0.85 if we else 1.0   # 재원: 주말에도 대부분 유지
            wf_io = 0.30 if we else 1.0   # 입퇴원: 주말 30%
            wf_s  = 0.10 if we else 1.0   # 수술: 주말 10%

            r_wl = rnd(m[0], wf_r, 1); r_em = rnd(m[1], wf_r, 1)
            i_wl = rnd(m[2], wf_io, 0); i_em = rnd(m[3], wf_io, 0)
            e_wl = rnd(m[4], wf_io, 0); e_em = rnd(m[5], wf_io, 0)
            s_gen= rnd(m[6], wf_s, 0); s_dsc= rnd(m[7], wf_s, 0)
            s_rob= rnd(m[8], wf_s, 0)

            rows.append([
                int(d.strftime('%Y%m%d')), wday(d), code, name,
                r_wl+r_em, r_wl, r_em,
                i_wl+i_em, i_wl, i_em,
                e_wl+e_em, e_wl, e_em,
                s_gen+s_dsc+s_rob, s_gen, s_dsc, s_rob,
            ])
    return rows

# ── DB2 생성 ────────────────────────────────────────────────
def gen_db2():
    rows = []
    for d in NEW_DATES:
        we = is_we(d)
        wf = 0.12 if we else 1.0   # 주말 외래 12%
        for code, name in DEPTS:
            m = DB2_BASE[code]
            신환  = rnd(m[0], wf, 0); 과초진= rnd(m[1], wf, 0)
            재초진= rnd(m[2], wf, 0); 재진  = rnd(m[3], wf, 0)
            외래전체 = 신환+과초진+재초진+재진
            예약  = rnd(m[4], wf, 0); 당접  = rnd(m[5], wf, 0)
            예약전체 = 예약+당접
            rows.append([
                int(d.strftime('%Y%m%d')), wday(d), code, name,
                외래전체, 신환, 과초진, 재초진, 재진, 예약전체, 예약, 당접,
            ])
    return rows

# ── DB3 생성 ────────────────────────────────────────────────
def gen_db3():
    rows = []
    for d in NEW_DATES:
        we = is_we(d)
        for code, name in DEPTS:
            if we:
                unit_am, unit_pm, capa_am, capa_pm = 0, 0, 0, 30
            elif code == 'IG':
                # 소화기내과: 27% 확률로 오전 세션 운영
                has_am = np.random.random() < 0.27
                unit_am = 1 if has_am else 0
                unit_pm = 1
                capa_am = 30 if has_am else 0
                capa_pm = 30 - capa_am
            else:
                unit_am, unit_pm = 0, 2
                capa_am, capa_pm = 0, 30

            rows.append([
                int(d.strftime('%Y%m%d')), wday(d), code, name,
                unit_am+unit_pm, unit_am, unit_pm,
                30, capa_am, capa_pm,
            ])
    return rows

# ── DB4 생성 ────────────────────────────────────────────────
def gen_db4():
    rows = []
    for d in NEW_DATES:
        rows.append([int(d.strftime('%Y%m%d')), wday(d), 1, 0 if is_we(d) else 1])
    return rows

# ── 원본 데이터 읽기 ─────────────────────────────────────────
def read_data(sheet):
    df = pd.read_excel(PATH, sheet_name=sheet, header=None)
    return df.iloc[2:].values.tolist()

orig1 = read_data('DB1'); orig2 = read_data('DB2')
orig3 = read_data('DB3'); orig4 = read_data('DB4')

# ── 신규 데이터 생성 ─────────────────────────────────────────
new1 = gen_db1(); new2 = gen_db2()
new3 = gen_db3(); new4 = gen_db4()

# ── 합치고 정렬 ──────────────────────────────────────────────
def sort_key_dept(row):
    date_str = str(row[0]) if row[0] is not None else ''
    code = str(row[2]) if len(row) > 2 else ''
    return (date_str, DEPT_ORDER.get(code, 99))

def sort_key_date(row):
    return str(row[0]) if row[0] is not None else ''

merged1 = sorted(orig1 + new1, key=sort_key_dept)
merged2 = sorted(orig2 + new2, key=sort_key_dept)
merged3 = sorted(orig3 + new3, key=sort_key_dept)
merged4 = sorted(orig4 + new4, key=sort_key_date)

print(f'\n최종 행수:')
print(f'  DB1: {len(merged1):,} (181일×11과={181*11})')
print(f'  DB2: {len(merged2):,}')
print(f'  DB3: {len(merged3):,}')
print(f'  DB4: {len(merged4):,} (181일)')

# ── openpyxl로 쓰기 (헤더 보존) ─────────────────────────────
wb = load_workbook(PATH)

def write_sheet(ws, data):
    # 기존 데이터 행 삭제 (3행부터)
    max_row = ws.max_row
    for r in range(3, max_row + 1):
        for c in range(1, ws.max_column + 1):
            ws.cell(row=r, column=c).value = None
    # 새 데이터 기록
    for r_idx, row in enumerate(data, start=3):
        for c_idx, val in enumerate(row, start=1):
            ws.cell(row=r_idx, column=c_idx).value = val

write_sheet(wb['DB1'], merged1)
write_sheet(wb['DB2'], merged2)
write_sheet(wb['DB3'], merged3)
write_sheet(wb['DB4'], merged4)

wb.save(OUT)
print(f'\n저장 완료: {OUT}')

# ── 검증 ─────────────────────────────────────────────────────
print('\n[검증]')
wb2 = load_workbook(OUT, read_only=True)
for sh in ['DB1','DB2','DB3','DB4']:
    ws = wb2[sh]
    rows = [r for r in ws.iter_rows(values_only=True)
            if any(c is not None for c in r)]
    print(f'  {sh}: {len(rows)-2}개 데이터행 (헤더 2행 제외)')
wb2.close()

# 날짜 범위 확인
df_chk = pd.read_excel(OUT, sheet_name='DB1', header=None)
dates = pd.to_numeric(df_chk.iloc[2:, 0], errors='coerce').dropna().astype(int)
print(f'  날짜 범위: {dates.min()} ~ {dates.max()}')
print(f'  고유 일자: {dates.nunique()}일')
print('완료.')
