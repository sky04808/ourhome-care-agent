"""알레르기 판정 규칙.

- 학교 급식: NEIS 메뉴 옆 번호(1~19)를 그대로 대조한다(확정 판정).
- 유치원·어린이집: 붙여넣은 메뉴 이름을 재료 사전과 대조한다(가능성 안내).
"""
from __future__ import annotations

import json
import re
from functools import lru_cache

from .. import config

# 식품 등의 표시기준 알레르기 유발물질 번호(학교 급식 표기)
NEIS_ALLERGENS = {
    1: "난류", 2: "우유", 3: "메밀", 4: "땅콩", 5: "대두", 6: "밀", 7: "고등어", 8: "게",
    9: "새우", 10: "돼지고기", 11: "복숭아", 12: "토마토", 13: "아황산류", 14: "호두",
    15: "닭고기", 16: "쇠고기", 17: "오징어", 18: "조개류", 19: "잣",
}

# 보호자가 말하는 이름 → 표준 이름
ALIASES = {
    "달걀": "난류", "계란": "난류", "알": "난류", "난류": "난류",
    "우유": "우유", "유제품": "우유", "메밀": "메밀", "땅콩": "땅콩", "피넛": "땅콩",
    "대두": "대두", "콩": "대두", "밀": "밀", "밀가루": "밀", "고등어": "고등어",
    "게": "게", "꽃게": "게", "새우": "새우", "돼지고기": "돼지고기", "돼지": "돼지고기",
    "복숭아": "복숭아", "토마토": "토마토", "아황산류": "아황산류", "아황산": "아황산류",
    "호두": "호두", "닭고기": "닭고기", "닭": "닭고기", "쇠고기": "쇠고기", "소고기": "쇠고기",
    "오징어": "오징어", "조개류": "조개류", "조개": "조개류", "굴": "조개류", "전복": "조개류",
    "홍합": "조개류", "잣": "잣",
}
NAME_TO_CODE = {v: k for k, v in NEIS_ALLERGENS.items()}


# 여러 표시 대상을 묶어 부르는 말
GROUPS = {"견과류": ["땅콩", "호두", "잣"], "견과": ["땅콩", "호두", "잣"], "갑각류": ["게", "새우"]}
_NOISE = re.compile(r"\s+|알레르기|알러지|알르레기")


def _clean(name: str) -> str:
    """'땅콩 알레르기', ' 땅콩 ' → '땅콩'"""
    return _NOISE.sub("", name or "")


def normalize(name: str) -> str | None:
    return ALIASES.get(_clean(name))


def split_known(allergies: list[str]) -> tuple[list[str], list[str]]:
    """(표시 대상 19종으로 확인할 수 있는 표준 이름, 확인할 수 없는 말).
    '키위'처럼 표시 대상이 아닌 알레르기를 조용히 버리면 '해당 메뉴 없음'으로 잘못 안심시키게 된다."""
    known: list[str] = []
    unknown: list[str] = []
    for a in allergies:
        c = _clean(a)
        names = GROUPS.get(c) or ([ALIASES[c]] if c in ALIASES else [])
        if names:
            known += [n for n in names if n not in known]
        elif c:
            unknown.append(a.strip())
    return known, unknown


_NUMS = re.compile(r"\(([\d.\s]+)\)")
_TAGS = re.compile(r"<[^>]+>")


def parse_neis_dishes(ddish_nm: str) -> list[dict]:
    """'쌀밥<br/>땅콩조림 (4.5.6.)<br/>…' → [{'name': '땅콩조림', 'codes': [4, 5, 6]}, …]"""
    out = []
    for raw in re.split(r"<br\s*/?>", ddish_nm or ""):
        raw = _TAGS.sub("", raw).strip()
        if not raw:
            continue
        codes: list[int] = []
        for grp in _NUMS.findall(raw):
            codes += [int(x) for x in grp.replace(" ", "").split(".") if x.isdigit()]
        name = re.sub(r"\(\s*\)", "", _NUMS.sub("", raw).replace("*", "")).strip()  # 빈 괄호 '()' 도 지운다
        out.append({"name": name, "codes": sorted(set(c for c in codes if c in NEIS_ALLERGENS))})
    return out


def school_meal_hits(dishes: list[dict], allergies: list[str]) -> list[dict]:
    """번호가 겹치는 메뉴만 돌려준다(확정)."""
    wanted = {NAME_TO_CODE[n] for n in split_known(allergies)[0] if n in NAME_TO_CODE}
    hits = []
    for d in dishes:
        common = sorted(wanted & set(d["codes"]))
        if common:
            hits.append({"dish": d["name"], "allergens": [f"{NEIS_ALLERGENS[c]}({c}번)" for c in common]})
    return hits


@lru_cache(maxsize=1)
def ingredient_dictionary() -> dict:
    return json.loads((config.DATA_DIR / "allergen_dictionary.json").read_text(encoding="utf-8"))


def pasted_menu_hits(menu_text: str, allergies: list[str]) -> tuple[list[dict], list[str]]:
    """붙여넣은 식단에서 알레르기 재료가 들어갈 수 있는 메뉴를 찾는다.

    돌려주는 값: (가능성 있는 메뉴, 해당 없음 메뉴)
    """
    dic = ingredient_dictionary()
    items = [m.strip() for m in re.split(r"[,\n/·、]+", menu_text) if m.strip()]
    wanted = split_known(allergies)[0]
    hits, clear = [], []
    for item in items:
        found = []
        for allergen in wanted:
            entry = dic.get(allergen, {})
            exclude = entry.get("exclude", [])
            probe = item
            for ex in exclude:
                probe = probe.replace(ex, "")
            if any(k in probe for k in entry.get("keywords", [])):
                found.append(allergen)
        if found:
            hits.append({"dish": item, "allergens": found})
        else:
            clear.append(item)
    return hits, clear
