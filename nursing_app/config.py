from dateutil.relativedelta import relativedelta

# 병동 구성 (유형 코드 → 병동 목록)
WARD_CONFIG = {
    "통합서비스": ["91병동", "92병동", "81병동", "82병동", "71병동", "72병동", "61병동", "62병동"],
    "일반병동":   ["51병동", "52병동", "63병동", "53병동", "43병동"],
    "성인ICU":    ["MICU", "SICU", "ERICU", "TICU"],
    "신생아ICU":  ["NICU"],
}

WARD_TYPE_ORDER = ["통합서비스", "일반병동", "성인ICU", "신생아ICU"]

# 역방향: 병동코드 → 유형
WARD_TO_TYPE: dict[str, str] = {
    ward: wtype
    for wtype, wards in WARD_CONFIG.items()
    for ward in wards
}

ALL_WARDS = [w for wards in WARD_CONFIG.values() for w in wards]


def get_billing_month(record_date, ward_type: str) -> str:
    """
    일자와 병동 유형을 받아 해당 데이터가 속하는 '신고월' 레이블(YYYY-MM) 반환.
    - 통합서비스: 16일~익월 15일 → 16일 이후는 익월 신고
    - 그 외: 15일~익월 14일 → 15일 이후는 익월 신고
    """
    if ward_type == "통합서비스":
        cutoff = 16
    else:
        cutoff = 15

    if record_date.day >= cutoff:
        billing = record_date + relativedelta(months=1)
    else:
        billing = record_date

    return billing.strftime("%Y-%m")


def get_billing_quarter(billing_month_str: str) -> str:
    """'YYYY-MM' → 'YYYY-QN' 분기 레이블"""
    from datetime import date
    year, month = map(int, billing_month_str.split("-"))
    q = (month - 1) // 3 + 1
    return f"{year}-Q{q}"


# 건강보험 고시 기준 기본 등급 임계값 (grade_config.json 초기화용)
DEFAULT_GRADE_CONFIG = {
    "일반병동": [
        {"grade": "S등급", "min": 0.0,  "max": 1.5},
        {"grade": "1등급", "min": 1.5,  "max": 2.0},
        {"grade": "2등급", "min": 2.0,  "max": 2.5},
        {"grade": "3등급", "min": 2.5,  "max": 9999.0},
    ],
    "통합서비스": [
        {"grade": "S등급", "min": 0.0,  "max": 1.5},
        {"grade": "1등급", "min": 1.5,  "max": 2.0},
        {"grade": "2등급", "min": 2.0,  "max": 2.5},
        {"grade": "3등급", "min": 2.5,  "max": 9999.0},
    ],
    "성인ICU": [
        {"grade": "S등급", "min": 0.0,  "max": 1.2},
        {"grade": "A등급", "min": 1.2,  "max": 1.5},
        {"grade": "1등급", "min": 1.5,  "max": 2.0},
        {"grade": "2등급", "min": 2.0,  "max": 2.5},
        {"grade": "3등급", "min": 2.5,  "max": 9999.0},
    ],
    "신생아ICU": [
        {"grade": "S등급", "min": 0.0,  "max": 0.5},
        {"grade": "1등급", "min": 0.5,  "max": 0.75},
        {"grade": "2등급", "min": 0.75, "max": 1.0},
        {"grade": "3등급", "min": 1.0,  "max": 9999.0},
    ],
}

DEFAULT_MEMO = "건강보험 고시 제2023-172호 기준 (2024.1.1 시행, 상급종합병원)"

# 등급별 색상 (조건부 서식용)
GRADE_COLORS = {
    "S등급": "#1a7f37",
    "A등급": "#2da44e",
    "1등급": "#57ab5a",
    "2등급": "#f9c513",
    "3등급": "#e5534b",
    "미산정": "#aaaaaa",
}
