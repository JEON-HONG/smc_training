import pandas as pd
import sys, io
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8', errors='replace')

path = r'C:\Claude_workspace\기초데이터SAMPLE.xlsx'

# 진료과 코드+이름
db1 = pd.read_excel(path, sheet_name='DB1', header=None)
data = db1.iloc[2:].reset_index(drop=True)
depts = data[[2,3]].drop_duplicates().values.tolist()
print('진료과 목록:')
for d in depts:
    print(f'  코드={d[0]}  이름={d[1]}')

# DB1 진료과별 평균
print('\nDB1 진료과별 수치 평균:')
for code, name in depts:
    row = data[data[2]==code].iloc[:,4:].apply(pd.to_numeric, errors='coerce').mean()
    print(f'  {name}: {[round(v,1) for v in row.values]}')

# DB2 진료과별 평균
db2 = pd.read_excel(path, sheet_name='DB2', header=None)
d2 = db2.iloc[2:].reset_index(drop=True)
print('\nDB2 진료과별 수치 평균:')
for code, name in depts:
    row = d2[d2[2]==code].iloc[:,4:].apply(pd.to_numeric, errors='coerce').mean()
    print(f'  {name}: {[round(v,1) for v in row.values]}')

# DB3 진료과별 평균
db3 = pd.read_excel(path, sheet_name='DB3', header=None)
d3 = db3.iloc[2:].reset_index(drop=True)
print('\nDB3 진료과별 수치 평균:')
for code, name in depts:
    row = d3[d3[2]==code].iloc[:,4:].apply(pd.to_numeric, errors='coerce').mean()
    print(f'  {name}: {[round(v,1) for v in row.values]}')

# DB4 전체
db4 = pd.read_excel(path, sheet_name='DB4', header=None)
print('\nDB4 샘플 (처음 5행):')
print(db4.iloc[:7].to_string(index=False))
