import json
import os
from datetime import datetime
from config import DEFAULT_GRADE_CONFIG, DEFAULT_MEMO

CONFIG_PATH = os.path.join(os.path.dirname(__file__), "grade_config.json")


def _init_config_file():
    if not os.path.exists(CONFIG_PATH):
        save_grade_config(DEFAULT_GRADE_CONFIG, DEFAULT_MEMO)


def load_grade_config() -> dict:
    _init_config_file()
    with open(CONFIG_PATH, "r", encoding="utf-8") as f:
        data = json.load(f)
    return data


def save_grade_config(grades_by_type: dict, memo: str = ""):
    payload = {k: v for k, v in grades_by_type.items()}
    payload["last_updated"] = datetime.now().strftime("%Y-%m-%d %H:%M")
    payload["memo"] = memo
    with open(CONFIG_PATH, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)


def calc_grade(ratio: float, ward_type: str) -> str:
    """환자수/간호사수 비율과 병동 유형으로 간호등급 반환."""
    if ratio is None or ratio <= 0:
        return "미산정"
    config = load_grade_config()
    thresholds = config.get(ward_type, [])
    for row in thresholds:
        if row["min"] <= ratio < row["max"]:
            return row["grade"]
    return "미산정"


def get_grade_order(ward_type: str) -> list[str]:
    """해당 유형의 등급 순서 목록 반환 (좋은 등급 → 나쁜 등급)."""
    config = load_grade_config()
    return [row["grade"] for row in config.get(ward_type, [])]
