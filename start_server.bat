@echo off
chcp 65001 > nul
echo [삼성창원병원 AI 챗봇 백엔드 시작]
echo.

:: 포트 8000 점유 프로세스 종료
for /f "tokens=5" %%a in ('netstat -ano ^| findstr ":8000 " ^| findstr "LISTENING"') do (
    echo 기존 프로세스(PID=%%a) 종료 중...
    taskkill /PID %%a /F > nul 2>&1
)

:: 잠시 대기 후 서버 시작
timeout /t 1 /nobreak > nul
echo uvicorn 시작 (포트 8000)...
python -m uvicorn app:app --host 0.0.0.0 --port 8000 --reload
