"""복지서비스 후보 규칙. 소득 등 세부 선정기준은 판정하지 않는다."""
from __future__ import annotations

import datetime as dt
import re

# 한국사회보장정보원 코드표(지자체 코드표 v1.0, 중앙부처 활용가이드 v2.2 와 대조 완료 2026-12-01)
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


# 사람들이 쓰는 말('한부모가정', '장애아동', '기초수급', '차상위계층', '국가유공자', '다문화가정')에 들어 있는
# 낱말 → 대상 특성. 2026-12-02 점검: 정확히 '한부모'라고 써야만 알아들어 한부모 대상 지원이 빠지던 문제
HOUSEHOLD_KEYWORDS = (("장애", "장애인"), ("한부모", "한부모·조손"), ("조손", "한부모·조손"), ("다자녀", "다자녀"),
                      ("수급", "저소득"), ("기초생활", "저소득"), ("차상위", "저소득"), ("저소득", "저소득"),
                      ("다문화", "다문화·탈북민"), ("탈북", "다문화·탈북민"), ("북한이탈", "다문화·탈북민"),
                      ("보훈", "보훈대상자"), ("유공", "보훈대상자"))
PREGNANT_WORDS = ("임신", "임산부", "출산", "산모")


def household_category(flag: str) -> str | None:
    flag = (flag or "").strip()
    if flag in HOUSEHOLD_ALIASES:
        return HOUSEHOLD_ALIASES[flag]
    if flag in TARGET_CODES:
        return flag
    return next((cat for key, cat in HOUSEHOLD_KEYWORDS if key in flag), None)


def _cats(flags) -> set[str]:
    return {c for c in (household_category(f) for f in flags or []) if c}


def _own_targets(member: dict) -> set[str]:
    return _cats(member.get("household", []))


def _family_targets(family: dict) -> set[str]:
    return _cats(family.get("household", []))


def life_codes(member: dict) -> list[str]:
    """나이에 맞는 생애주기 + 임신 중이면 '임신·출산'도(중앙부처·지자체 모두 따로 분류한다)."""
    codes = [LIFE_CODES[life_stage(int(member["age"]))]]
    if any(w in f for f in member.get("household", []) for w in PREGNANT_WORDS):
        codes.append(LIFE_CODES["임신·출산"])
    return codes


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
    flags = member.get("household", [])
    if any(k in name for k in ("임산부", "임신", "출산")) and not any(w in f for f in flags for w in PREGNANT_WORDS):
        return False
    g = gender_of(member)
    if "여성" in name and g == "M":
        return False
    if any(k in name for k in ("아빠", "남성")) and (g == "F" or member.get("age", 30) < 19):
        return False
    return True


# 이름에 이 말이 있으면 그 상황인 가족만 받는 서비스(가족 프로필 household 에 같은 말이 있어야 후보로 둔다)
# 2026-12-01 실제 결과 검토: 아이에게 '입양아동 지원', 24세 아들에게 '자립준비청년 자립수당', 38세 엄마에게 '신혼부부' 지원이 떴다
STATUS_WORDS = ("입양", "자립준비", "보호종료", "위탁", "신혼", "한부모", "조손", "다문화", "탈북", "북한이탈",
                "보훈", "국가유공", "참전")

# 이름에 대상 나이를 뜻하는 말이 있으면 그 나이(만 나이, 이상·이하)만 후보로 둔다.
# 낱말 뜻(영아 0~2세, 영유아 0~6세, 청년 19~39세, 노인 65세 이상 등)과 이름에 나이가 박힌 제도(2026년 기준)만 적는다.
AGE_WORDS = (
    ("부모급여", 0, 1),    # 0~23개월
    ("첫만남", 0, 1),      # 첫만남이용권: 출생 아동
    ("아가", 0, 2),        # '아가와 엄마를 위한 공익보험' 같은 갓난아기·임신 대상
    ("아기", 0, 2),
    ("영아", 0, 2),
    ("영유아", 0, 6),
    ("유아학비", 3, 5),
    ("누리과정", 3, 5),
    ("양육수당", 0, 7),    # 86개월 미만
    ("아동수당", 0, 8),    # 2026년 만 9세 미만
    ("청년", 19, 39),
    ("직장인", 19, 64),    # 근로 연령(78세 할머니에게 '직장인 점심밥'이 뜨지 않게)
    ("신중년", 50, 69),
    ("고령자", 50, 150),
    ("대상포진", 50, 150),  # 지자체 대상포진 예방접종 지원은 50세 또는 65세 이상(2026-12-02 구미시 결과에서 38세에게 뜸)
    ("시니어", 50, 150),
    ("50+", 50, 150),
    ("노인", 65, 150),
    ("어르신", 65, 150),
)
# '노인 가족 돌봄'처럼 어르신을 모시는 가족을 위한 서비스는 나이 규칙을 적용하지 않는다
CARER_WORDS = ("가족", "보호자", "부양")


def _flags(member: dict, family: dict) -> set[str]:
    return set(member.get("household", [])) | set(family.get("household", []))


def fits_status(service: dict, member: dict, family: dict) -> bool:
    name = service.get("servNm") or ""
    flags = _flags(member, family)
    for w in STATUS_WORDS:
        if w in name and not any(w in f for f in flags):
            return False
    return True


def fits_age(service: dict, member: dict) -> bool:
    name = service.get("servNm") or ""
    age = member.get("age")
    if age is None:
        return True
    for word, lo, hi in AGE_WORDS:
        if word not in name:
            continue
        if word in ("노인", "어르신") and any(c in name for c in CARER_WORDS):
            continue
        if not lo <= int(age) <= hi:
            return False
    return True


# 이름에 병 이름이 있으면 그 병이 가족 프로필(conditions)에 있는 사람만. 검진·예방처럼 건강한 사람도 받는 것은 예외
# 2026-12-01 실제 결과: 병이 없는 엄마·아빠에게 '고혈압·당뇨병 등록관리사업'이 떴다
DISEASE_WORDS = ("고혈압", "당뇨", "치매", "천식", "아토피", "희귀질환", "난치", "암환자", "결핵", "정신질환",
                 "중증질환", "뇌전증")
SCREENING_WORDS = ("검진", "검사", "예방", "조기")


def _has(conditions, needed) -> bool:
    return any(w in c or c in w for w in needed for c in conditions or [] if c)


def fits_condition(service: dict, member: dict, family: dict | None = None) -> bool:
    """'치매노인 가족 휴가제'처럼 환자를 돌보는 가족용이면 가족 중 누군가 그 병이 있을 때 보여 준다."""
    name = service.get("servNm") or ""
    needed = [w for w in DISEASE_WORDS if w in name]
    if not needed or any(w in name for w in SCREENING_WORDS):
        return True
    if any(c in name for c in CARER_WORDS):
        return any(_has(m.get("conditions"), needed) for m in (family or {}).get("members", [member]))
    return _has(member.get("conditions"), needed)


def _family_has_disability(family: dict) -> bool:
    words = list(family.get("household", []))
    for m in family.get("members", []):
        words += m.get("household", []) + m.get("conditions", [])
    return any("장애" in w for w in words)


def fits_disability_name(service: dict, family: dict) -> bool:
    """이름에 '장애'가 들어간 서비스는 가족에 장애가 있는 사람이 있을 때만.
    (2026-12-02 구미시 결과: 장애 없는 가족에게 '장애인인식개선 강사양성'이 떴다. 대상 표시는 비어 있었음)"""
    return "장애" not in (service.get("servNm") or "") or _family_has_disability(family)


def fits(service: dict, member: dict, family: dict) -> bool:
    return (fits_target(service, member, family) and fits_disability_name(service, family) and fits_name(service, member)
            and fits_status(service, member, family) and fits_age(service, member)
            and fits_condition(service, member, family))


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


# 소득 조건으로 보는 말(소득은 판정하지 않으므로 이런 서비스는 뒤로 보낸다)
INCOME_WORDS = ("저소득", "기초생활", "차상위", "생계급여", "의료급여", "중위소득")
# 생애주기가 이만큼 이상 걸쳐 있으면 누구나 받는 넓은 서비스로 본다
BROAD_STAGES = 4


def income_based(service: dict) -> bool:
    text = _tags(service) + (service.get("servNm") or "") + (service.get("servDgst") or "")
    return any(w in text for w in INCOME_WORDS)


def stage_count(service: dict) -> int:
    """목록 응답의 생애주기(중앙부처 lifeArray, 지자체 lifeNmArray: '청년,중장년,노년' 꼴) 개수. 없으면 넓은 것으로 본다."""
    raw = service.get("lifeArray") or service.get("lifeNmArray") or ""
    stages = {t.strip() for t in re.split(r"[,/]", raw) if t.strip()}
    return len(stages) or len(LIFE_CODES)


def rank(services: list[dict]) -> list[dict]:
    """1) 소득 조건이 없는 서비스 먼저(생계급여·월세대출처럼 소득을 보는 서비스가 모든 어른 맨 위에 오지 않게)
    2) 그 나이대에 맞춘 서비스 먼저(생애주기 4개 이상에 걸친 넓은 서비스는 뒤로)
    3) 조회수 많은 순, 같으면 서비스 ID 순(결과 순서를 고정)."""
    def views(s):
        try:
            return int(s.get("inqNum") or 0)
        except ValueError:
            return 0
    return sorted(services, key=lambda s: (income_based(s), stage_count(s) >= BROAD_STAGES, -views(s), s.get("servId", "")))
