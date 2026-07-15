# 진료운영실 부서 사이트 설계 (2026-07-08)

## 배경 / 목적

진료운영실(부서장 1명 + 부서원 3명, 총 4명)만 로그인해 사용하는 부서 전용 사이트.
핵심 기능은 **업무 관리**(할일 목록 + 일정/캘린더 + 업무일지)와 **자료/문서 공유**이며,
로그인은 이를 위한 접근 제어 수단이다. 시스템 관리(계정·문서 관리)를 위한 별도 관리자 화면을 둔다.

## 아키텍처

- 기존 저장소(`C:\Claude_workspace`) 안에 새 폴더 `care_ops/`를 만들어 완전히 독립된 FastAPI 앱으로 구성한다.
- 기존 `app.py`(RAG 챗봇), `nursing_app/`(간호등급 Streamlit 앱)과는 코드·DB·프로세스를 공유하지 않는다.
- 별도 포트(예: 8100)에서 `uvicorn`으로 실행.
- 프론트엔드는 정적 HTML/JS (기존 루트 프로젝트의 `index.html` 방식과 동일한 결).
- 전용 SQLite DB: `care_ops/care_ops.db`.

```
care_ops/
  app.py            # FastAPI 앱, 라우트
  auth.py           # 로그인, 세션, 비밀번호 해시
  database.py       # SQLite 연결, 테이블 초기화
  static/
    login.html
    tasks.html
    calendar.html
    journal.html
    documents.html
    admin.html
  uploads/          # 업로드된 파일 저장 위치
  care_ops.db
```

## 데이터 모델

- **users**: `id, username, password_hash, display_name, role('admin'|'member'), created_at`
- **tasks**: `id, title, description, assignee_id, due_date, status('예정'|'진행중'|'완료'), created_by, created_at, updated_at`
- **events**: `id, title, description, event_date, created_by, created_at`
- **journals**: `id, author_id, entry_date, content, created_at, updated_at`
- **documents**: `id, original_filename, stored_filename(UUID), uploader_id, uploaded_at`
- **sessions**: `session_id, user_id, expires_at` (쿠키 기반 서버 세션)

## 계정 구조

- 총 5개 계정: 부서원 4명(부서장 포함, `role='member'`) + 시스템 관리자 1명(`role='admin'`).
- 계정은 관리자 화면(`/admin/users`)에서만 생성/삭제/비밀번호 초기화 가능. 회원가입 기능 없음.
- 시스템 관리자 계정은 업무 데이터(할일/일정/일지/문서 내용)에 접근하지 않고, 계정·문서 관리만 수행한다.

## 인증 / 세션

- 쿠키 기반 서버 세션 (JWT 미사용 — 소규모 인원에 맞는 단순한 방식).
- 비밀번호는 `passlib`(bcrypt)로 해시 저장.
- 로그인 실패 시 "아이디 또는 비밀번호가 올바르지 않습니다" 등 일반적 메시지만 표시(계정 존재 여부 미노출).
- 세션 쿠키는 `httponly`, `samesite=lax`. `secure` 플래그는 배포 환경(HTTPS 여부)에 따라 설정 가능하도록 분리(현재는 내부망이라 비활성, 추후 외부 노출 시 활성화).
- 단일 로그인 화면(`/login`) → 로그인 성공 시 `role`에 따라 `/tasks`(일반 사용자) 또는 `/admin`(관리자)로 자동 리다이렉트.

## 페이지 / 라우트

**일반 사용자 화면** (로그인 필요, 4명 전체공개 — 서로의 데이터를 모두 열람 가능)

| 라우트 | 설명 | 권한 |
|---|---|---|
| `/login` | 로그인 | 비로그인 |
| `/tasks` | 할일 목록(리스트/칸반), 생성·수정·담당자 변경·상태 변경 | 4명 누구나 모든 항목 수정 가능 |
| `/calendar` | 부서 일정 캘린더, 일정 생성·수정 | 4명 누구나 |
| `/journal` | 업무일지 목록(날짜별) | 조회는 전체공개, 작성·수정은 본인 항목만 |
| `/documents` | 자료 업로드/다운로드 목록 | 업로드는 4명 누구나, 삭제는 업로더 본인 또는 관리자 |

**관리자 화면** (`/admin`, `role='admin'` 전용, 일반 사용자 접근 시 403)

| 라우트 | 설명 |
|---|---|
| `/admin` | 관리자 홈 |
| `/admin/users` | 계정 생성/삭제, 비밀번호 초기화 |
| `/admin/documents` | 공유 문서 삭제/정리 |

## 파일 저장

- 업로드 파일은 `care_ops/uploads/`에 저장.
- 저장 파일명은 UUID로 변경(충돌 방지), 원본 파일명은 `documents` 테이블에 보관.
- 확장자 제한 없음(내부 업무용). 업로드 용량 제한: 1건당 20MB.

## 에러 처리 / 접근 제어

- 비로그인 상태로 `/tasks`, `/calendar`, `/journal`, `/documents`, `/admin/*` 접근 시 `/login`으로 리다이렉트.
- `role='member'` 계정이 `/admin/*` 접근 시 403 반환.
- `role='admin'` 계정이 `/tasks` 등 업무 데이터 라우트 접근 시 — 별도 제한 없이 열람만 허용할지, 아예 차단할지는 구현 시 단순화를 위해 **차단(403)** 으로 한다(관리자는 업무 데이터를 다루지 않는다는 원칙과 일치).

## 테스트 / 검증 방법

- 4개 회원 계정 + 1개 관리자 계정으로 각각 로그인해 역할별 리다이렉트가 올바른지 확인.
- 회원 계정으로 `/admin` 접근 시 403 확인.
- 관리자 계정으로 `/tasks` 접근 시 403 확인.
- 할일/일정/일지/문서 CRUD가 각 권한 규칙대로 동작하는지 수동 확인(비로그인 리다이렉트 포함).
- 파일 업로드 후 다운로드 시 원본 파일명으로 저장되는지 확인.

## 범위 밖 (이번 설계에 포함하지 않음)

- 외부(인터넷) 노출을 위한 HTTPS/도메인/방화벽 설정 — 추후 별도 작업.
- 알림(이메일/메신저 연동), 파일 미리보기, 버전 관리, 카테고리/폴더 분류.
- 회원 자가입 가입, 비밀번호 찾기(이메일 발송) 기능 — 관리자가 초기화하는 방식으로 대체.
