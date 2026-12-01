"""약 확인 규칙. 진단·용량 판단은 하지 않고, 공공데이터에 있는 주의 정보만 짝지어 보여 준다."""
from __future__ import annotations

import re

# 허가정보·DUR 응답에서 성분이 들어 있을 수 있는 항목들(기관 버전에 따라 이름이 다름)
INGREDIENT_FIELDS = ("MAIN_ITEM_INGR", "ITEM_INGR_NAME", "MAIN_INGR", "INGR_NAME", "INGR_KOR_NAME")
SALT_SUFFIXES = ("염산염", "말레산염", "황산염", "나트륨", "칼륨", "수화물", "무수물", "베실산염", "칼슘")
# 허가정보 08 버전은 성분을 영어로 준다(2026-12-01 확인: "Tramadol Hydrochloride")
EN_SALT_SUFFIXES = ("hydrochloride", "hcl", "maleate", "citrate", "sulfate", "sodium", "potassium", "hydrate",
                    "besylate", "calcium", "bitartrate", "tartrate", "mesylate", "phosphate", "acetate")
EN_PREFIXES = ("anhydrous", "dl-", "d-", "l-")


def split_ingredients(text: str) -> list[str]:
    """'[M040702]아세트아미노펜|[M223230]트라마돌염산염' → ['아세트아미노펜', '트라마돌염산염']"""
    if not text:
        return []
    text = re.sub(r"\[[^\]]*\]", "", text)
    parts = re.split(r"[|,/;+]", text)
    out = []
    for p in parts:
        p = re.sub(r"\(.*?\)", "", p).strip()
        if p:
            out.append(p)
    return out


def base_name(ingredient: str) -> str:
    name = ingredient.replace(" ", "")
    for s in SALT_SUFFIXES:
        if name.endswith(s) and len(name) > len(s):
            name = name[: -len(s)]
    if name.isascii():
        name = name.lower()
        for p in EN_PREFIXES:
            if name.startswith(p) and len(name) > len(p):
                name = name[len(p):]
        for s in EN_SALT_SUFFIXES:
            if name.endswith(s) and len(name) > len(s):
                name = name[: -len(s)]
    return name


def ingredients_of(rows: list[dict]) -> list[str]:
    for row in rows:
        for f in INGREDIENT_FIELDS:
            if row.get(f):
                return list(dict.fromkeys(split_ingredients(row[f])))  # 같은 성분이 두 번 나오면 한 번만
    return []


def best_match(rows: list[dict], name: str, field: str = "ITEM_NAME") -> dict | None:
    """이름이 가장 잘 맞는 품목 하나(정확히 같음 > 앞부분 같음 > 포함). 순서를 고정해 결과를 재현한다."""
    key = name.replace(" ", "")
    def norm(r):
        return (r.get(field) or r.get(field.lower()) or r.get("itemName") or "").replace(" ", "")
    ranked = sorted(rows, key=lambda r: (
        0 if norm(r) == key else 1 if norm(r).startswith(key) else 2 if key in norm(r) else 3,
        len(norm(r)), norm(r)))
    if ranked and key in norm(ranked[0]):
        return ranked[0]
    return None


def overlapping(a: list[str], b: list[str]) -> list[str]:
    bb = {base_name(x) for x in b}
    return sorted({x for x in a if base_name(x) in bb})


def short(text: str, limit: int = 120) -> str:
    text = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", text or "")).strip()
    return text if len(text) <= limit else text[: limit - 1] + "…"
