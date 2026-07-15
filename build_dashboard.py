import pandas as pd, json, sys
sys.stdout.reconfigure(encoding='utf-8')

df = pd.read_excel('반복엑셀샘플.xlsx', sheet_name='sample')
df = df[df['일자'] != '일자'].copy()
df = df.rename(columns={'실퇴원1': '실퇴원', '수술1': '수술'})
df['일자'] = df['일자'].astype(str)
for col in ['재원', '실입원', '실퇴원', '수술']:
    df[col] = pd.to_numeric(df[col], errors='coerce').fillna(0).astype(int)

records = df[['일자', '병동명', '진료과명', '재원', '실입원', '실퇴원', '수술']].to_dict(orient='records')
wards = sorted(set(r['병동명'] for r in records))
depts = sorted(set(r['진료과명'] for r in records))
dates = sorted(set(r['일자'] for r in records))
date_min = dates[0]
date_max = dates[-1]

def fmt_date_input(d):
    return f"{d[:4]}-{d[4:6]}-{d[6:]}"

ward_opts = '\n'.join(f'<option value="{w}">{w}</option>' for w in wards)
dept_opts = '\n'.join(f'<option value="{d}">{d}</option>' for d in depts)
data_json = json.dumps(records, ensure_ascii=False)

HTML = f"""<!DOCTYPE html>
<html lang="ko">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>병동 현황 대시보드</title>
<script src="https://cdn.jsdelivr.net/npm/chart.js@4.4.0/dist/chart.umd.min.js"></script>
<style>
* {{ box-sizing: border-box; margin: 0; padding: 0; }}
body {{ font-family: 'Segoe UI', Arial, sans-serif; background: #f0f2f5; color: #222; }}
header {{
  background: linear-gradient(135deg, #1a3a5c 0%, #2563a8 100%);
  color: white; padding: 18px 32px;
  display: flex; align-items: center; gap: 16px;
}}
header h1 {{ font-size: 1.35rem; font-weight: 700; }}
header .subtitle {{ font-size: 0.8rem; opacity: 0.75; margin-top: 3px; }}
.container {{ max-width: 1280px; margin: 0 auto; padding: 24px 20px; }}
.filter-bar {{
  background: white; border-radius: 12px;
  padding: 18px 24px; margin-bottom: 20px;
  box-shadow: 0 1px 6px rgba(0,0,0,0.07);
  display: flex; flex-wrap: wrap; gap: 16px; align-items: flex-end;
}}
.filter-group {{ display: flex; flex-direction: column; gap: 5px; }}
.filter-group label {{ font-size: 0.72rem; font-weight: 600; color: #666; text-transform: uppercase; letter-spacing: 0.5px; }}
.filter-group select, .filter-group input[type=date] {{
  border: 1.5px solid #d1d5db; border-radius: 7px;
  padding: 7px 12px; font-size: 0.88rem; color: #222;
  background: white; outline: none; min-width: 150px;
  transition: border-color 0.2s;
}}
.filter-group select:focus, .filter-group input[type=date]:focus {{ border-color: #2563a8; }}
.btn-apply {{
  background: #2563a8; color: white; border: none;
  border-radius: 7px; padding: 8px 22px; font-size: 0.88rem;
  font-weight: 600; cursor: pointer; transition: background 0.2s; margin-top: 22px;
}}
.btn-apply:hover {{ background: #1a3a5c; }}
.btn-reset {{
  background: white; color: #555; border: 1.5px solid #d1d5db;
  border-radius: 7px; padding: 8px 16px; font-size: 0.88rem;
  cursor: pointer; transition: all 0.2s; margin-top: 22px;
}}
.btn-reset:hover {{ border-color: #2563a8; color: #2563a8; }}
.kpi-row {{
  display: grid; grid-template-columns: repeat(4, 1fr); gap: 14px; margin-bottom: 20px;
}}
.kpi-card {{
  background: white; border-radius: 12px; padding: 18px 20px;
  box-shadow: 0 1px 6px rgba(0,0,0,0.07); border-top: 4px solid transparent;
}}
.kpi-card.c0 {{ border-top-color: #3b82f6; }}
.kpi-card.c1 {{ border-top-color: #10b981; }}
.kpi-card.c2 {{ border-top-color: #f59e0b; }}
.kpi-card.c3 {{ border-top-color: #ef4444; }}
.kpi-label {{ font-size: 0.78rem; color: #888; font-weight: 600; margin-bottom: 6px; }}
.kpi-val {{ font-size: 2rem; font-weight: 700; color: #1a1a2e; }}
.kpi-sub {{ font-size: 0.75rem; color: #aaa; margin-top: 4px; }}
.chart-card {{
  background: white; border-radius: 12px; padding: 24px;
  box-shadow: 0 1px 6px rgba(0,0,0,0.07); margin-bottom: 20px;
}}
.chart-card h2 {{ font-size: 0.95rem; font-weight: 700; color: #333; margin-bottom: 18px; }}
.chart-grid {{ display: grid; grid-template-columns: 1fr 1fr; gap: 20px; }}
@media (max-width: 900px) {{
  .kpi-row {{ grid-template-columns: repeat(2, 1fr); }}
  .chart-grid {{ grid-template-columns: 1fr; }}
}}
</style>
</head>
<body>
<header>
  <div>
    <h1>병동 현황 대시보드</h1>
    <div class="subtitle">재원 · 실입원 · 실퇴원 · 수술 일별 추이</div>
  </div>
</header>

<div class="container">
  <div class="filter-bar">
    <div class="filter-group">
      <label>시작일</label>
      <input type="date" id="dateFrom" value="{fmt_date_input(date_min)}">
    </div>
    <div class="filter-group">
      <label>종료일</label>
      <input type="date" id="dateTo" value="{fmt_date_input(date_max)}">
    </div>
    <div class="filter-group">
      <label>병동</label>
      <select id="selWard">
        <option value="">전체 병동</option>
        {ward_opts}
      </select>
    </div>
    <div class="filter-group">
      <label>진료과</label>
      <select id="selDept">
        <option value="">전체 진료과</option>
        {dept_opts}
      </select>
    </div>
    <button class="btn-apply" onclick="applyFilter()">적용</button>
    <button class="btn-reset" onclick="resetFilter()">초기화</button>
  </div>

  <div class="kpi-row">
    <div class="kpi-card c0">
      <div class="kpi-label">평균 재원</div>
      <div class="kpi-val" id="kpi0">-</div>
      <div class="kpi-sub">일평균 환자 수</div>
    </div>
    <div class="kpi-card c1">
      <div class="kpi-label">총 실입원</div>
      <div class="kpi-val" id="kpi1">-</div>
      <div class="kpi-sub">기간 합계</div>
    </div>
    <div class="kpi-card c2">
      <div class="kpi-label">총 실퇴원</div>
      <div class="kpi-val" id="kpi2">-</div>
      <div class="kpi-sub">기간 합계</div>
    </div>
    <div class="kpi-card c3">
      <div class="kpi-label">총 수술</div>
      <div class="kpi-val" id="kpi3">-</div>
      <div class="kpi-sub">기간 합계</div>
    </div>
  </div>

  <div class="chart-card">
    <h2>재원 환자 추이</h2>
    <canvas id="chart0" height="90"></canvas>
  </div>
  <div class="chart-grid">
    <div class="chart-card">
      <h2>실입원 추이</h2>
      <canvas id="chart1" height="130"></canvas>
    </div>
    <div class="chart-card">
      <h2>실퇴원 추이</h2>
      <canvas id="chart2" height="130"></canvas>
    </div>
  </div>
  <div class="chart-card">
    <h2>수술 추이</h2>
    <canvas id="chart3" height="90"></canvas>
  </div>
</div>

<script>
const RAW = {data_json};
const METRICS = ['재원','실입원','실퇴원','수술'];
const COLORS = [
  {{ line:'#3b82f6', fill:'rgba(59,130,246,0.08)' }},
  {{ line:'#10b981', fill:'rgba(16,185,129,0.08)' }},
  {{ line:'#f59e0b', fill:'rgba(245,158,11,0.08)' }},
  {{ line:'#ef4444', fill:'rgba(239,68,68,0.08)' }},
];
const charts = [];

function toDateStr(d) {{ return d.replace(/-/g,''); }}
function fmtDate(d) {{ return d.slice(0,4)+'-'+d.slice(4,6)+'-'+d.slice(6); }}
function fmtNum(n) {{ return Math.round(n).toLocaleString('ko-KR'); }}

function getFiltered() {{
  const from = toDateStr(document.getElementById('dateFrom').value);
  const to   = toDateStr(document.getElementById('dateTo').value);
  const ward = document.getElementById('selWard').value;
  const dept = document.getElementById('selDept').value;
  return RAW.filter(r => {{
    if (r['일자'] < from || r['일자'] > to) return false;
    if (ward && r['병동명'] !== ward) return false;
    if (dept && r['진료과명'] !== dept) return false;
    return true;
  }});
}}

function aggregate(filtered) {{
  const map = {{}};
  filtered.forEach(r => {{
    if (!map[r['일자']]) map[r['일자']] = {{재원:0,실입원:0,실퇴원:0,수술:0}};
    METRICS.forEach(m => map[r['일자']][m] += r[m]);
  }});
  const dates = Object.keys(map).sort();
  const result = {{ dates }};
  METRICS.forEach(m => result[m] = dates.map(d => map[d][m]));
  return result;
}}

function updateKPI(agg) {{
  const n = agg.dates.length || 1;
  document.getElementById('kpi0').textContent = fmtNum(agg['재원'].reduce((a,b)=>a+b,0)/n);
  document.getElementById('kpi1').textContent = fmtNum(agg['실입원'].reduce((a,b)=>a+b,0));
  document.getElementById('kpi2').textContent = fmtNum(agg['실퇴원'].reduce((a,b)=>a+b,0));
  document.getElementById('kpi3').textContent = fmtNum(agg['수술'].reduce((a,b)=>a+b,0));
}}

function makeChart(id, label, colorIdx) {{
  const ctx = document.getElementById(id).getContext('2d');
  return new Chart(ctx, {{
    type: 'line',
    data: {{
      labels: [],
      datasets: [{{
        label,
        data: [],
        borderColor: COLORS[colorIdx].line,
        backgroundColor: COLORS[colorIdx].fill,
        borderWidth: 2.5,
        pointRadius: 3,
        pointHoverRadius: 6,
        fill: true,
        tension: 0.35,
      }}]
    }},
    options: {{
      responsive: true,
      interaction: {{ mode: 'index', intersect: false }},
      plugins: {{
        legend: {{ display: false }},
        tooltip: {{
          callbacks: {{
            label: ctx => ` ${{ctx.dataset.label}}: ${{fmtNum(ctx.parsed.y)}}`
          }}
        }}
      }},
      scales: {{
        x: {{
          grid: {{ color: '#f5f5f5' }},
          ticks: {{
            maxRotation: 45,
            callback: function(val) {{
              const d = this.getLabelForValue(val);
              return d ? d.slice(5) : '';
            }},
            font: {{ size: 11 }}
          }}
        }},
        y: {{
          grid: {{ color: '#f5f5f5' }},
          ticks: {{ font: {{ size: 11 }}, callback: v => fmtNum(v) }},
          beginAtZero: true
        }}
      }}
    }}
  }});
}}

function updateCharts(agg) {{
  const labels = agg.dates.map(fmtDate);
  METRICS.forEach((m, i) => {{
    charts[i].data.labels = labels;
    charts[i].data.datasets[0].data = agg[m];
    charts[i].update();
  }});
}}

function applyFilter() {{
  const agg = aggregate(getFiltered());
  updateKPI(agg);
  updateCharts(agg);
}}

function resetFilter() {{
  const allDates = RAW.map(r => r['일자']).sort();
  document.getElementById('dateFrom').value = fmtDate(allDates[0]);
  document.getElementById('dateTo').value   = fmtDate(allDates[allDates.length-1]);
  document.getElementById('selWard').value  = '';
  document.getElementById('selDept').value  = '';
  applyFilter();
}}

METRICS.forEach((m, i) => charts.push(makeChart('chart'+i, m, i)));
applyFilter();
</script>
</body>
</html>"""

with open('hospital_dashboard.html', 'w', encoding='utf-8') as f:
    f.write(HTML)
print('완료')
