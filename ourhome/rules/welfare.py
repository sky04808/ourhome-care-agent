"""복지서비스 후보 규칙. 소득 등 세부 선정기준은 판정하지 않는다."""
from __future__ import annotations

import datetime as dt

# 한국사회보장정보원 코드표(확인 필요 TODO-VERIFY: 참고문서 코드표로 대조)
LIFE_CODES = {"영유아": "001", "아동": "002", "청소년": "003", "청년": "004",
              "중장년": "005", "노년": "006", "임신·출산": "007"}
TARGET_CODES = {"다문화·탈북민": "010", "다자녀": "020", "보훈대상자": "030",
                "장애인": "040", "저소득": "050", "한부모·조손": "060"}
HOUSEHOLD_ALIASES = {"장애": "장애인", "장애인": "장애인", "발달장애": "장애인", "다자녀": "다자녀",
                     "한부모": "한부모·조손", "조손": "한부모·조손", "저소득": "저소득",
                     "기초생활": "저소득", "차상위": "저소득", "다문화": "다문화·탈북민",
                     "보훈": "보훈대상자"}

NEW_WINDOW_DAYS = 7
TOP_PER_MEMBER = 3


def life_stage(age: int) -> str:
    if age <= 5:
        return "영유아"
    if age <= 12:
        return "아동"
    if age <= 18:
        return "청소년"
    if age <= 34:
        return "청년"
    if age <= 64:
        return "중장년"
    return "노년"


def target_code(member: dict, family: dict) -> str | None:
    flags = list(member.get("household", [])) + list(family.get("household", []))
    names = [HOUSEHOLD_ALIASES.get(f) for f in flags]
    for preferred in ("장애인", "한부모·조손", "다자녀", "저소득", "다문화·탈북민", "보훈대상자"):
        if preferred in names:
            return TARGET_CODES[preferred]
    return None


def is_new(last_mod_ymd: str, as_of_iso: str) -> bool:
    if not last_mod_ymd or len(last_mod_ymd) < 8:
        return False
    try:
        mod = dt.date(int(last_mod_ymd[:4]), int(last_mod_ymd[4:6]), int(last_mod_ymd[6:8]))
    except ValueError:
        return False
    base = dt.date.fromisoformat(as_of_iso)
    return base - dt.timedelta(days=NEW_WINDOW_DAYS) <= mod <= base


def in_period(begin: str, end: str, as_of_iso: str) -> bool:
    """시행 기간이 적혀 있으면 기준일이 그 안에 있는지. 비어 있으면 상시로 본다."""
    d = as_of_iso.replace("-", "")
    if end and len(end) >= 8 and end[:8] < d:
        return False
    if begin and len(begin) >= 8 and begin[:8] > d:
        return False
    return True


def rank(services: list[dict]) -> list[dict]:
    """조회수 많은 순, 같으면 서비스 ID 순(결과 순서를 고정)."""
    def views(s):
        try:
            return int(s.get("inqNum") or 0)
        except ValueError:
            return 0
    return sorted(services, key=lambda s: (-views(s), s.get("servId", "")))
