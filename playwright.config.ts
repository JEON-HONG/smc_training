import { defineConfig } from '@playwright/test';

export default defineConfig({
  testDir: './tests',
  timeout:  90_000,   // 테스트 1건당 최대 90s (모델 최대 30s + 오버헤드)
  retries:  0,
  reporter: [
    ['list'],
    ['html', { open: 'never', outputFolder: 'tests/report' }],
  ],
  use: {
    headless:   true,
    channel:    'chrome',
    baseURL:    'http://127.0.0.1:5500',
    locale:     'ko-KR',
    viewport:   { width: 1280, height: 900 },
  },
  projects: [{ name: 'chrome' }],

  // index.html 을 file:// 로 열면 fetch 가 CORS 로 막힘.
  // Python 정적 서버를 테스트 전에 자동 기동, 종료 시 자동 중단.
  webServer: {
    command:             'python -m http.server 5500',
    url:                 'http://127.0.0.1:5500',
    reuseExistingServer: true,   // 이미 5500이 열려 있으면 재사용
    timeout:             10_000,
  },
});
