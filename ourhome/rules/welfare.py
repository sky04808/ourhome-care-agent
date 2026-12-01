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


# 장애는 그 사람 자신의 특성이다. 가족에 장애인이 있다고 부모까지 '장애인 대상' 서비스로 찾지 않는다
PERSONAL_TARGETS = {"장애인"}


def _own_targets(member: dict) -> set[str]:
    return {HOUSEHOLD_ALIASES[f] for f in member.get("household", []) if f in HOUSEHOLD_ALIASES}


def _family_targets(family: dict) -> set[str]:
    return {HOUSEHOLD_ALIASES[f] for f in family.get("household", []) if f in HOUSEHOLD_ALIASES}


def target_code(member: dict, family: dict) -> str | None:
    names = _own_targets(member) | (_family_targets(family) - PERSONAL_TARGETS)
    for preferred in ("장애인", "한부모·조손", "다자녀", "저소득", "다문화·탈북민", "보훈대상자"):
        if preferred in names:
            return TARGET_CODES[preferred]
    return None


# 가구 상황이 맞아야 하는 대상 특성(목록 응답의 대상 이름에 이 말이 들어 있으면 그 특성으로 본다)
SPECIFIC_TARGETS = {"장애": "장애인", "한부모": "한부모·조손", "조손": "한부모·조손", "다자녀": "다자녀",
                    "다문화": "다문화·탈북민", "탈북": "다문화·탈북민", "보훈": "보훈대상자"}


FAMILY_WORDS = ("가족", "부모", "보호자", "양육")
FEMALE_ROLES = {"엄마", "어머니", "딸", "큰딸", "작은딸", "할머니", "외할머니", "누나", "언니", "여동생", "아내"}
MALE_ROLES = {"아빠", "아버지", "아들", "큰아들", "작은아들", "할아버지", "외할아버지", "형", "오빠", "남동생", "남편"}


def _tags(service: dict) -> str:
    return service.get("trgterIndvdlArray") or service.get("trgterIndvdlNmArray") or ""


def fits_target(service: dict, member: dict, family: dict) -> bool:
    """장애인·한부모처럼 특정 가구만 받는 서비스는 그 특성이 있는 구성원에게만 후보로 보여 준다.
    소득(저소득)은 판정하지 않으므로 소득 조건만 있는 서비스는 그대로 후보로 둔다.
    가족에 장애인이 있으면, 장애인 대상 서비스 중 이름·설명에 가족·부모·보호자·양육이 들어간 것만 다른 가족에게 보여 준다.
    (2026-12-01 실제 응답: 중앙부처 trgterIndvdlArray, 지자체 trgterIndvdlNmArray 에 '장애인,저소득' 꼴)"""
    needed = {cat for tok in re.split(r"[,/]", _tags(service)) for key, cat in SPECIFIC_TARGETS.items() if key in tok}
    if not needed or needed & _own_targets(member):
        return True
    fam_hit = needed & _family_targets(family)
    if not fam_hit:
        return False
    if fam_hit <= PERSONAL_TARGETS:
        text = (service.get("servNm") or "") + (service.get("servDgst") or "")
        return any(w in text for w in FAMILY_WORDS)
    return True


def gender_of(member: dict) -> str | None:
    if member.get("gender") in ("F", "M"):
        return member["gender"]
    name = member.get("name", "")
    return "F" if name in FEMALE_ROLES else "M" if name in MALE_ROLES else None


def fits_name(service: dict, member: dict) -> bool:
    """서비스 이름이 특정 사람만을 말하면 맞지 않는 구성원에게는 빼는 규칙(2026-12-01 실제 결과 검토로 추가):
    임산부·임신·출산 → 임신 표시가 있는 사람만 / '여성' → 남성 제외 / '아빠'·'남성' → 여성과 미성년 제외."""
    name = service.get("servNm") or ""
    flags = set(member.get("household", []))
    if any(k in name for k in ("임산부", "임신", "출산")) and not flags & {"임신", "임산부"}:
        return False
    g = gender_of(member)
    if "여성" in name and g == "M":
        return False
    if any(k in name for k in ("아빠", "남성")) and (g == "F" or member.get("age", 30) < 19):
        return False
    return True


def fits(service: dict, member: dict, family: dict) -> bool:
    return fits_target(service, member, family) and fits_name(service, member)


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
    """소득 조건이 없는 서비스 먼저, 그다음 조회수 많은 순, 같으면 서비스 ID 순(결과 순서를 고정).
    소득은 판정하지 않으므로 생계급여처럼 저소득 대상 서비스가 모든 어른 맨 위에 오지 않게 한다."""
    def views(s):
        try:
            return int(s.get("inqNum") or 0)
        except ValueError:
            return 0
    return sorted(services, key=lambda s: ("저소득" in _tags(s), -views(s), s.get("servId", "")))
