"""가족 프로필.

심사용 테스트 가족은 읽기 전용 원본이다. 대화 중 수정(예: '아들 알레르기에 우유 추가')은
에이전트가 수정된 members 를 도구에 넘기는 방식으로 그 대화에만 적용된다.
그래서 여러 사람이 동시에 써도 서로의 결과가 바뀌지 않는다.
"""
from __future__ import annotations

import copy
import json
from functools import lru_cache

from . import config, regions
from .korean import josa


@lru_cache(maxsize=1)
def _fixtures() -> dict:
    data = json.loads((config.DATA_DIR / "test_families.json").read_text(encoding="utf-8"))
    return {k: v for k, v in data.items() if not k.startswith("_")}


def test_family(family_id: int | str) -> dict:
    fam = _fixtures().get(str(family_id))
    if fam is None:
        raise ValueError(f"테스트 가족 {family_id}번은 없어요. 1~4번 중에서 골라 주세요.")
    return copy.deepcopy(fam)


def resolve(family_id: int | None = None, members: list[dict] | None = None,
            region: dict | None = None, household: list[str] | None = None) -> dict:
    """도구 입력을 하나의 가족 정보로 합친다. 직접 넘긴 값이 테스트 가족 원본보다 우선한다."""
    fam = test_family(family_id) if family_id else {"name": "우리 가족", "members": [], "household": []}
    members, region = _maybe_json(members), _region_aliases(_maybe_json(region))
    if isinstance(members, list):
        members = [_maybe_json(m) for m in members]
    if isinstance(members, (dict, str)):  # 한 사람만 목록 없이 넘긴 경우(dict 를 그대로 돌면 키 이름이 구성원이 됨)
        members = [members]
    if isinstance(region, str):  # '부산 해운대구'처럼 글자로 넘긴 경우
        region = {"address": region} if region.strip() else None
    if members:
        fam["members"] = copy.deepcopy(members)
    if region:
        old = fam.get("region", {})
        moved = any(region.get(k) and region.get(k) != old.get(k) for k in ("ctpv", "sgg", "address"))
        # 다른 동네를 말하면 테스트 가족의 측정소·격자 값을 버리고 새로 찾는다
        fam["region"] = dict(region) if moved else {**old, **region}
    if fam.get("region"):
        fam["region"] = regions.complete(fam["region"])
    if household is not None:
        fam["household"] = _as_list(household)
    if not fam.get("members"):
        raise ValueError("가족 구성원 정보가 없어요. 테스트 가족 번호나 구성원 정보를 알려 주세요.")
    fam["members"] = [_normalize_member(m, i) for i, m in enumerate(fam["members"], 1)]
    fam["household"] = _as_list(fam.get("household"))
    return fam


LIST_FIELDS = ("allergies", "conditions", "household")

# 모델이 도구 설명과 다른 키 이름(한글·비슷한 영어)으로 넘겨도 같은 뜻으로 읽는다.
# 2026-12-05 빌더 Playground: 직접 입력한 가족이 '구성원1·구성원2', '지역을 알려 주세요'로 되물어짐
MEMBER_KEYS = {
    "name": ("name", "relation", "relationship", "role", "title", "label", "who", "member", "호칭", "관계", "이름"),
    "age": ("age", "years", "age_years", "나이", "만나이"),
    "allergies": ("allergies", "allergy", "allergens", "알레르기", "알러지"),
    "conditions": ("conditions", "condition", "diseases", "disease", "illnesses", "health", "질환", "질병", "건강"),
    "school": ("school", "school_name", "학교", "학교명", "학교이름"),
    "medicines": ("medicines", "medicine", "medications", "medication", "drugs", "prescriptions", "약", "복용약", "처방약"),
    "household": ("household", "가구", "가구상황"),
}
REGION_KEYS = {
    "ctpv": ("ctpv", "sido", "province", "city", "state", "시도", "시·도"),
    "sgg": ("sgg", "sigungu", "district", "gu", "county", "시군구", "시·군·구", "구"),
    "address": ("address", "addr", "location", "area", "region", "주소", "지역", "사는곳", "사는 곳"),
}


def _maybe_json(v):
    """'[{"name": "아들"}]'처럼 JSON 글자로 온 값은 풀어서 쓴다."""
    if isinstance(v, str) and v.strip()[:1] in "[{":
        try:
            return json.loads(v)
        except ValueError:
            return v
    return v


def _rename(d: dict, table: dict) -> dict:
    out = dict(d)
    for key, aliases in table.items():
        if out.get(key) not in (None, "", [], {}):
            continue
        for a in aliases:
            if a != key and out.get(a) not in (None, "", [], {}):
                out[key] = out[a]
                break
    return out


def _region_aliases(region):
    if not isinstance(region, dict):
        return region
    reg = _rename(region, REGION_KEYS)
    if not any(reg.get(k) for k in ("ctpv", "sgg", "address")):  # 모르는 키뿐이면 글자 값을 이어 주소로 본다
        text = " ".join(str(v) for v in region.values() if isinstance(v, str) and v.strip())
        if text:
            reg["address"] = text
    return reg


def _as_list(value) -> list[str]:
    """'땅콩' 이나 '땅콩, 우유' 처럼 글자로 와도 목록으로. (글자 그대로 두면 한 글자씩 비교하게 됨)"""
    if value is None:
        return []
    if isinstance(value, str):
        return [v.strip() for v in value.replace("·", ",").split(",") if v.strip()]
    if not isinstance(value, (list, tuple, set)):
        value = [value]
    return [str(v).strip() for v in value if v is not None and str(v).strip()]


def _normalize_member(m, index: int) -> dict:
    """모델이 넘긴 구성원 모양이 조금 달라도(글자 하나, 목록 대신 글자 등) 같은 판정이 나오게 맞춘다."""
    if isinstance(m, str):
        m = {"name": m}
    if not isinstance(m, dict):
        raise ValueError("구성원 정보는 {name, age, …} 모양으로 알려 주세요.")
    m = _rename(m, MEMBER_KEYS)
    m["name"] = str(m.get("name") or f"구성원{index}").strip()
    for f in LIST_FIELDS:
        if f in m:
            m[f] = _as_list(m[f])
    if isinstance(m.get("school"), str):
        m["school"] = {"name": m["school"]} if m["school"].strip() else {}
    if "medicines" in m:
        meds = m["medicines"]
        if isinstance(meds, (str, dict)):
            meds = [meds]
        fixed = []
        for d in meds or []:
            if isinstance(d, str):
                d = {"name": d}
            if isinstance(d, dict) and d.get("name"):
                d = dict(d)
                d["times"] = _as_list(d.get("times"))
                fixed.append(d)
        m["medicines"] = fixed
    _check_age(m)
    return m


def _check_age(m: dict) -> None:
    """나이는 숫자로 맞춘다('9', '9세' → 9). 알 수 없으면 지어내지 않고 되묻는다."""
    age = m.get("age")
    if age is None or isinstance(age, bool) or (isinstance(age, str) and not age.strip()):
        m.pop("age", None)  # 비어 있으면 모르는 나이로 둔다(지어내지 않음)
        return
    if isinstance(age, (int, float)):
        n = int(age)
    else:
        digits = "".join(ch for ch in str(age) if ch.isdigit())
        if not digits:
            raise ValueError(f"{m.get('name', '구성원')}의 나이를 숫자로 알려 주세요. 예) 10")
        n = int(digits)
    if not 0 <= n <= 120:
        raise ValueError(f"{m.get('name', '구성원')}의 나이({age})를 다시 확인해 주세요.")
    m["age"] = n


def labels(members: list[dict]) -> str:
    """'아들, 딸' — 같은 호칭이 둘 이상이면 나이를 붙여 '아들(9세), 아들(24세)'처럼 구분한다."""
    names = [m.get("name", "") for m in members]
    out = []
    for m in members:
        n = m.get("name", "")
        out.append(f"{n}({m['age']}세)" if names.count(n) > 1 and m.get("age") is not None else n)
    return ", ".join(out)


def find_member(fam: dict, name: str | None) -> list[dict]:
    name = str(name or "").strip()
    if not name:
        return fam["members"]
    hit = [m for m in fam["members"] if m.get("name") == name]
    if not hit:
        names = labels(fam["members"])
        raise ValueError(f"'{name}'{josa(name, '이라는/라는')} 가족 구성원이 없어요. 지금 가족: {names}")
    return hit
