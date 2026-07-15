/**
 * tests/qa.spec.ts — 진료 통계 챗봇 자동 QA
 *
 * 실행 방법:
 *   1) 백엔드 기동:  start_server.bat  (또는 uvicorn app:app --port 8000)
 *   2) 테스트 실행:  npx playwright test
 *   3) 보고서 열기:  npx playwright show-report tests/report
 *
 * playwright.config.ts 가 python -m http.server 5500 을 자동 기동하므로
 * 정적 서버는 별도로 켤 필요 없음.
 *
 * 기댓값 (app.py DOCS 기준):
 *   소화기내과 외래 합계  84  ·  순환기내과 외래 합계 60
 *   외래 총계 266  ·  최다 소화기내과 84  ·  최소 신경외과 22
 */

import { test, expect, request } from '@playwright/test';

// ── 상수 ──────────────────────────────────────────────────────────────
const BACKEND     = 'http://127.0.0.1:8000';
const ANSWER_WAIT = 30_000;   // 모델 최대 응답 대기 (30초)
const UI_SETTLE   =  5_000;   // 답변 수신 후 UI 반영 여유

// ── 사전 확인 ─────────────────────────────────────────────────────────
let ollamaOk = false;

test.beforeAll(async () => {
  const ctx = await request.newContext();
  try {
    const res  = await ctx.get(`${BACKEND}/health`, { timeout: 15_000 });
    const body = await res.json();
    ollamaOk   = body.status === 'ok';
    console.log('[사전확인] health:', JSON.stringify(body));
    if (!ollamaOk) console.warn('[사전확인] 모델 불통 — 챗봇 테스트(T3~T7) 스킵됩니다.');
    if (!res.ok()) throw new Error(`HTTP ${res.status()}`);
  } catch (e) {
    await ctx.dispose();
    throw new Error(
      `백엔드(${BACKEND})가 응답하지 않습니다.\n` +
      `start_server.bat 을 먼저 실행한 뒤 다시 테스트하세요.\n원인: ${e}`
    );
  }
  await ctx.dispose();
});

// 각 테스트: 정적 서버에서 index.html 열고, 상태 표시등 확정 대기
test.beforeEach(async ({ page }) => {
  await page.goto('/');
  await page.waitForSelector('#status-pill.ok, #status-pill.error', { timeout: 20_000 });
});

// ─────────────────────────────────────────────────────────────────────
// T1. 백엔드 /health 연결 확인
// ─────────────────────────────────────────────────────────────────────
test('T1. 백엔드 /health → ok, 상태 표시등 초록', async ({ page }) => {
  const pill = page.locator('#status-pill');
  await expect(pill).toHaveClass(/ok/, { timeout: 20_000 });

  const text = await page.locator('#status-text').textContent();
  console.log('[T1] 상태 텍스트:', text);
  expect(text).toContain('연결됨');
});

// ─────────────────────────────────────────────────────────────────────
// T2. index.html 을 http://127.0.0.1:5500 으로 열어 UI 확인
// ─────────────────────────────────────────────────────────────────────
test('T2. index.html 정상 로드 — 입력창·버튼·하네스 기본값', async ({ page }) => {
  // 현재 URL 이 file:// 가 아닌 http:// 임을 확인
  expect(page.url()).toMatch(/^http:\/\/127\.0\.0\.1:5500/);

  await expect(page.locator('#q-input')).toBeVisible();
  await expect(page.locator('#ask-btn')).toBeVisible();
  await expect(page.locator('#cmp-btn')).toBeVisible();

  // 기본 모드: 하네스
  await expect(page.locator('#mode-bar')).toHaveClass(/harness/);
  await expect(page.locator('#mode-badge')).toHaveText('하네스');

  // 예시 질문 버튼 5개 이상
  const quickBtns = page.locator('.quick-btn');
  expect(await quickBtns.count()).toBeGreaterThanOrEqual(5);
});

// ─────────────────────────────────────────────────────────────────────
// T3. [하네스] 질문 전송 → 답변(84) + 출처 박스 표시 (최대 30초)
// ─────────────────────────────────────────────────────────────────────
test('T3. [하네스] "소화기내과 외래 건수는?" → 84 포함, 출처·점수 표시', async ({ page }) => {
  test.skip(!ollamaOk, 'Ollama 불통 — 모델 응답 불가');

  // 하네스 모드 확인
  await expect(page.locator('#mode-bar')).toHaveClass(/harness/);

  // 질문 입력 후 전송
  await page.fill('#q-input', '소화기내과 외래 건수는?');
  await page.click('#ask-btn');

  // 답변 박스 활성화 대기 (최대 30초)
  await expect(page.locator('#answer-box')).toHaveClass(/on/, { timeout: ANSWER_WAIT });

  // 답변 텍스트 검증
  const answer = await page.locator('#answer-box').textContent({ timeout: UI_SETTLE });
  console.log('[T3] 답변:', answer?.slice(0, 150));
  expect(answer).toContain('84');

  // 출처 박스 표시 확인 (sources SSE 이벤트 수신 결과)
  await expect(page.locator('#sources-box')).toHaveClass(/on/, { timeout: UI_SETTLE });
  const src = await page.locator('#sources-box').textContent({ timeout: UI_SETTLE });
  console.log('[T3] 출처:', src?.slice(0, 200));
  expect(src).toContain('출처');           // "출처" 레이블
  expect(src).toMatch(/0\.\d{2}/);        // 유사도 점수 (예: 0.70)
});

// ─────────────────────────────────────────────────────────────────────
// T4. [하네스] "어느 과가 제일 많아?" → 소화기내과·84 + 출처
// ─────────────────────────────────────────────────────────────────────
test('T4. [하네스] "어느 과가 제일 많아?" → 소화기내과·84 포함, 출처 표시', async ({ page }) => {
  test.skip(!ollamaOk, 'Ollama 불통 — 모델 응답 불가');

  await page.fill('#q-input', '어느 과가 제일 많아?');
  await page.click('#ask-btn');

  await expect(page.locator('#answer-box')).toHaveClass(/on/, { timeout: ANSWER_WAIT });

  const answer = await page.locator('#answer-box').textContent({ timeout: UI_SETTLE });
  console.log('[T4] 답변:', answer?.slice(0, 150));
  expect(answer).toContain('소화기내과');
  expect(answer).toContain('84');

  await expect(page.locator('#sources-box')).toHaveClass(/on/, { timeout: UI_SETTLE });
  const src = await page.locator('#sources-box').textContent({ timeout: UI_SETTLE });
  console.log('[T4] 출처:', src?.slice(0, 200));
  expect(src).toContain('출처');
});

// ─────────────────────────────────────────────────────────────────────
// T5. [바이브] 토글 전환 → 답변 있고 출처 박스 없음
// ─────────────────────────────────────────────────────────────────────
test('T5. [바이브] 토글 전환 → 답변 있음, 출처 박스 없음', async ({ page }) => {
  test.skip(!ollamaOk, 'Ollama 불통 — 모델 응답 불가');

  // 바이브로 전환
  await page.click('.toggle-wrap');
  await expect(page.locator('#mode-bar')).toHaveClass(/vibe/, { timeout: 3_000 });
  await expect(page.locator('#mode-badge')).toHaveText('바이브');

  await page.fill('#q-input', '소화기내과 외래 건수는?');
  await page.click('#ask-btn');

  await expect(page.locator('#answer-box')).toHaveClass(/on/, { timeout: ANSWER_WAIT });
  const answer = await page.locator('#answer-box').textContent({ timeout: UI_SETTLE });
  console.log('[T5] 바이브 답변:', answer?.slice(0, 100));
  expect(answer?.trim().length).toBeGreaterThan(0);

  // 출처 박스 미표시 (bare=true 이므로 sources 이벤트 없음)
  await expect(page.locator('#sources-box')).not.toHaveClass(/on/);
});

// ─────────────────────────────────────────────────────────────────────
// T6. 예시 질문 버튼 → 입력창 자동 채움
// ─────────────────────────────────────────────────────────────────────
test('T6. 예시 질문 버튼 클릭 → 입력창 자동 채움', async ({ page }) => {
  const btn     = page.locator('.quick-btn').first();
  const btnText = (await btn.textContent())?.trim() ?? '';
  await btn.click();

  const val = await page.locator('#q-input').inputValue();
  console.log('[T6]', btnText, '→ 입력값:', val);
  expect(val).toBeTruthy();
  expect(val.length).toBeGreaterThan(0);
});

// ─────────────────────────────────────────────────────────────────────
// T7. ⚖️ 비교 버튼 → 두 답변 나란히, 하네스 쪽만 출처
// ─────────────────────────────────────────────────────────────────────
test('T7. ⚖️ 비교 → 두 답변 모두 표시, 하네스 출처만 있음', async ({ page }) => {
  test.skip(!ollamaOk, 'Ollama 불통 — 모델 응답 불가');

  await page.fill('#q-input', '어느 과가 제일 많아?');
  await page.click('#cmp-btn');

  // 비교 카드 표시
  await expect(page.locator('#cmp-card')).toHaveClass(/on/, { timeout: 5_000 });
  const label = await page.locator('#cmp-q-label').textContent();
  expect(label).toContain('어느 과가 제일 많아?');

  // 두 모드 답변 완료 (스피너 "대기" 문구 사라질 때까지 각 30초)
  await expect(page.locator('#cmp-vibe-answer'))
    .not.toContainText('대기', { timeout: ANSWER_WAIT });
  await expect(page.locator('#cmp-harness-answer'))
    .not.toContainText('대기', { timeout: ANSWER_WAIT });

  const vibe    = await page.locator('#cmp-vibe-answer').textContent({ timeout: UI_SETTLE });
  const harness = await page.locator('#cmp-harness-answer').textContent({ timeout: UI_SETTLE });
  console.log('[T7] 바이브:', vibe?.slice(0, 80));
  console.log('[T7] 하네스:', harness?.slice(0, 80));

  expect(vibe?.trim().length).toBeGreaterThan(0);
  expect(harness?.trim().length).toBeGreaterThan(0);

  // 하네스 쪽만 출처 표시
  await expect(page.locator('#cmp-harness-sources')).toBeVisible({ timeout: UI_SETTLE });
});
