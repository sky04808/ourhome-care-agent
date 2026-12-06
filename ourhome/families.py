"""가족 프로필.

심사용 테스트 가족은 읽기 전용 원본이다. 대화 중 수정(예: '아들 알레르기에 우유 추가')은
에이전트가 수정된 members 를 도구에 넘기는 방식으로 그 대화에만 적용된다.
그래서 여러 사람이 동시에 써도 서로의 결과가 바뀌지 않는다.
"""
from __future__ import annotations

import copy
import json
import re
from functools import lru_cache

from . import config, regions
from .korean import josa


@lru_cache(maxsize=1)
def _fixtures() -> dict:
    data = json.loads((config.DATA_DIR / "test_families.json").read_text(encoding="utf-8"))
    return {k: v for k, v in data.items() if not k.startswith("_")}


def test_family(family_id: int | str) -> dict:
    digits = re.findall(r"\d+", str(family_id))  # '테스트 가족 3', '3번'으로 넘겨도 3번
    fam = _fixtures().get(digits[0] if digits else str(family_id))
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
        # 테스트 가족을 불러온 채 일부만 고쳐 넘기면 원본 위에 덮어쓴다(학교 코드·복용 약이 사라지지 않게)
        fam["members"] = _merge_members(fam["members"], members) if family_id else copy.deepcopy(members)
    if region:
        old = fam.get("region", {})
        if not (old and _same_place(old, region)):
            moved = any(region.get(k) and region.get(k) != old.get(k) for k in ("ctpv", "sgg", "address"))
            # 다른 동네를 말하면 테스트 가족의 측정소·격자 값을 버리고 새로 찾는다
            fam["region"] = dict(region) if moved else {**old, **region}
        # 같은 곳을 다시 말한 것이면('서울 강남구', '서울') 확인된 원본 값(측정소·특보 구역)을 그대로 쓴다
    if fam.get("region"):
        fam["region"] = regions.complete(fam["region"])
    if household is not None:
        fam["household"] = _as_list(household)
    if not fam.get("members"):
        raise ValueError("가족 구성원 정보가 없어요. 테스트 가족 번호나 구성원 정보를 알려 주세요.")
    fam["members"] = [_normalize_member(m, i) for i, m in enumerate(fam["members"], 1)]
    fam["household"] = _as_list(fam.get("household"))
    return fam


def _same_place(old: dict, region: dict) -> bool:
    try:
        new = regions.complete(dict(region))
    except (regions.RegionError, ValueError):
        return False
    return bool(new.get("ctpv") and new.get("ctpv") == old.get("ctpv") and new.get("sgg") in (None, "", old.get("sgg")))


def _merge_members(base: list[dict], given) -> list[dict]:
    """같은 호칭은 원본 위에 말한 값만 덮어쓰고, 말하지 않은 값과 사람은 그대로 둔다. 새 호칭은 더한다."""
    out = copy.deepcopy(base)
    names = [m.get("name") for m in out]
    for g in given:
        g = _maybe_json(g)
        g = _rename(g, MEMBER_KEYS) if isinstance(g, dict) else {"name": str(g)}
        name = str(g.get("name") or "").strip()
        if names.count(name) != 1:
            out.append(g)
            continue
        old = out[names.index(name)]
        for k, v in g.items():
            if v is None or k == "name" or k not in MEMBER_KEYS:
                continue
            old_school = old.get("school") if isinstance(old.get("school"), dict) else {}
            if k == "school" and old_school.get("code"):
                new_name = v.get("name") if isinstance(v, dict) else v
                if not new_name or str(new_name) in (old_school.get("name") or ""):
                    continue  # 같은 학교면 확인된 학교 코드를 지킨다
            if k == "medicines" and isinstance(v, list):
                times = {d.get("name"): d.get("times") for d in old.get("medicines") or [] if isinstance(d, dict)}
                v = [({"name": d} if isinstance(d, str) else dict(d)) for d in v if isinstance(d, (str, dict))]
                for d in v:  # 복용 시간을 말하지 않았으면 원본 시간을 쓴다
                    if not d.get("times") and times.get(d.get("name")):
                        d["times"] = times[d["name"]]
            old[k] = v
    return out


LIST_FIELDS = ("allergies", "conditions", "household")
_NONE_WORDS = {"없음", "없어요", "없다", "없습니다", "해당없음", "none", "no", "n/a", "na", "null", "nil", "-", "x"}


def _is_none_word(v) -> bool:
    return re.sub(r"\s+", "", str(v)).lower() in _NONE_WORDS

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
        out = [v.strip() for v in value.replace("·", ",").split(",") if v.strip()]
    else:
        if not isinstance(value, (list, tuple, set)):
            value = [value]
        out = [str(v).strip() for v in value if v is not None and str(v).strip()]
    return [v for v in out if not _is_none_word(v)]  # '없음'을 알레르기 이름으로 읽지 않는다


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
            if isinstance(d, dict) and d.get("name") and not _is_none_word(d["name"]):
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
        n = int(digits) // 12 if "개월" in str(age) else int(digits)  # '9개월' → 0세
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
    if not name or name in ("가족", "가족 모두", "가족모두", "모두", "전원", "온 가족"):
        return fam["members"]
    if "·" in name or "," in name:  # '아들·딸'처럼 여럿을 묶어 부른 경우(도구 결과의 who 를 그대로 다시 넘김)
        out: list[dict] = []
        for part in re.split(r"[·,]", name):
            if part.strip():
                out += [m for m in find_member(fam, part) if m not in out]
        return out
    hit = [m for m in fam["members"] if m.get("name") == name]
    if not hit:  # 같은 호칭이 둘일 때 안내한 '아들(9세)', 또는 '9살 아들'
        ages = re.findall(r"(\d+)\s*(?:세|살)", name)
        bare = re.sub(r"\(?\s*\d+\s*(?:세|살)\s*\)?", "", name).strip()
        hit = [m for m in fam["members"] if m.get("name") == bare and (not ages or m.get("age") == int(ages[0]))]
    if not hit:
        names = labels(fam["members"])
        raise ValueError(f"'{name}'{josa(name, '이라는/라는')} 가족 구성원이 없어요. 지금 가족: {names}")
    return hit
