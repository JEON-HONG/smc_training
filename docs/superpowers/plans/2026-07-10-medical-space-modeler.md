# 진료공간 디지털 트윈 — 공간 모델러 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** `Medical_space_sim/`에 독립 FastAPI 앱을 만들어, 공간(Space)을 등록하고 2D 편집기로 구역·기능 포인트를 그리고, 레이아웃을 버전 관리(리모델링)하며, Three.js 3D 뷰어로 조회할 수 있게 한다.

**Architecture:** Python `sqlite3`(ORM 없음) + FastAPI 백엔드 API, 빌드 스텝 없는 정적 HTML/CSS/JS 프론트엔드(Canvas 2D 편집기 + Three.js 3D 뷰어). 인증 없음(내부망 전용). 스펙: [`docs/superpowers/specs/2026-07-10-medical-space-modeler-design.md`](../specs/2026-07-10-medical-space-modeler-design.md)

**Tech Stack:** FastAPI, uvicorn, Pydantic, sqlite3(표준 라이브러리), pytest + httpx(TestClient), Three.js(CDN, OrbitControls 포함), 순수 Canvas 2D API(별도 라이브러리 없이 구현).

---

## 데이터 모델 확정 (스펙 보완)

스펙의 `is_current`만으로는 "편집 중인 draft"와 "과거 확정본"을 구분할 수 없어 아래처럼 `status` 필드를 추가해 명확히 한다:

- `layouts.status`: `'draft'` | `'confirmed'`
- `layouts.is_current`: `confirmed` 레이아웃 중 정확히 하나만 `1` (draft는 항상 `0`)
- 새 Space 생성 시 `version_label='v1'`, `status='draft'`, `is_current=0`인 첫 레이아웃을 자동 생성한다. 사용자는 이 draft에서 자유롭게 편집한 뒤 "저장 및 확정"을 눌러야 `confirmed`+`is_current=1`이 된다.
- Zones/FunctionalPoints의 생성·수정·삭제는 대상 레이아웃이 `status='draft'`일 때만 허용한다(그 외 400 에러).
- "새 버전 만들기"는 현재 `is_current=1`인 레이아웃이 있고, 아직 진행 중인 draft가 없을 때만 허용한다(그 외 400 에러).

---

## Task 1: 프로젝트 스캐폴딩 + DB 스키마

**Files:**
- Create: `Medical_space_sim/requirements.txt`
- Create: `Medical_space_sim/database.py`
- Create: `Medical_space_sim/tests/test_database.py`
- Create: `Medical_space_sim/tests/__init__.py` (빈 파일)

- [ ] **Step 1: 폴더 및 requirements.txt 생성**

```
fastapi
uvicorn
pydantic
pytest
httpx
```

- [ ] **Step 2: 실패하는 테스트 작성 — `Medical_space_sim/tests/test_database.py`**

```python
import sqlite3
import pytest
import database


@pytest.fixture
def db_path(tmp_path):
    path = str(tmp_path / "test.db")
    database.init_db(path)
    return path


def test_init_db_creates_all_tables(db_path):
    conn = database.get_connection(db_path)
    tables = {
        row["name"]
        for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table'"
        ).fetchall()
    }
    conn.close()
    assert {"spaces", "layouts", "zones", "functional_points"} <= tables


def test_get_connection_row_factory_is_dict_like(db_path):
    conn = database.get_connection(db_path)
    conn.execute(
        "INSERT INTO spaces (name, created_at) VALUES ('테스트 공간', '2026-07-10T00:00:00')"
    )
    conn.commit()
    row = conn.execute("SELECT * FROM spaces").fetchone()
    conn.close()
    assert row["name"] == "테스트 공간"


def test_layouts_status_check_constraint_rejects_invalid_value(db_path):
    conn = database.get_connection(db_path)
    conn.execute(
        "INSERT INTO spaces (name, created_at) VALUES ('테스트 공간', '2026-07-10T00:00:00')"
    )
    space_id = conn.execute("SELECT last_insert_rowid() AS id").fetchone()["id"]
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            "INSERT INTO layouts (space_id, version_label, status, is_current, created_at) "
            "VALUES (?, 'v1', 'invalid', 0, '2026-07-10T00:00:00')",
            (space_id,),
        )
    conn.close()
```

- [ ] **Step 3: 테스트 실행해 실패 확인**

Run (Medical_space_sim 디렉터리에서): `python -m pytest tests/test_database.py -v`
Expected: FAIL — `ModuleNotFoundError: No module named 'database'`

- [ ] **Step 4: `Medical_space_sim/database.py` 구현**

```python
import sqlite3


SCHEMA = """
CREATE TABLE IF NOT EXISTS spaces (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS layouts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    space_id INTEGER NOT NULL REFERENCES spaces(id),
    version_label TEXT NOT NULL,
    note TEXT,
    status TEXT NOT NULL CHECK(status IN ('draft', 'confirmed')),
    is_current INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS zones (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    layout_id INTEGER NOT NULL REFERENCES layouts(id),
    name TEXT NOT NULL,
    type TEXT NOT NULL CHECK(type IN (
        '진료실', '대기공간', '접수원무', '검사실', '처치실', '복도', '기타'
    )),
    polygon TEXT NOT NULL,
    height REAL NOT NULL DEFAULT 2.4
);

CREATE TABLE IF NOT EXISTS functional_points (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    zone_id INTEGER NOT NULL REFERENCES zones(id),
    type TEXT NOT NULL CHECK(type IN (
        '접수데스크', '대기좌석', '진료테이블', '침상', '수납창구', '출입구', '기타'
    )),
    x REAL NOT NULL,
    y REAL NOT NULL,
    label TEXT,
    connects_to_zone_id INTEGER REFERENCES zones(id)
);
"""


def get_connection(db_path: str) -> sqlite3.Connection:
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def init_db(db_path: str) -> None:
    conn = get_connection(db_path)
    conn.executescript(SCHEMA)
    conn.commit()
    conn.close()
```

- [ ] **Step 5: 테스트 실행해 통과 확인**

Run: `python -m pytest tests/test_database.py -v`
Expected: PASS (3 passed)

- [ ] **Step 6: 커밋**

```bash
git add Medical_space_sim/requirements.txt Medical_space_sim/database.py Medical_space_sim/tests/
git commit -m "feat: 공간 모델러 DB 스키마 및 requirements 추가"
```

---

## Task 2: Spaces API (생성/목록)

**Files:**
- Create: `Medical_space_sim/app.py`
- Create: `Medical_space_sim/tests/test_api_spaces.py`

- [ ] **Step 1: 실패하는 테스트 작성 — `Medical_space_sim/tests/test_api_spaces.py`**

```python
from fastapi.testclient import TestClient

import app as app_module
import database


def make_client(tmp_path):
    db_path = str(tmp_path / "test.db")
    database.init_db(db_path)
    app_module.DB_PATH = db_path
    return TestClient(app_module.app)


def test_create_space_returns_201_with_draft_layout(tmp_path):
    client = make_client(tmp_path)
    res = client.post("/api/spaces", json={"name": "내과 외래"})
    assert res.status_code == 201
    body = res.json()
    assert body["name"] == "내과 외래"
    assert "id" in body
    assert "current_draft_layout_id" in body


def test_create_space_rejects_empty_name(tmp_path):
    client = make_client(tmp_path)
    res = client.post("/api/spaces", json={"name": ""})
    assert res.status_code == 422


def test_list_spaces_returns_created_spaces(tmp_path):
    client = make_client(tmp_path)
    client.post("/api/spaces", json={"name": "내과 외래"})
    client.post("/api/spaces", json={"name": "정형외과 외래"})
    res = client.get("/api/spaces")
    assert res.status_code == 200
    names = [s["name"] for s in res.json()]
    assert names == ["내과 외래", "정형외과 외래"]
```

- [ ] **Step 2: 테스트 실행해 실패 확인**

Run: `python -m pytest tests/test_api_spaces.py -v`
Expected: FAIL — `ModuleNotFoundError: No module named 'app'`

- [ ] **Step 3: `Medical_space_sim/app.py` 최초 구현 (Spaces API까지)**

```python
import os
from contextlib import contextmanager
from datetime import datetime, timezone

from fastapi import FastAPI, HTTPException
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

import database

DB_PATH = os.environ.get("MEDICAL_SPACE_SIM_DB_PATH", "medical_space_sim.db")

app = FastAPI(title="진료공간 디지털 트윈 - 공간 모델러")


@contextmanager
def db_conn():
    conn = database.get_connection(DB_PATH)
    try:
        yield conn
    finally:
        conn.close()


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class SpaceCreate(BaseModel):
    name: str = Field(min_length=1)


class SpaceOut(BaseModel):
    id: int
    name: str
    created_at: str


class SpaceCreateOut(SpaceOut):
    current_draft_layout_id: int


@app.post("/api/spaces", response_model=SpaceCreateOut, status_code=201)
def create_space(body: SpaceCreate):
    created_at = now_iso()
    with db_conn() as conn:
        cur = conn.execute(
            "INSERT INTO spaces (name, created_at) VALUES (?, ?)",
            (body.name, created_at),
        )
        space_id = cur.lastrowid
        cur = conn.execute(
            "INSERT INTO layouts (space_id, version_label, status, is_current, created_at) "
            "VALUES (?, 'v1', 'draft', 0, ?)",
            (space_id, created_at),
        )
        layout_id = cur.lastrowid
        conn.commit()
    return SpaceCreateOut(
        id=space_id, name=body.name, created_at=created_at,
        current_draft_layout_id=layout_id,
    )


@app.get("/api/spaces", response_model=list[SpaceOut])
def list_spaces():
    with db_conn() as conn:
        rows = conn.execute(
            "SELECT id, name, created_at FROM spaces ORDER BY id"
        ).fetchall()
    return [SpaceOut(**dict(row)) for row in rows]


# static/ 폴더는 Task 6에서 내용이 채워지지만, StaticFiles는 마운트 시점에
# 디렉터리 존재를 검사하므로 그 전까지도 import가 깨지지 않도록 미리 만들어 둔다.
os.makedirs("static", exist_ok=True)
app.mount("/", StaticFiles(directory="static", html=True), name="static")
```

- [ ] **Step 4: 테스트 실행해 통과 확인**

Run: `python -m pytest tests/test_api_spaces.py -v`
Expected: PASS (3 passed)

- [ ] **Step 5: 커밋**

```bash
git add Medical_space_sim/app.py Medical_space_sim/tests/test_api_spaces.py
git commit -m "feat: Spaces 생성/목록 API 추가"
```

---

## Task 3: Layouts API (목록 / 새 버전 만들기 / 확정)

**Files:**
- Modify: `Medical_space_sim/app.py`
- Create: `Medical_space_sim/tests/test_api_layouts.py`

- [ ] **Step 1: 실패하는 테스트 작성 — `Medical_space_sim/tests/test_api_layouts.py`**

```python
from fastapi.testclient import TestClient

import app as app_module
import database


def make_client(tmp_path):
    db_path = str(tmp_path / "test.db")
    database.init_db(db_path)
    app_module.DB_PATH = db_path
    return TestClient(app_module.app)


def test_list_layouts_includes_initial_draft(tmp_path):
    client = make_client(tmp_path)
    space = client.post("/api/spaces", json={"name": "내과 외래"}).json()
    res = client.get(f"/api/spaces/{space['id']}/layouts")
    assert res.status_code == 200
    layouts = res.json()
    assert len(layouts) == 1
    assert layouts[0]["status"] == "draft"
    assert layouts[0]["is_current"] is False


def test_confirm_draft_makes_it_current(tmp_path):
    client = make_client(tmp_path)
    space = client.post("/api/spaces", json={"name": "내과 외래"}).json()
    draft_id = space["current_draft_layout_id"]
    res = client.post(f"/api/layouts/{draft_id}/confirm")
    assert res.status_code == 200
    body = res.json()
    assert body["status"] == "confirmed"
    assert body["is_current"] is True


def test_confirm_twice_fails(tmp_path):
    client = make_client(tmp_path)
    space = client.post("/api/spaces", json={"name": "내과 외래"}).json()
    draft_id = space["current_draft_layout_id"]
    client.post(f"/api/layouts/{draft_id}/confirm")
    res = client.post(f"/api/layouts/{draft_id}/confirm")
    assert res.status_code == 400


def test_new_draft_clones_zones_from_current(tmp_path):
    client = make_client(tmp_path)
    space = client.post("/api/spaces", json={"name": "내과 외래"}).json()
    draft_id = space["current_draft_layout_id"]
    client.post(
        f"/api/layouts/{draft_id}/zones",
        json={"name": "대기실", "type": "대기공간", "polygon": [[0, 0], [4, 0], [4, 4], [0, 4]]},
    )
    client.post(f"/api/layouts/{draft_id}/confirm")

    res = client.post(f"/api/spaces/{space['id']}/layouts/new-draft")
    assert res.status_code == 201
    new_draft_id = res.json()["id"]

    detail = client.get(f"/api/layouts/{new_draft_id}").json()
    assert len(detail["zones"]) == 1
    assert detail["zones"][0]["name"] == "대기실"


def test_new_draft_fails_when_draft_already_in_progress(tmp_path):
    client = make_client(tmp_path)
    space = client.post("/api/spaces", json={"name": "내과 외래"}).json()
    draft_id = space["current_draft_layout_id"]
    client.post(f"/api/layouts/{draft_id}/confirm")

    client.post(f"/api/spaces/{space['id']}/layouts/new-draft")
    res = client.post(f"/api/spaces/{space['id']}/layouts/new-draft")
    assert res.status_code == 400
```

- [ ] **Step 2: 테스트 실행해 실패 확인**

Run: `python -m pytest tests/test_api_layouts.py -v`
Expected: FAIL — 404 (라우트 없음) 관련 assertion 실패

- [ ] **Step 3: `Medical_space_sim/app.py`에 Layouts API 추가**

`app.mount("/", StaticFiles(...))` 줄 **바로 위**에 아래 코드를 삽입한다(정적 파일 마운트는 항상 마지막에 위치해야 이후 라우트가 가려지지 않는다):

```python
import json


class LayoutOut(BaseModel):
    id: int
    space_id: int
    version_label: str
    note: str | None
    status: str
    is_current: bool
    created_at: str


def row_to_layout_out(row) -> LayoutOut:
    d = dict(row)
    d["is_current"] = bool(d["is_current"])
    return LayoutOut(**d)


@app.get("/api/spaces/{space_id}/layouts", response_model=list[LayoutOut])
def list_layouts(space_id: int):
    with db_conn() as conn:
        rows = conn.execute(
            "SELECT id, space_id, version_label, note, status, is_current, created_at "
            "FROM layouts WHERE space_id = ? ORDER BY id",
            (space_id,),
        ).fetchall()
    return [row_to_layout_out(r) for r in rows]


@app.post("/api/layouts/{layout_id}/confirm", response_model=LayoutOut)
def confirm_layout(layout_id: int):
    with db_conn() as conn:
        row = conn.execute(
            "SELECT * FROM layouts WHERE id = ?", (layout_id,)
        ).fetchone()
        if row is None:
            raise HTTPException(404, "레이아웃을 찾을 수 없습니다")
        if row["status"] != "draft":
            raise HTTPException(400, "draft 상태의 레이아웃만 확정할 수 있습니다")

        conn.execute(
            "UPDATE layouts SET is_current = 0 WHERE space_id = ? AND is_current = 1",
            (row["space_id"],),
        )
        conn.execute(
            "UPDATE layouts SET status = 'confirmed', is_current = 1 WHERE id = ?",
            (layout_id,),
        )
        conn.commit()
        updated = conn.execute(
            "SELECT id, space_id, version_label, note, status, is_current, created_at "
            "FROM layouts WHERE id = ?",
            (layout_id,),
        ).fetchone()
    return row_to_layout_out(updated)


@app.post("/api/spaces/{space_id}/layouts/new-draft", response_model=LayoutOut, status_code=201)
def new_draft_layout(space_id: int):
    with db_conn() as conn:
        existing_draft = conn.execute(
            "SELECT id FROM layouts WHERE space_id = ? AND status = 'draft'",
            (space_id,),
        ).fetchone()
        if existing_draft is not None:
            raise HTTPException(400, "이미 진행 중인 draft가 있습니다")

        current = conn.execute(
            "SELECT id FROM layouts WHERE space_id = ? AND is_current = 1",
            (space_id,),
        ).fetchone()
        if current is None:
            raise HTTPException(400, "확정된 현재 레이아웃이 없어 새 버전을 만들 수 없습니다")

        version_count = conn.execute(
            "SELECT COUNT(*) AS c FROM layouts WHERE space_id = ?", (space_id,)
        ).fetchone()["c"]
        created_at = now_iso()
        cur = conn.execute(
            "INSERT INTO layouts (space_id, version_label, status, is_current, created_at) "
            "VALUES (?, ?, 'draft', 0, ?)",
            (space_id, f"v{version_count + 1}", created_at),
        )
        new_layout_id = cur.lastrowid

        zones = conn.execute(
            "SELECT * FROM zones WHERE layout_id = ?", (current["id"],)
        ).fetchall()
        zone_id_map: dict[int, int] = {}
        for z in zones:
            zc = conn.execute(
                "INSERT INTO zones (layout_id, name, type, polygon, height) "
                "VALUES (?, ?, ?, ?, ?)",
                (new_layout_id, z["name"], z["type"], z["polygon"], z["height"]),
            )
            zone_id_map[z["id"]] = zc.lastrowid

        for old_zone_id, new_zone_id in zone_id_map.items():
            points = conn.execute(
                "SELECT * FROM functional_points WHERE zone_id = ?", (old_zone_id,)
            ).fetchall()
            for p in points:
                connects_to = zone_id_map.get(p["connects_to_zone_id"]) if p["connects_to_zone_id"] else None
                conn.execute(
                    "INSERT INTO functional_points "
                    "(zone_id, type, x, y, label, connects_to_zone_id) "
                    "VALUES (?, ?, ?, ?, ?, ?)",
                    (new_zone_id, p["type"], p["x"], p["y"], p["label"], connects_to),
                )
        conn.commit()
        created = conn.execute(
            "SELECT id, space_id, version_label, note, status, is_current, created_at "
            "FROM layouts WHERE id = ?",
            (new_layout_id,),
        ).fetchone()
    return row_to_layout_out(created)
```

이 시점에는 `/api/layouts/{layout_id}/zones` POST와 `/api/layouts/{layout_id}` GET이 아직 없으므로, 이 파일만으로는 `test_new_draft_clones_zones_from_current`가 통과하지 않는다. Task 4에서 이어서 구현한다 — 이 Task는 여기까지 커밋하고 넘어간다.

- [ ] **Step 4: 커밋 (아직 실패하는 테스트 포함, 다음 Task에서 마저 구현)**

```bash
git add Medical_space_sim/app.py Medical_space_sim/tests/test_api_layouts.py
git commit -m "wip: Layouts 목록/확정/새버전 API 추가 (zones API는 다음 커밋)"
```

---

## Task 4: Zones API (생성 / 목록 포함 레이아웃 상세 / 수정 / 삭제)

**Files:**
- Modify: `Medical_space_sim/app.py`
- Create: `Medical_space_sim/tests/test_api_zones.py`

- [ ] **Step 1: 실패하는 테스트 작성 — `Medical_space_sim/tests/test_api_zones.py`**

```python
from fastapi.testclient import TestClient

import app as app_module
import database


def make_client(tmp_path):
    db_path = str(tmp_path / "test.db")
    database.init_db(db_path)
    app_module.DB_PATH = db_path
    return TestClient(app_module.app)


def draft_layout_id(client):
    space = client.post("/api/spaces", json={"name": "내과 외래"}).json()
    return space["current_draft_layout_id"]


def test_create_zone_on_draft_layout(tmp_path):
    client = make_client(tmp_path)
    layout_id = draft_layout_id(client)
    res = client.post(
        f"/api/layouts/{layout_id}/zones",
        json={"name": "진료실1", "type": "진료실", "polygon": [[0, 0], [3, 0], [3, 3], [0, 3]]},
    )
    assert res.status_code == 201
    body = res.json()
    assert body["name"] == "진료실1"
    assert body["height"] == 2.4


def test_create_zone_rejects_invalid_type(tmp_path):
    client = make_client(tmp_path)
    layout_id = draft_layout_id(client)
    res = client.post(
        f"/api/layouts/{layout_id}/zones",
        json={"name": "이상한방", "type": "없는타입", "polygon": [[0, 0], [1, 0], [1, 1]]},
    )
    assert res.status_code == 422


def test_create_zone_fails_on_confirmed_layout(tmp_path):
    client = make_client(tmp_path)
    layout_id = draft_layout_id(client)
    client.post(f"/api/layouts/{layout_id}/confirm")
    res = client.post(
        f"/api/layouts/{layout_id}/zones",
        json={"name": "진료실1", "type": "진료실", "polygon": [[0, 0], [3, 0], [3, 3], [0, 3]]},
    )
    assert res.status_code == 400


def test_get_layout_detail_includes_zones(tmp_path):
    client = make_client(tmp_path)
    layout_id = draft_layout_id(client)
    client.post(
        f"/api/layouts/{layout_id}/zones",
        json={"name": "대기실", "type": "대기공간", "polygon": [[0, 0], [4, 0], [4, 4], [0, 4]]},
    )
    res = client.get(f"/api/layouts/{layout_id}")
    assert res.status_code == 200
    body = res.json()
    assert body["id"] == layout_id
    assert len(body["zones"]) == 1
    assert body["zones"][0]["polygon"] == [[0, 0], [4, 0], [4, 4], [0, 4]]


def test_update_zone_on_draft_layout(tmp_path):
    client = make_client(tmp_path)
    layout_id = draft_layout_id(client)
    zone = client.post(
        f"/api/layouts/{layout_id}/zones",
        json={"name": "진료실1", "type": "진료실", "polygon": [[0, 0], [3, 0], [3, 3], [0, 3]]},
    ).json()
    res = client.put(f"/api/zones/{zone['id']}", json={"name": "진료실1(개명)"})
    assert res.status_code == 200
    assert res.json()["name"] == "진료실1(개명)"


def test_delete_zone_on_draft_layout(tmp_path):
    client = make_client(tmp_path)
    layout_id = draft_layout_id(client)
    zone = client.post(
        f"/api/layouts/{layout_id}/zones",
        json={"name": "진료실1", "type": "진료실", "polygon": [[0, 0], [3, 0], [3, 3], [0, 3]]},
    ).json()
    res = client.delete(f"/api/zones/{zone['id']}")
    assert res.status_code == 204
    detail = client.get(f"/api/layouts/{layout_id}").json()
    assert detail["zones"] == []
```

- [ ] **Step 2: 테스트 실행해 실패 확인**

Run: `python -m pytest tests/test_api_zones.py -v`
Expected: FAIL — 404 (라우트 없음)

- [ ] **Step 3: `Medical_space_sim/app.py`에 Zones API + 레이아웃 상세 GET 추가**

`StaticFiles` 마운트 줄 바로 위에 추가:

```python
from typing import Literal

ZONE_TYPES = Literal["진료실", "대기공간", "접수원무", "검사실", "처치실", "복도", "기타"]


class ZoneCreate(BaseModel):
    name: str = Field(min_length=1)
    type: ZONE_TYPES
    polygon: list[list[float]]
    height: float = 2.4


class ZoneUpdate(BaseModel):
    name: str | None = None
    type: ZONE_TYPES | None = None
    polygon: list[list[float]] | None = None
    height: float | None = None


class ZoneOut(BaseModel):
    id: int
    layout_id: int
    name: str
    type: str
    polygon: list[list[float]]
    height: float


def row_to_zone_out(row) -> ZoneOut:
    d = dict(row)
    d["polygon"] = json.loads(d["polygon"])
    return ZoneOut(**d)


def get_layout_or_404(conn, layout_id: int):
    layout = conn.execute("SELECT * FROM layouts WHERE id = ?", (layout_id,)).fetchone()
    if layout is None:
        raise HTTPException(404, "레이아웃을 찾을 수 없습니다")
    return layout


def require_draft_layout(conn, layout_id: int):
    layout = get_layout_or_404(conn, layout_id)
    if layout["status"] != "draft":
        raise HTTPException(400, "draft 상태의 레이아웃만 수정할 수 있습니다")
    return layout


@app.post("/api/layouts/{layout_id}/zones", response_model=ZoneOut, status_code=201)
def create_zone(layout_id: int, body: ZoneCreate):
    with db_conn() as conn:
        require_draft_layout(conn, layout_id)
        cur = conn.execute(
            "INSERT INTO zones (layout_id, name, type, polygon, height) VALUES (?, ?, ?, ?, ?)",
            (layout_id, body.name, body.type, json.dumps(body.polygon), body.height),
        )
        conn.commit()
        row = conn.execute("SELECT * FROM zones WHERE id = ?", (cur.lastrowid,)).fetchone()
    return row_to_zone_out(row)


@app.put("/api/zones/{zone_id}", response_model=ZoneOut)
def update_zone(zone_id: int, body: ZoneUpdate):
    with db_conn() as conn:
        zone = conn.execute("SELECT * FROM zones WHERE id = ?", (zone_id,)).fetchone()
        if zone is None:
            raise HTTPException(404, "구역을 찾을 수 없습니다")
        require_draft_layout(conn, zone["layout_id"])

        updates = body.model_dump(exclude_unset=True)
        if "polygon" in updates:
            updates["polygon"] = json.dumps(updates["polygon"])
        if updates:
            set_clause = ", ".join(f"{k} = ?" for k in updates)
            conn.execute(
                f"UPDATE zones SET {set_clause} WHERE id = ?",
                (*updates.values(), zone_id),
            )
            conn.commit()
        row = conn.execute("SELECT * FROM zones WHERE id = ?", (zone_id,)).fetchone()
    return row_to_zone_out(row)


@app.delete("/api/zones/{zone_id}", status_code=204)
def delete_zone(zone_id: int):
    with db_conn() as conn:
        zone = conn.execute("SELECT * FROM zones WHERE id = ?", (zone_id,)).fetchone()
        if zone is None:
            raise HTTPException(404, "구역을 찾을 수 없습니다")
        require_draft_layout(conn, zone["layout_id"])
        conn.execute("DELETE FROM functional_points WHERE zone_id = ?", (zone_id,))
        conn.execute("DELETE FROM zones WHERE id = ?", (zone_id,))
        conn.commit()
    return None


class PointOut(BaseModel):
    id: int
    zone_id: int
    type: str
    x: float
    y: float
    label: str | None
    connects_to_zone_id: int | None


class LayoutDetailOut(BaseModel):
    id: int
    space_id: int
    version_label: str
    status: str
    is_current: bool
    zones: list[ZoneOut]
    functional_points: list[PointOut]


@app.get("/api/layouts/{layout_id}", response_model=LayoutDetailOut)
def get_layout_detail(layout_id: int):
    with db_conn() as conn:
        layout = get_layout_or_404(conn, layout_id)
        zone_rows = conn.execute(
            "SELECT * FROM zones WHERE layout_id = ? ORDER BY id", (layout_id,)
        ).fetchall()
        zones = [row_to_zone_out(r) for r in zone_rows]
        point_rows = conn.execute(
            "SELECT fp.* FROM functional_points fp "
            "JOIN zones z ON fp.zone_id = z.id WHERE z.layout_id = ? ORDER BY fp.id",
            (layout_id,),
        ).fetchall()
        points = [PointOut(**dict(r)) for r in point_rows]
    d = dict(layout)
    d["is_current"] = bool(d["is_current"])
    return LayoutDetailOut(**d, zones=zones, functional_points=points)
```

- [ ] **Step 4: 테스트 실행해 통과 확인 (Task 3 테스트 포함)**

Run: `python -m pytest tests/test_api_zones.py tests/test_api_layouts.py -v`
Expected: PASS (전체)

- [ ] **Step 5: 커밋**

```bash
git add Medical_space_sim/app.py Medical_space_sim/tests/test_api_zones.py
git commit -m "feat: Zones API 및 레이아웃 상세 조회 API 추가"
```

---

## Task 5: Functional Points API

**Files:**
- Modify: `Medical_space_sim/app.py`
- Create: `Medical_space_sim/tests/test_api_points.py`

- [ ] **Step 1: 실패하는 테스트 작성 — `Medical_space_sim/tests/test_api_points.py`**

```python
from fastapi.testclient import TestClient

import app as app_module
import database


def make_client(tmp_path):
    db_path = str(tmp_path / "test.db")
    database.init_db(db_path)
    app_module.DB_PATH = db_path
    return TestClient(app_module.app)


def make_zone(client):
    space = client.post("/api/spaces", json={"name": "내과 외래"}).json()
    layout_id = space["current_draft_layout_id"]
    zone = client.post(
        f"/api/layouts/{layout_id}/zones",
        json={"name": "대기실", "type": "대기공간", "polygon": [[0, 0], [4, 0], [4, 4], [0, 4]]},
    ).json()
    return layout_id, zone


def test_create_point_on_zone(tmp_path):
    client = make_client(tmp_path)
    _, zone = make_zone(client)
    res = client.post(
        f"/api/zones/{zone['id']}/points",
        json={"type": "대기좌석", "x": 1.0, "y": 1.0},
    )
    assert res.status_code == 201
    assert res.json()["type"] == "대기좌석"


def test_create_door_point_with_connection(tmp_path):
    client = make_client(tmp_path)
    layout_id, zone_a = make_zone(client)
    zone_b = client.post(
        f"/api/layouts/{layout_id}/zones",
        json={"name": "진료실1", "type": "진료실", "polygon": [[5, 0], [8, 0], [8, 3], [5, 3]]},
    ).json()

    res = client.post(
        f"/api/zones/{zone_a['id']}/points",
        json={"type": "출입구", "x": 4.0, "y": 2.0, "connects_to_zone_id": zone_b["id"]},
    )
    assert res.status_code == 201
    assert res.json()["connects_to_zone_id"] == zone_b["id"]


def test_create_point_fails_on_confirmed_layout(tmp_path):
    client = make_client(tmp_path)
    layout_id, zone = make_zone(client)
    client.post(f"/api/layouts/{layout_id}/confirm")
    res = client.post(
        f"/api/zones/{zone['id']}/points",
        json={"type": "대기좌석", "x": 1.0, "y": 1.0},
    )
    assert res.status_code == 400


def test_update_and_delete_point(tmp_path):
    client = make_client(tmp_path)
    _, zone = make_zone(client)
    point = client.post(
        f"/api/zones/{zone['id']}/points",
        json={"type": "대기좌석", "x": 1.0, "y": 1.0},
    ).json()

    res = client.put(f"/api/points/{point['id']}", json={"label": "출입구 옆 좌석"})
    assert res.status_code == 200
    assert res.json()["label"] == "출입구 옆 좌석"

    res = client.delete(f"/api/points/{point['id']}")
    assert res.status_code == 204

    detail = client.get(f"/api/layouts/{zone['layout_id']}").json()
    assert detail["functional_points"] == []
```

- [ ] **Step 2: 테스트 실행해 실패 확인**

Run: `python -m pytest tests/test_api_points.py -v`
Expected: FAIL — 404 (라우트 없음)

- [ ] **Step 3: `Medical_space_sim/app.py`에 Functional Points API 추가**

`StaticFiles` 마운트 줄 바로 위에 추가:

```python
POINT_TYPES = Literal["접수데스크", "대기좌석", "진료테이블", "침상", "수납창구", "출입구", "기타"]


class PointCreate(BaseModel):
    type: POINT_TYPES
    x: float
    y: float
    label: str | None = None
    connects_to_zone_id: int | None = None


class PointUpdate(BaseModel):
    type: POINT_TYPES | None = None
    x: float | None = None
    y: float | None = None
    label: str | None = None
    connects_to_zone_id: int | None = None


@app.post("/api/zones/{zone_id}/points", response_model=PointOut, status_code=201)
def create_point(zone_id: int, body: PointCreate):
    with db_conn() as conn:
        zone = conn.execute("SELECT * FROM zones WHERE id = ?", (zone_id,)).fetchone()
        if zone is None:
            raise HTTPException(404, "구역을 찾을 수 없습니다")
        require_draft_layout(conn, zone["layout_id"])
        cur = conn.execute(
            "INSERT INTO functional_points (zone_id, type, x, y, label, connects_to_zone_id) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (zone_id, body.type, body.x, body.y, body.label, body.connects_to_zone_id),
        )
        conn.commit()
        row = conn.execute(
            "SELECT * FROM functional_points WHERE id = ?", (cur.lastrowid,)
        ).fetchone()
    return PointOut(**dict(row))


@app.put("/api/points/{point_id}", response_model=PointOut)
def update_point(point_id: int, body: PointUpdate):
    with db_conn() as conn:
        point = conn.execute(
            "SELECT * FROM functional_points WHERE id = ?", (point_id,)
        ).fetchone()
        if point is None:
            raise HTTPException(404, "포인트를 찾을 수 없습니다")
        zone = conn.execute("SELECT * FROM zones WHERE id = ?", (point["zone_id"],)).fetchone()
        require_draft_layout(conn, zone["layout_id"])

        updates = body.model_dump(exclude_unset=True)
        if updates:
            set_clause = ", ".join(f"{k} = ?" for k in updates)
            conn.execute(
                f"UPDATE functional_points SET {set_clause} WHERE id = ?",
                (*updates.values(), point_id),
            )
            conn.commit()
        row = conn.execute(
            "SELECT * FROM functional_points WHERE id = ?", (point_id,)
        ).fetchone()
    return PointOut(**dict(row))


@app.delete("/api/points/{point_id}", status_code=204)
def delete_point(point_id: int):
    with db_conn() as conn:
        point = conn.execute(
            "SELECT * FROM functional_points WHERE id = ?", (point_id,)
        ).fetchone()
        if point is None:
            raise HTTPException(404, "포인트를 찾을 수 없습니다")
        zone = conn.execute("SELECT * FROM zones WHERE id = ?", (point["zone_id"],)).fetchone()
        require_draft_layout(conn, zone["layout_id"])
        conn.execute("DELETE FROM functional_points WHERE id = ?", (point_id,))
        conn.commit()
    return None
```

- [ ] **Step 4: 테스트 실행해 통과 확인 (전체 백엔드 테스트)**

Run: `python -m pytest -v`
Expected: PASS (전체)

- [ ] **Step 5: 커밋**

```bash
git add Medical_space_sim/app.py Medical_space_sim/tests/test_api_points.py
git commit -m "feat: Functional Points API 추가"
```

---

## Task 6: 정적 파일 서빙 확인 + 공간 목록 페이지

**Files:**
- Create: `Medical_space_sim/static/index.html`
- Create: `Medical_space_sim/static/js/api.js`
- Create: `Medical_space_sim/static/css/style.css`

- [ ] **Step 1: 공용 fetch 헬퍼 — `Medical_space_sim/static/js/api.js`**

```javascript
const API = {
  async createSpace(name) {
    const res = await fetch("/api/spaces", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ name }),
    });
    if (!res.ok) throw new Error(await res.text());
    return res.json();
  },
  async listSpaces() {
    const res = await fetch("/api/spaces");
    if (!res.ok) throw new Error(await res.text());
    return res.json();
  },
  async listLayouts(spaceId) {
    const res = await fetch(`/api/spaces/${spaceId}/layouts`);
    if (!res.ok) throw new Error(await res.text());
    return res.json();
  },
  async getLayoutDetail(layoutId) {
    const res = await fetch(`/api/layouts/${layoutId}`);
    if (!res.ok) throw new Error(await res.text());
    return res.json();
  },
  async createZone(layoutId, zone) {
    const res = await fetch(`/api/layouts/${layoutId}/zones`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(zone),
    });
    if (!res.ok) throw new Error(await res.text());
    return res.json();
  },
  async updateZone(zoneId, patch) {
    const res = await fetch(`/api/zones/${zoneId}`, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(patch),
    });
    if (!res.ok) throw new Error(await res.text());
    return res.json();
  },
  async deleteZone(zoneId) {
    const res = await fetch(`/api/zones/${zoneId}`, { method: "DELETE" });
    if (!res.ok) throw new Error(await res.text());
  },
  async createPoint(zoneId, point) {
    const res = await fetch(`/api/zones/${zoneId}/points`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(point),
    });
    if (!res.ok) throw new Error(await res.text());
    return res.json();
  },
  async deletePoint(pointId) {
    const res = await fetch(`/api/points/${pointId}`, { method: "DELETE" });
    if (!res.ok) throw new Error(await res.text());
  },
  async newDraftLayout(spaceId) {
    const res = await fetch(`/api/spaces/${spaceId}/layouts/new-draft`, { method: "POST" });
    if (!res.ok) throw new Error(await res.text());
    return res.json();
  },
  async confirmLayout(layoutId) {
    const res = await fetch(`/api/layouts/${layoutId}/confirm`, { method: "POST" });
    if (!res.ok) throw new Error(await res.text());
    return res.json();
  },
};
```

- [ ] **Step 2: 공통 스타일 — `Medical_space_sim/static/css/style.css`**

```css
* { box-sizing: border-box; }
body { font-family: -apple-system, "Malgun Gothic", sans-serif; margin: 0; background: #f5f6f8; color: #1a1a1a; }
header { padding: 16px 24px; background: #1f2937; color: white; display: flex; justify-content: space-between; align-items: center; }
header h1 { font-size: 18px; margin: 0; }
main { padding: 24px; max-width: 960px; margin: 0 auto; }
.space-list { list-style: none; padding: 0; display: grid; gap: 12px; }
.space-card { background: white; border-radius: 8px; padding: 16px; box-shadow: 0 1px 3px rgba(0,0,0,0.1); display: flex; justify-content: space-between; align-items: center; }
.space-card a { text-decoration: none; color: #1f2937; font-weight: 600; }
.new-space-form { display: flex; gap: 8px; margin-bottom: 20px; }
.new-space-form input { flex: 1; padding: 8px 12px; border: 1px solid #ccc; border-radius: 6px; }
button { padding: 8px 16px; border: none; border-radius: 6px; background: #2563eb; color: white; cursor: pointer; }
button:hover { background: #1d4ed8; }
button.secondary { background: #6b7280; }
button.danger { background: #dc2626; }
```

- [ ] **Step 3: 공간 목록 페이지 — `Medical_space_sim/static/index.html`**

```html
<!DOCTYPE html>
<html lang="ko">
<head>
  <meta charset="UTF-8" />
  <title>진료공간 디지털 트윈 - 공간 목록</title>
  <link rel="stylesheet" href="/css/style.css" />
</head>
<body>
  <header><h1>진료공간 디지털 트윈</h1></header>
  <main>
    <form class="new-space-form" id="new-space-form">
      <input type="text" id="new-space-name" placeholder="예: 내과 외래" required />
      <button type="submit">새 공간 만들기</button>
    </form>
    <ul class="space-list" id="space-list"></ul>
  </main>
  <script src="/js/api.js"></script>
  <script>
    async function renderSpaces() {
      const spaces = await API.listSpaces();
      const list = document.getElementById("space-list");
      list.innerHTML = "";
      for (const space of spaces) {
        const li = document.createElement("li");
        li.className = "space-card";
        li.innerHTML = `
          <a href="/editor.html?space_id=${space.id}">${space.name}</a>
          <span>${space.created_at.slice(0, 10)}</span>
        `;
        list.appendChild(li);
      }
    }

    document.getElementById("new-space-form").addEventListener("submit", async (e) => {
      e.preventDefault();
      const input = document.getElementById("new-space-name");
      await API.createSpace(input.value.trim());
      input.value = "";
      await renderSpaces();
    });

    renderSpaces();
  </script>
</body>
</html>
```

- [ ] **Step 4: 서버 실행 후 수동 확인**

Run: `cd Medical_space_sim && python -m uvicorn app:app --port 8200`

브라우저에서 `http://localhost:8200/` 접속 → "내과 외래"를 입력해 새 공간 만들기 → 목록에 카드로 나타나는지 확인. `http://localhost:8200/docs`에서 Swagger UI로 API 전체가 노출되는지도 확인.

- [ ] **Step 5: 커밋**

```bash
git add Medical_space_sim/static/
git commit -m "feat: 공간 목록 페이지(index.html) 추가"
```

---

## Task 7: 2D 편집기 — 캔버스 골격 + 격자 + 구역 그리기 툴

**Files:**
- Create: `Medical_space_sim/static/editor.html`
- Create: `Medical_space_sim/static/js/editor.js`

**배경:** 좌표계는 1 캔버스 유닛 = 실제 1m로 정의한다. 격자 한 칸은 1m, `PIXELS_PER_METER = 40`으로 화면에 그린다.

- [ ] **Step 1: 편집기 페이지 골격 — `Medical_space_sim/static/editor.html`**

```html
<!DOCTYPE html>
<html lang="ko">
<head>
  <meta charset="UTF-8" />
  <title>2D 편집기 - 진료공간 디지털 트윈</title>
  <link rel="stylesheet" href="/css/style.css" />
  <style>
    .editor-layout { display: grid; grid-template-columns: 160px 1fr 260px; gap: 12px; max-width: 1200px; }
    .toolbar { background: white; border-radius: 8px; padding: 12px; }
    .toolbar button { width: 100%; margin-bottom: 8px; text-align: left; }
    .toolbar button.active { background: #1d4ed8; }
    .canvas-wrap { background: white; border-radius: 8px; padding: 12px; overflow: auto; }
    .properties { background: white; border-radius: 8px; padding: 12px; }
    .version-bar { display: flex; gap: 8px; align-items: center; margin-bottom: 12px; }
    #space-canvas { border: 1px solid #ddd; cursor: crosshair; }
    .field { margin-bottom: 10px; }
    .field label { display: block; font-size: 12px; color: #555; margin-bottom: 4px; }
    .field input, .field select { width: 100%; padding: 6px 8px; border: 1px solid #ccc; border-radius: 4px; }
  </style>
</head>
<body>
  <header>
    <h1 id="space-title">편집기</h1>
    <a href="/" style="color:white;">← 공간 목록</a>
  </header>
  <main>
    <div class="version-bar">
      <label for="layout-select">버전:</label>
      <select id="layout-select"></select>
      <button id="new-draft-btn" class="secondary">새 버전 만들기</button>
      <button id="confirm-btn">저장 및 확정</button>
      <a id="viewer-link" href="#" class="secondary" style="padding:8px 16px;border-radius:6px;background:#6b7280;color:white;text-decoration:none;">3D로 보기</a>
    </div>
    <div class="editor-layout">
      <div class="toolbar">
        <button id="tool-zone" data-tool="zone">구역 그리기</button>
        <button id="tool-point" data-tool="point">포인트 찍기</button>
        <button id="tool-select" data-tool="select" class="active">선택/이동</button>
      </div>
      <div class="canvas-wrap">
        <canvas id="space-canvas" width="800" height="600"></canvas>
      </div>
      <div class="properties" id="properties-panel">
        <p>구역이나 포인트를 선택하면 속성이 여기 표시됩니다.</p>
      </div>
    </div>
  </main>
  <script src="/js/api.js"></script>
  <script src="/js/editor.js"></script>
</body>
</html>
```

- [ ] **Step 2: 좌표 변환 + 격자 렌더링 — `Medical_space_sim/static/js/editor.js` 최초 버전**

```javascript
const PIXELS_PER_METER = 40;

const urlParams = new URLSearchParams(window.location.search);
const spaceId = Number(urlParams.get("space_id"));

const canvas = document.getElementById("space-canvas");
const ctx = canvas.getContext("2d");

const state = {
  currentLayoutId: null,
  layouts: [],
  zones: [],
  functionalPoints: [],
  tool: "select",
  selectedZoneId: null,
  drawingPoints: [],
};

function metersToPixels(m) {
  return m * PIXELS_PER_METER;
}

function pixelsToMeters(px) {
  return px / PIXELS_PER_METER;
}

function canvasPointFromEvent(evt) {
  const rect = canvas.getBoundingClientRect();
  const px = evt.clientX - rect.left;
  const py = evt.clientY - rect.top;
  return [pixelsToMeters(px), pixelsToMeters(py)];
}

const ZONE_COLORS = {
  진료실: "#bfdbfe",
  대기공간: "#fde68a",
  접수원무: "#fbcfe8",
  검사실: "#c7d2fe",
  처치실: "#fecaca",
  복도: "#e5e7eb",
  기타: "#d1fae5",
};

function drawGrid() {
  ctx.strokeStyle = "#eee";
  ctx.lineWidth = 1;
  for (let x = 0; x <= canvas.width; x += PIXELS_PER_METER) {
    ctx.beginPath();
    ctx.moveTo(x, 0);
    ctx.lineTo(x, canvas.height);
    ctx.stroke();
  }
  for (let y = 0; y <= canvas.height; y += PIXELS_PER_METER) {
    ctx.beginPath();
    ctx.moveTo(0, y);
    ctx.lineTo(canvas.width, y);
    ctx.stroke();
  }
}

function drawZones() {
  for (const zone of state.zones) {
    ctx.fillStyle = ZONE_COLORS[zone.type] || "#eee";
    ctx.strokeStyle = zone.id === state.selectedZoneId ? "#1d4ed8" : "#555";
    ctx.lineWidth = zone.id === state.selectedZoneId ? 3 : 1;
    ctx.beginPath();
    zone.polygon.forEach(([mx, my], i) => {
      const x = metersToPixels(mx);
      const y = metersToPixels(my);
      if (i === 0) ctx.moveTo(x, y); else ctx.lineTo(x, y);
    });
    ctx.closePath();
    ctx.fill();
    ctx.stroke();

    const [lx, my0] = zone.polygon[0];
    ctx.fillStyle = "#111";
    ctx.font = "12px sans-serif";
    ctx.fillText(zone.name, metersToPixels(lx) + 4, metersToPixels(my0) + 14);
  }
}

const POINT_COLORS = {
  접수데스크: "#ec4899",
  대기좌석: "#f59e0b",
  진료테이블: "#3b82f6",
  침상: "#6366f1",
  수납창구: "#14b8a6",
  출입구: "#22c55e",
  기타: "#6b7280",
};

function drawPoints() {
  for (const p of state.functionalPoints) {
    ctx.fillStyle = POINT_COLORS[p.type] || "#000";
    ctx.beginPath();
    ctx.arc(metersToPixels(p.x), metersToPixels(p.y), 6, 0, Math.PI * 2);
    ctx.fill();
  }
}

function drawDrawingInProgress() {
  if (state.tool !== "zone" || state.drawingPoints.length === 0) return;
  ctx.strokeStyle = "#1d4ed8";
  ctx.lineWidth = 2;
  ctx.beginPath();
  state.drawingPoints.forEach(([mx, my], i) => {
    const x = metersToPixels(mx);
    const y = metersToPixels(my);
    if (i === 0) ctx.moveTo(x, y); else ctx.lineTo(x, y);
  });
  ctx.stroke();
  for (const [mx, my] of state.drawingPoints) {
    ctx.fillStyle = "#1d4ed8";
    ctx.beginPath();
    ctx.arc(metersToPixels(mx), metersToPixels(my), 4, 0, Math.PI * 2);
    ctx.fill();
  }
}

function render() {
  ctx.clearRect(0, 0, canvas.width, canvas.height);
  drawGrid();
  drawZones();
  drawPoints();
  drawDrawingInProgress();
}

// Task 9에서 실제 구현으로 교체되는 임시 스텁 (Task 8의 클릭 핸들러가 먼저 참조하므로 필요)
function renderProperties() {}

render();
```

- [ ] **Step 3: 브라우저에서 격자 렌더링 확인**

`http://localhost:8200/editor.html?space_id=1` 접속 → 흰 캔버스 위에 40px 간격 격자가 보이는지 확인 (아직 데이터 로딩/도구 기능은 없음, Task 8에서 이어감).

- [ ] **Step 4: 커밋**

```bash
git add Medical_space_sim/static/editor.html Medical_space_sim/static/js/editor.js
git commit -m "feat: 2D 편집기 골격 및 격자 렌더링 추가"
```

---

## Task 8: 2D 편집기 — 레이아웃 데이터 로딩 + 버전 드롭다운 + 구역 그리기 완성

**Files:**
- Modify: `Medical_space_sim/static/js/editor.js`

- [ ] **Step 1: 데이터 로딩 및 버전 드롭다운 — `editor.js` 끝에 추가**

```javascript
async function loadLayouts() {
  state.layouts = await API.listLayouts(spaceId);
  const select = document.getElementById("layout-select");
  select.innerHTML = "";
  for (const layout of state.layouts) {
    const opt = document.createElement("option");
    opt.value = layout.id;
    opt.textContent = `${layout.version_label} (${layout.status === "draft" ? "편집 중" : layout.is_current ? "현재" : "과거"})`;
    select.appendChild(opt);
  }
  const draft = state.layouts.find((l) => l.status === "draft");
  const current = state.layouts.find((l) => l.is_current);
  const toSelect = draft || current || state.layouts[state.layouts.length - 1];
  if (toSelect) {
    select.value = toSelect.id;
    await loadLayoutDetail(toSelect.id);
  }
  updateVersionButtons();
}

async function loadLayoutDetail(layoutId) {
  const detail = await API.getLayoutDetail(layoutId);
  state.currentLayoutId = detail.id;
  state.zones = detail.zones;
  state.functionalPoints = detail.functional_points;
  state.selectedZoneId = null;
  document.getElementById("viewer-link").href = `/viewer.html?layout_id=${layoutId}`;
  renderProperties();
  render();
  updateVersionButtons();
}

function currentLayout() {
  return state.layouts.find((l) => l.id === state.currentLayoutId);
}

function isEditable() {
  const layout = currentLayout();
  return layout && layout.status === "draft";
}

function updateVersionButtons() {
  const layout = currentLayout();
  const hasDraft = state.layouts.some((l) => l.status === "draft");
  document.getElementById("new-draft-btn").disabled = !layout || !layout.is_current || hasDraft;
  document.getElementById("confirm-btn").disabled = !layout || layout.status !== "draft";
  canvas.style.cursor = isEditable() ? "crosshair" : "not-allowed";
}

document.getElementById("layout-select").addEventListener("change", (e) => {
  loadLayoutDetail(Number(e.target.value));
});

document.getElementById("new-draft-btn").addEventListener("click", async () => {
  await API.newDraftLayout(spaceId);
  await loadLayouts();
});

document.getElementById("confirm-btn").addEventListener("click", async () => {
  await API.confirmLayout(state.currentLayoutId);
  await loadLayouts();
});
```

- [ ] **Step 2: 도구 전환 및 구역 그리기 완성 — `editor.js` 끝에 추가**

더블클릭으로 다각형을 완성하는 방식으로 구현한다(클릭할 때마다 꼭짓점 추가, 더블클릭 시 도형 확정).

```javascript
for (const btn of document.querySelectorAll(".toolbar button[data-tool]")) {
  btn.addEventListener("click", () => {
    for (const b of document.querySelectorAll(".toolbar button[data-tool]")) {
      b.classList.remove("active");
    }
    btn.classList.add("active");
    state.tool = btn.dataset.tool;
    state.drawingPoints = [];
    render();
  });
}

canvas.addEventListener("click", (evt) => {
  if (!isEditable()) return;
  const point = canvasPointFromEvent(evt);

  if (state.tool === "zone") {
    state.drawingPoints.push(point);
    render();
    return;
  }

  if (state.tool === "point") {
    const zone = findZoneContainingPoint(point);
    if (!zone) return;
    createPointAt(zone, point);
    return;
  }

  if (state.tool === "select") {
    const zone = findZoneContainingPoint(point);
    state.selectedZoneId = zone ? zone.id : null;
    renderProperties();
    render();
  }
});

canvas.addEventListener("dblclick", async (evt) => {
  if (state.tool !== "zone" || !isEditable()) return;
  if (state.drawingPoints.length < 3) {
    state.drawingPoints = [];
    render();
    return;
  }
  const created = await API.createZone(state.currentLayoutId, {
    name: `구역${state.zones.length + 1}`,
    type: "기타",
    polygon: state.drawingPoints,
  });
  state.zones.push(created);
  state.drawingPoints = [];
  state.selectedZoneId = created.id;
  renderProperties();
  render();
});

function findZoneContainingPoint([mx, my]) {
  for (let i = state.zones.length - 1; i >= 0; i--) {
    if (isPointInPolygon([mx, my], state.zones[i].polygon)) return state.zones[i];
  }
  return null;
}

function isPointInPolygon([x, y], polygon) {
  let inside = false;
  for (let i = 0, j = polygon.length - 1; i < polygon.length; j = i++) {
    const [xi, yi] = polygon[i];
    const [xj, yj] = polygon[j];
    const intersects = yi > y !== yj > y && x < ((xj - xi) * (y - yi)) / (yj - yi) + xi;
    if (intersects) inside = !inside;
  }
  return inside;
}

async function createPointAt(zone, [mx, my]) {
  const created = await API.createPoint(zone.id, { type: "기타", x: mx, y: my });
  state.functionalPoints.push(created);
  render();
}
```

- [ ] **Step 3: 편집기 초기화 호출부 추가 — `editor.js` 끝에 추가**

```javascript
document.getElementById("space-title").textContent = `편집기 - 공간 #${spaceId}`;
loadLayouts();
```

- [ ] **Step 4: 브라우저에서 수동 확인**

`http://localhost:8200/` → 새 공간 생성 → 편집기 진입 → "구역 그리기" 도구 선택 → 캔버스에 4번 클릭 후 더블클릭 → 구역이 채워진 다각형으로 그려지는지 확인 → 새로고침해도 구역이 유지되는지 확인(`GET /api/layouts/{id}`로 로딩되므로).

- [ ] **Step 5: 커밋**

```bash
git add Medical_space_sim/static/js/editor.js
git commit -m "feat: 편집기 레이아웃 로딩, 버전 전환, 구역 그리기 도구 구현"
```

---

## Task 9: 2D 편집기 — 속성 패널 (구역/포인트 수정·삭제, 출입구 연결)

**Files:**
- Modify: `Medical_space_sim/static/js/editor.js`

**배경:** 포인트는 별도로 선택하지 않고, 소속된 구역을 선택하면 속성 패널에 그 구역의 포인트 목록이 함께 표시되어 그 자리에서 타입/라벨을 수정한다. "포인트 찍기" 도구로 새 포인트를 찍으면 자동으로 그 구역이 선택된다.

- [ ] **Step 1: `createPointAt`이 부모 구역을 선택하도록 수정**

기존 `createPointAt` 함수를 찾아 아래처럼 교체한다:

```javascript
async function createPointAt(zone, [mx, my]) {
  const created = await API.createPoint(zone.id, { type: "기타", x: mx, y: my });
  state.functionalPoints.push(created);
  state.selectedZoneId = zone.id;
  renderProperties();
  render();
}
```

- [ ] **Step 2: 속성 패널 렌더링 — `editor.js` 끝에 추가**

```javascript
const ZONE_TYPE_OPTIONS = ["진료실", "대기공간", "접수원무", "검사실", "처치실", "복도", "기타"];
const POINT_TYPE_OPTIONS = ["접수데스크", "대기좌석", "진료테이블", "침상", "수납창구", "출입구", "기타"];

function renderProperties() {
  const panel = document.getElementById("properties-panel");
  const zone = state.zones.find((z) => z.id === state.selectedZoneId);
  if (!zone) {
    panel.innerHTML = "<p>구역을 선택하면 속성이 여기 표시됩니다.</p>";
    return;
  }

  const editable = isEditable();
  const points = state.functionalPoints.filter((p) => p.zone_id === zone.id);
  const otherZoneOptions = state.zones
    .filter((z) => z.id !== zone.id)
    .map((z) => `<option value="${z.id}">${z.name}</option>`)
    .join("");

  panel.innerHTML = `
    <div class="field">
      <label>구역 이름</label>
      <input id="zone-name-input" value="${zone.name}" ${editable ? "" : "disabled"} />
    </div>
    <div class="field">
      <label>구역 타입</label>
      <select id="zone-type-select" ${editable ? "" : "disabled"}>
        ${ZONE_TYPE_OPTIONS.map((t) => `<option value="${t}" ${t === zone.type ? "selected" : ""}>${t}</option>`).join("")}
      </select>
    </div>
    <button id="zone-delete-btn" class="danger" ${editable ? "" : "disabled"}>구역 삭제</button>
    <hr />
    <h4>기능 포인트 (${points.length})</h4>
    ${points.map((p) => `
      <div class="field" data-point-id="${p.id}">
        <select class="point-type-select" ${editable ? "" : "disabled"}>
          ${POINT_TYPE_OPTIONS.map((t) => `<option value="${t}" ${t === p.type ? "selected" : ""}>${t}</option>`).join("")}
        </select>
        ${p.type === "출입구" ? `
          <select class="point-connects-select" ${editable ? "" : "disabled"}>
            <option value="">연결 구역 선택</option>
            ${otherZoneOptions}
          </select>
        ` : ""}
        <button class="point-delete-btn secondary" ${editable ? "" : "disabled"}>삭제</button>
      </div>
    `).join("")}
  `;

  if (!editable) return;

  document.getElementById("zone-name-input").addEventListener("change", async (e) => {
    const updated = await API.updateZone(zone.id, { name: e.target.value });
    Object.assign(zone, updated);
    render();
  });

  document.getElementById("zone-type-select").addEventListener("change", async (e) => {
    const updated = await API.updateZone(zone.id, { type: e.target.value });
    Object.assign(zone, updated);
    render();
  });

  document.getElementById("zone-delete-btn").addEventListener("click", async () => {
    await API.deleteZone(zone.id);
    state.zones = state.zones.filter((z) => z.id !== zone.id);
    state.functionalPoints = state.functionalPoints.filter((p) => p.zone_id !== zone.id);
    state.selectedZoneId = null;
    renderProperties();
    render();
  });

  for (const row of panel.querySelectorAll("[data-point-id]")) {
    const pointId = Number(row.dataset.pointId);
    const point = points.find((p) => p.id === pointId);

    row.querySelector(".point-type-select").addEventListener("change", async (e) => {
      const updated = await API.updatePointType(pointId, e.target.value);
      Object.assign(point, updated);
      renderProperties();
      render();
    });

    const connectsSelect = row.querySelector(".point-connects-select");
    if (connectsSelect) {
      connectsSelect.value = point.connects_to_zone_id || "";
      connectsSelect.addEventListener("change", async (e) => {
        const value = e.target.value ? Number(e.target.value) : null;
        const updated = await API.updatePointConnection(pointId, value);
        Object.assign(point, updated);
      });
    }

    row.querySelector(".point-delete-btn").addEventListener("click", async () => {
      await API.deletePoint(pointId);
      state.functionalPoints = state.functionalPoints.filter((p) => p.id !== pointId);
      renderProperties();
      render();
    });
  }
}
```

- [ ] **Step 3: `api.js`에 포인트 수정 헬퍼 2개 추가**

`Medical_space_sim/static/js/api.js`의 `deletePoint` 메서드 바로 위에 추가:

```javascript
  async updatePointType(pointId, type) {
    const res = await fetch(`/api/points/${pointId}`, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ type }),
    });
    if (!res.ok) throw new Error(await res.text());
    return res.json();
  },
  async updatePointConnection(pointId, connectsToZoneId) {
    const res = await fetch(`/api/points/${pointId}`, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ connects_to_zone_id: connectsToZoneId }),
    });
    if (!res.ok) throw new Error(await res.text());
    return res.json();
  },
```

- [ ] **Step 4: 브라우저에서 수동 확인**

편집기에서 구역을 그린 뒤 "선택/이동" 도구로 전환해 그 구역을 클릭 → 우측 패널에 이름/타입 입력이 나타나는지, 이름을 바꾸면 캔버스에도 반영되는지 확인.
"포인트 찍기" 도구로 구역 안을 클릭 → 패널의 포인트 목록에 추가되는지, 타입을 "출입구"로 바꾸면 연결 구역 드롭다운이 나타나는지 확인. 확정된(과거) 레이아웃을 버전 드롭다운에서 선택하면 모든 입력이 비활성화(disabled)되는지 확인.

- [ ] **Step 5: 커밋**

```bash
git add Medical_space_sim/static/js/editor.js Medical_space_sim/static/js/api.js
git commit -m "feat: 편집기 속성 패널(구역/포인트 수정·삭제, 출입구 연결) 구현"
```

---

## Task 10: 3D 뷰어 (Three.js 압출 렌더링 + OrbitControls)

**Files:**
- Create: `Medical_space_sim/static/viewer.html`
- Create: `Medical_space_sim/static/js/viewer.js`

**배경:** 별도 빌드 도구 없이 CDN(unpkg)의 Three.js ES 모듈과 `importmap`을 사용한다. 좌표계는 편집기와 동일하게 1 유닛 = 1m이며, 2D의 `(x, y)`를 3D의 `(x, z)` 평면에 매핑하고 `height`만큼 `y`축으로 압출한다.

- [ ] **Step 1: 뷰어 페이지 골격 — `Medical_space_sim/static/viewer.html`**

```html
<!DOCTYPE html>
<html lang="ko">
<head>
  <meta charset="UTF-8" />
  <title>3D 뷰어 - 진료공간 디지털 트윈</title>
  <link rel="stylesheet" href="/css/style.css" />
  <style>
    #viewer-canvas-wrap { width: 100%; height: calc(100vh - 60px); }
    canvas { display: block; }
  </style>
  <script type="importmap">
    {
      "imports": {
        "three": "https://unpkg.com/three@0.160.0/build/three.module.js",
        "three/addons/": "https://unpkg.com/three@0.160.0/examples/jsm/"
      }
    }
  </script>
</head>
<body>
  <header>
    <h1>3D 뷰어</h1>
    <span id="version-label"></span>
  </header>
  <div id="viewer-canvas-wrap"></div>
  <script type="module" src="/js/viewer.js"></script>
</body>
</html>
```

- [ ] **Step 2: Three.js 씬 구성 — `Medical_space_sim/static/js/viewer.js`**

```javascript
import * as THREE from "three";
import { OrbitControls } from "three/addons/controls/OrbitControls.js";

const ZONE_COLORS = {
  진료실: 0xbfdbfe,
  대기공간: 0xfde68a,
  접수원무: 0xfbcfe8,
  검사실: 0xc7d2fe,
  처치실: 0xfecaca,
  복도: 0xe5e7eb,
  기타: 0xd1fae5,
};

const POINT_COLORS = {
  접수데스크: 0xec4899,
  대기좌석: 0xf59e0b,
  진료테이블: 0x3b82f6,
  침상: 0x6366f1,
  수납창구: 0x14b8a6,
  출입구: 0x22c55e,
  기타: 0x6b7280,
};

const urlParams = new URLSearchParams(window.location.search);
const layoutId = Number(urlParams.get("layout_id"));

const wrap = document.getElementById("viewer-canvas-wrap");
const scene = new THREE.Scene();
scene.background = new THREE.Color(0xf5f6f8);

const camera = new THREE.PerspectiveCamera(
  50,
  wrap.clientWidth / wrap.clientHeight,
  0.1,
  1000
);
camera.position.set(15, 15, 15);

const renderer = new THREE.WebGLRenderer({ antialias: true });
renderer.setSize(wrap.clientWidth, wrap.clientHeight);
wrap.appendChild(renderer.domElement);

const controls = new OrbitControls(camera, renderer.domElement);
controls.target.set(5, 0, 5);
controls.enableDamping = true;

scene.add(new THREE.AmbientLight(0xffffff, 0.7));
const dirLight = new THREE.DirectionalLight(0xffffff, 0.6);
dirLight.position.set(10, 20, 10);
scene.add(dirLight);

const floor = new THREE.Mesh(
  new THREE.PlaneGeometry(200, 200),
  new THREE.MeshStandardMaterial({ color: 0xffffff })
);
floor.rotation.x = -Math.PI / 2;
scene.add(floor);

function buildZoneMesh(zone) {
  const shape = new THREE.Shape();
  zone.polygon.forEach(([x, y], i) => {
    if (i === 0) shape.moveTo(x, y); else shape.lineTo(x, y);
  });

  const geometry = new THREE.ExtrudeGeometry(shape, {
    depth: zone.height,
    bevelEnabled: false,
  });
  const material = new THREE.MeshStandardMaterial({
    color: ZONE_COLORS[zone.type] || 0xdddddd,
    transparent: true,
    opacity: 0.85,
    side: THREE.DoubleSide,
  });
  const mesh = new THREE.Mesh(geometry, material);
  // Shape는 XY 평면에 그렸으므로 X축 기준 -90도 회전해 바닥(XZ 평면) 위로 세운다.
  mesh.rotation.x = -Math.PI / 2;
  return mesh;
}

function buildPointMarker(point) {
  const geometry = new THREE.CylinderGeometry(0.15, 0.15, 0.5, 16);
  const material = new THREE.MeshStandardMaterial({
    color: POINT_COLORS[point.type] || 0x000000,
  });
  const mesh = new THREE.Mesh(geometry, material);
  mesh.position.set(point.x, 0.25, point.y);
  return mesh;
}

async function loadAndRender() {
  const res = await fetch(`/api/layouts/${layoutId}`);
  const layout = await res.json();
  document.getElementById("version-label").textContent =
    `${layout.version_label} (${layout.status === "draft" ? "편집 중" : layout.is_current ? "현재" : "과거"})`;

  for (const zone of layout.zones) {
    scene.add(buildZoneMesh(zone));
  }
  for (const point of layout.functional_points) {
    scene.add(buildPointMarker(point));
  }
}

function animate() {
  requestAnimationFrame(animate);
  controls.update();
  renderer.render(scene, camera);
}

loadAndRender();
animate();

window.addEventListener("resize", () => {
  camera.aspect = wrap.clientWidth / wrap.clientHeight;
  camera.updateProjectionMatrix();
  renderer.setSize(wrap.clientWidth, wrap.clientHeight);
});
```

- [ ] **Step 3: 브라우저에서 수동 확인**

편집기에서 구역 2~3개(예: 대기공간, 진료실)를 그리고 저장한 뒤, 상단 "3D로 보기" 링크 클릭 → 3D 공간이 타입별 색상으로 압출되어 보이는지 확인. 마우스 드래그로 회전, 스크롤로 확대/축소가 되는지 확인. 편집기에서 "출입구" 포인트를 하나 찍은 뒤 다시 3D 뷰어를 열어 초록색 마커로 표시되는지 확인.

- [ ] **Step 4: 커밋**

```bash
git add Medical_space_sim/static/viewer.html Medical_space_sim/static/js/viewer.js
git commit -m "feat: 3D 뷰어(Three.js 압출 렌더링, OrbitControls) 구현"
```

---

## Task 11: 통합 시나리오 검증 (스펙 "테스트/검증 방법" 전체 확인)

**Files:** 없음 (수동 검증만 수행, 문제 발견 시 해당 Task로 돌아가 수정)

- [ ] **Step 1: 자동화 테스트 전체 재실행**

Run: `cd Medical_space_sim && python -m pytest -v`
Expected: 전체 PASS

- [ ] **Step 2: 공간·구역·포인트 생성 시나리오**

서버 실행: `python -m uvicorn app:app --port 8200` (Medical_space_sim 디렉터리에서)

1. `http://localhost:8200/`에서 새 공간 "OO진료과 외래" 생성
2. 편집기에서 구역 3~4개(대기공간, 접수원무, 진료실 2개) 그리고 각각 이름·타입 지정
3. 브라우저 새로고침 후에도 구역이 그대로 유지되는지 확인

- [ ] **Step 3: 기능 포인트 및 출입구 연결 시나리오**

1. "포인트 찍기" 도구로 접수데스크(접수원무 구역), 대기좌석(대기공간 구역) 배치
2. 대기공간과 진료실1 각각에 "출입구" 포인트를 하나씩 찍고, 서로를 `connects_to_zone_id`로 연결
3. 새로고침 후 속성 패널에서 연결 구역 드롭다운이 올바르게 선택되어 있는지 확인

- [ ] **Step 4: 3D 뷰어 확인**

1. "3D로 보기" 클릭 → 구역들이 타입별 색상으로 압출 렌더링되는지 확인
2. 마우스 드래그(회전), 스크롤(확대/축소) 정상 동작 확인
3. 출입구 포인트가 초록색 마커로 표시되는지 확인

- [ ] **Step 5: 리모델링(버전 관리) 시나리오**

1. 편집기에서 "저장 및 확정" 클릭 → 버전 드롭다운에 "v1 (현재)"로 표시되는지 확인
2. "새 버전 만들기" 클릭 → 기존 구역들이 그대로 복제된 새 draft("v2 (편집 중)")로 전환되는지 확인
3. v2에서 구역 하나를 삭제하고 "저장 및 확정" 클릭
4. 버전 드롭다운에서 "v1 (과거)"를 선택 → 삭제했던 구역이 v1에는 그대로 남아 있고, 모든 입력이 비활성화(읽기 전용)되어 있는지 확인
5. "v2 (현재)"를 다시 선택 → 구역이 삭제된 상태로 보이는지 확인

- [ ] **Step 6: 발견된 문제 수정**

위 시나리오 중 실패하는 부분이 있으면 해당 Task로 돌아가 코드를 수정하고, 관련 pytest가 있다면 다시 실행해 통과를 확인한 뒤 수정 커밋을 추가한다.

```bash
git add -A
git commit -m "fix: 통합 검증 중 발견된 문제 수정"
```
(문제가 없었다면 이 커밋은 생략한다.)

---
