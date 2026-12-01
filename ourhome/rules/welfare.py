"""복지서비스 후보 규칙. 소득 등 세부 선정기준은 판정하지 않는다."""
from __future__ import annotations

import datetime as dt
import re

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


# 가구 상황이 맞아야 하는 대상 특성(목록 응답의 대상 이름에 이 말이 들어 있으면 그 특성으로 본다)
SPECIFIC_TARGETS = {"장애": "장애인", "한부모": "한부모·조손", "조손": "한부모·조손", "다자녀": "다자녀",
                    "다문화": "다문화·탈북민", "탈북": "다문화·탈북민", "보훈": "보훈대상자"}


def member_targets(member: dict, family: dict) -> set[str]:
    flags = list(member.get("household", [])) + list(family.get("household", []))
    return {HOUSEHOLD_ALIASES[f] for f in flags if f in HOUSEHOLD_ALIASES}


def fits_target(service: dict, member: dict, family: dict) -> bool:
    """장애인·한부모처럼 특정 가구만 받는 서비스는 그 특성이 있는 구성원에게만 후보로 보여 준다.
    소득(저소득)은 판정하지 않으므로 소득 조건만 있는 서비스는 그대로 후보로 둔다.
    (2026-12-01 실제 응답: 중앙부처 trgterIndvdlArray, 지자체 trgterIndvdlNmArray 에 '장애인,저소득' 꼴)"""
    raw = service.get("trgterIndvdlArray") or service.get("trgterIndvdlNmArray") or ""
    needed = {cat for tok in re.split(r"[,/]", raw) for key, cat in SPECIFIC_TARGETS.items() if key in tok}
    return not needed or bool(needed & member_targets(member, family))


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
