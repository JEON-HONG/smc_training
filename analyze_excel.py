import pandas as pd
import sys, io
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8', errors='replace')

path = r'C:\Claude_workspace\기초데이터SAMPLE.xlsx'

for sh in ['DB1','DB2','DB3','DB4']:
    df = pd.read_excel(path, sheet_name=sh, header=None)
    print(f'\n=== {sh} raw 헤더 ===')
    print('row0:', list(df.iloc[0]))
    print('row1:', list(df.iloc[1]))
    data = df.iloc[2:].copy()
    data.columns = range(len(data.columns))
    print(f'행수: {len(data)}')
    if sh != 'DB4':
        depts = data[3].dropna().unique()
        print(f'진료과명: {sorted(depts)}')
    for col in data.columns[4:]:
        vals = pd.to_numeric(data[col], errors='coerce').dropna()
        if len(vals) > 0:
            print(f'  col{col}: min={int(vals.min())} max={int(vals.max())} mean={vals.mean():.1f}')
