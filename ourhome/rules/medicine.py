"""약 확인 규칙. 진단·용량 판단은 하지 않고, 공공데이터에 있는 주의 정보만 짝지어 보여 준다."""
from __future__ import annotations

import json
import re
from functools import lru_cache

from .. import config
from ..korean import josa

# 허가정보·DUR 응답에서 성분이 들어 있을 수 있는 항목들(기관 버전에 따라 이름이 다름)
INGREDIENT_FIELDS = ("MAIN_ITEM_INGR", "ITEM_INGR_NAME", "MAIN_INGR", "INGR_NAME", "INGR_KOR_NAME")
SALT_SUFFIXES = ("염산염", "말레산염", "황산염", "나트륨", "칼륨", "수화물", "무수물", "베실산염", "칼슘")
# 허가정보 08 버전은 성분을 영어로 준다(2026-12-01 확인: "Tramadol Hydrochloride")
EN_SALT_SUFFIXES = ("hydrochloride", "hcl", "maleate", "citrate", "sulfate", "sodium", "potassium", "hydrate",
                    "besylate", "besilate", "calcium", "bitartrate", "tartrate", "mesylate", "phosphate", "acetate",
                    "hydrobromide", "fumarate", "succinate")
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


def _strip_suffixes(name: str, suffixes: tuple[str, ...]) -> str:
    changed = True
    while changed:  # '칼슘수화물'처럼 여러 개가 붙어 있어도 모두 뗀다
        changed = False
        for s in suffixes:
            if name.endswith(s) and len(name) > len(s):
                name, changed = name[: -len(s)], True
    return name


def base_name(ingredient: str) -> str:
    name = _strip_suffixes(ingredient.replace(" ", ""), SALT_SUFFIXES)
    if name.isascii():
        name = name.lower()
        for p in EN_PREFIXES:
            if name.startswith(p) and len(name) > len(p):
                name = name[len(p):]
        name = _strip_suffixes(name, EN_SALT_SUFFIXES)
    return name


# 허가정보 08 버전의 영어 성분명을 화면에 한글로 보여 주기 위한 표(자주 쓰는 일반약·처방약 성분)
KO_INGREDIENTS = {
    "acetaminophen": "아세트아미노펜", "ibuprofen": "이부프로펜", "dexibuprofen": "덱시부프로펜",
    "naproxen": "나프록센", "aspirin": "아스피린", "loxoprofen": "록소프로펜", "aceclofenac": "아세클로페낙",
    "celecoxib": "세레콕시브", "tramadol": "트라마돌", "caffeine": "카페인",
    "chlorpheniramine": "클로르페니라민", "dexchlorpheniramine": "덱스클로르페니라민",
    "diphenhydramine": "디펜히드라민", "cetirizine": "세티리진", "levocetirizine": "레보세티리진",
    "loratadine": "로라타딘", "fexofenadine": "펙소페나딘", "phenylephrine": "페닐레프린",
    "pseudoephedrine": "슈도에페드린", "methylephedrine": "메틸에페드린", "guaifenesin": "구아이페네신",
    "dextromethorphan": "덱스트로메토르판", "pentoxyverine": "펜톡시베린", "noscapine": "노스카핀",
    "codeine": "코데인", "dihydrocodeine": "디히드로코데인", "ambroxol": "암브록솔", "bromhexine": "브롬헥신",
    "acetylcysteine": "아세틸시스테인", "famotidine": "파모티딘", "omeprazole": "오메프라졸",
    "esomeprazole": "에스오메프라졸", "amlodipine": "암로디핀", "metformin": "메트포르민",
    "atorvastatin": "아토르바스타틴", "rosuvastatin": "로수바스타틴", "simvastatin": "심바스타틴",
    "losartan": "로사르탄", "valsartan": "발사르탄", "warfarin": "와파린", "clopidogrel": "클로피도그렐",
    "levothyroxine": "레보티록신", "prednisolone": "프레드니솔론", "zolpidem": "졸피뎀",
    "alprazolam": "알프라졸람", "diazepam": "디아제팜",
}


# 영어로 부르는 상비약 상표 → 국내 허가 제품명 앞부분(허가정보 검색어). 판정이 아니라 이름 바꾸기만 한다
EN_BRANDS = {
    "tylenol": "타이레놀", "advil": "애드빌", "aspirin": "아스피린", "zyrtec": "지르텍", "claritin": "클라리틴",
    "allegra": "알레그라", "gaviscon": "개비스콘", "dulcolax": "둘코락스", "smecta": "스멕타", "theraflu": "테라플루",
    "actifed": "액티피드", "buscopan": "부스코판", "fucidin": "후시딘", "madecassol": "마데카솔", "bactroban": "박트로반",
    "voltaren": "볼타렌", "ketotop": "케토톱", "tantum": "탄툼", "panadol": "파나돌", "strepsils": "스트렙실",
    "fexofenadine": "펙소페나딘", "cetirizine": "세티리진", "loratadine": "로라타딘", "loperamide": "로페라미드",
    "naproxen": "나프록센", "dexibuprofen": "덱시부프로펜", "bisacodyl": "비사코딜", "simethicone": "시메티콘",
    "paracetamol": "아세트아미노펜", "diphenhydramine": "디펜히드라민",
}


_HANGUL = re.compile(r"[가-힣]")
_LATIN = re.compile(r"[A-Za-z]")


def _en_tokens(text: str) -> list[str]:
    """영어 이름 비교용 낱말: 소문자, 글자·숫자만('Tylenol Tablet 500mg' → ['tylenol', 'tablet', '500mg'])."""
    return [t for t in re.split(r"[^a-z0-9]+", (text or "").lower()) if t]


@lru_cache(maxsize=1)
def _name_index() -> dict[tuple[str, ...], list[str]]:
    """허가 품목 영어 이름의 앞 낱말들 → 한글 제품명들. data/drug_names.json 이 없으면 빈 표."""
    path = config.DATA_DIR / "drug_names.json"
    try:
        items = json.loads(path.read_text(encoding="utf-8")).get("items", [])
    except (OSError, ValueError):
        return {}
    index: dict[tuple[str, ...], list[str]] = {}
    for ko, en, *_ in items:
        toks = _en_tokens(en)
        for j in range(1, len(toks) + 1):
            index.setdefault(tuple(toks[:j]), []).append(ko)
    return index


@lru_cache(maxsize=1)
def _en_of() -> dict[str, str]:
    path = config.DATA_DIR / "drug_names.json"
    try:
        return {ko: en for ko, en, *_ in json.loads(path.read_text(encoding="utf-8")).get("items", [])}
    except (OSError, ValueError):
        return {}


def _common_prefix(names: list[str]) -> str:
    # '1. 포비딘…, 2. 포비딘…'처럼 번호로 시작하는 이름은 번호를 떼고 비교한다
    names = [re.sub(r"^\s*\d+\.\s*", "", n) for n in names]
    first, last = min(names), max(names)
    i = 0
    while i < min(len(first), len(last)) and first[i] == last[i]:
        i += 1
    return re.sub(r"[(\-\s.,]+$", "", first[:i])


def _english_lookup(name: str) -> tuple[str | None, list[str]]:
    """(한 제품이면 그 이름, 여럿이면 공통 상표명 또는 None, 후보 제품들)."""
    n = (name or "").strip()
    if not n or _HANGUL.search(n) or not _LATIN.search(n):
        return None, []
    toks = _en_tokens(n)
    index = _name_index()
    en_of = _en_of()
    for j in range(len(toks), 0, -1):
        cands = index.get(tuple(toks[:j]))
        if not cands:
            continue
        rest = toks[j:]
        narrowed = [c for c in cands if all(r in "".join(_en_tokens(en_of.get(c, ""))) for r in rest)] or cands
        exact = [c for c in narrowed if _en_tokens(en_of.get(c, "")) == toks]
        uniq = sorted(set(exact or narrowed))
        if len(uniq) == 1:
            return uniq[0], uniq
        prefix = _common_prefix(uniq)
        # 공통 상표명이 없으면(예: 'Ibuprofen', 'New') 하나를 짐작하지 않고 후보를 보여 주며 되묻는다
        return (prefix if len(_HANGUL.findall(prefix)) >= 2 else None), uniq
    for key in ("".join(toks), toks[0] if toks else ""):
        hit = EN_BRANDS.get(key) or KO_INGREDIENTS.get(key)
        if hit:
            return hit, []
    return None, []


def korean_name(name: str) -> str | None:
    """영어로 쓴 약 이름을 한글 검색어로. 'Tylenol Tablet 500mg' → '타이레놀정500밀리그람', 'Tylenol' → '타이레놀'.

    식약처 허가정보의 영어 제품명(ITEM_ENG_NAME) 표로 찾고, 표에 없으면 자주 쓰는 상표·성분 표를 쓴다.
    한 제품으로 정해지지 않으면 공통된 앞부분(상표)만 돌려주고, 그것도 없으면 None.
    """
    return _english_lookup(name)[0]


def english_candidates(name: str, limit: int = 5) -> list[str]:
    """영어 이름에 맞는 허가 제품이 여럿이라 하나로 못 정할 때 되물을 후보."""
    return _english_lookup(name)[1][:limit]


@lru_cache(maxsize=1)
def _ko_names() -> dict[str, str]:
    """띄어쓰기를 뺀 한글 제품명 → 제품명."""
    return {re.sub(r"\s+", "", ko): ko for ko in _en_of()}


@lru_cache(maxsize=1)
def _en_exact() -> dict[tuple[str, ...], list[str]]:
    out: dict[tuple[str, ...], list[str]] = {}
    for ko, en in _en_of().items():
        if en:
            out.setdefault(tuple(_en_tokens(en)), []).append(ko)
    return out


def _exact_spans(n: str) -> list[str]:
    """섞어 쓴 이름 안에 허가 제품명(한글) 또는 영어 제품명이 통째로 들어 있으면 그 제품. 표 안에서만 찾는다."""
    toks = n.split()
    ko_names, en_exact = _ko_names(), _en_exact()
    hits: list[tuple[int, int, str]] = []
    for i in range(len(toks)):
        for j in range(len(toks), i, -1):
            span = " ".join(toks[i:j])
            ko = ko_names.get(re.sub(r"\s+", "", span))
            if ko:
                hits.append((0, -(j - i), ko))
                break
            en = en_exact.get(tuple(_en_tokens(re.sub(r"^[(\[]+|[)\]]+$", "", span))))
            if en and len(set(en)) == 1 and _LATIN.search(span) and not _HANGUL.search(span):
                hits.append((1, -(j - i), en[0]))
                break
    # 한글 제품명이 통째로 들어 있으면 그것이 먼저(영어 이름 일부가 다른 제품의 영어 이름과 같을 수 있다)
    return [ko for _, _, ko in sorted(hits)]


_EN_PAREN = re.compile(r"\(([^()]*[A-Za-z][^()]*)\)")


def mixed_parts(name: str) -> list[str]:
    """한글과 영어를 섞어 쓴 이름에서 한글 부분, 영어 부분을 따로 찾는다.
    '가두에정5/20밀리그램 (Gadue Tab. 5/20mg)' → ['가두에정5/20밀리그램', (영어 부분으로 찾은 이름)]"""
    n = (name or "").strip()
    if not (_HANGUL.search(n) and _LATIN.search(n)):
        return []
    out: list[str] = _exact_spans(n)
    # 1) 띄어쓰기로 나눠 한글이 든 낱말과 아닌 낱말로
    ko_toks, en_toks = [], []
    for t in n.split():
        (ko_toks if _HANGUL.search(t) else en_toks).append(t)
    ko = " ".join(ko_toks).strip()
    en = re.sub(r"^[(\[]+|[)\]]+$", "", " ".join(en_toks)).strip()
    if ko and en and _LATIN.search(en):
        out.append(ko)
        hit = korean_name(en)
        if hit:
            out.append(hit)
    # 2) '타이레놀(Tylenol)'처럼 붙여 쓴 경우: 영어가 든 괄호를 떼고, 괄호 속 영어로도
    bare = _EN_PAREN.sub("", n).strip()
    if bare != n and _HANGUL.search(bare):
        out.append(bare)
    for inner in _EN_PAREN.findall(n):
        hit = korean_name(inner)
        if hit:
            out.append(hit)
    # 3) 'Tylenol(타이레놀)'처럼 영어 이름 뒤 괄호에 한글: 괄호 속 한글, 괄호 밖 영어로 각각
    outside = re.sub(r"\([^()]*\)", "", n).strip()
    if outside and not _HANGUL.search(outside):
        out += [x.strip() for x in re.findall(r"\(([^()]*[가-힣][^()]*)\)", n)]
        hit = korean_name(outside)
        if hit:
            out.append(hit)
    return list(dict.fromkeys(x for x in out if x and x != n))


def topic_particle(word: str) -> str:
    """'클로르페니라민은', '카페인은' / '코데인은'처럼 받침에 맞는 은·는."""
    return word + josa(word, "은/는")


@lru_cache(maxsize=1)
def _dur_ingredients() -> dict[str, str]:
    """DUR 목록에서 모은 영어 성분(기본형) → 한글 성분. data/dur_ingredients.json 이 없으면 빈 표."""
    try:
        data = json.loads((config.DATA_DIR / "dur_ingredients.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return {base_name(k): v for k, v in (data.get("map") or {}).items() if k and v}


def korean_ingredient(ingredient: str) -> str | None:
    """허가정보의 영어 성분('Pseudoephedrine Hydrochloride') → 한글 성분('슈도에페드린'). 한글이면 그대로."""
    if not ingredient:
        return None
    if not ingredient.isascii():
        return ingredient
    key = base_name(ingredient)
    return KO_INGREDIENTS.get(key) or _dur_ingredients().get(key)


def display_name(ingredient: str) -> str:
    """화면용 성분 이름: 한글 이름을 알면 한글, 모르면 받은 그대로."""
    return korean_ingredient(ingredient) or ingredient


def product_key(item_name: str) -> str:
    """DUR 검색용 제품명: 허가 제품명 끝의 괄호(성분·수출명)를 뗀다.
    '노바스크정5밀리그람(암로디핀베실산염)' → '노바스크정5밀리그람'. DUR 은 제품명 일부로도 찾는다."""
    short = re.sub(r"\s*\(.*\)\s*$", "", item_name or "").strip()
    return short or (item_name or "").strip()


def ingredients_of(rows: list[dict]) -> list[str]:
    for row in rows:
        for f in INGREDIENT_FIELDS:
            if row.get(f):
                return list(dict.fromkeys(split_ingredients(row[f])))  # 같은 성분이 두 번 나오면 한 번만
    return []


def normalize_drug_name(name: str) -> str:
    """제품명 비교용: 공백·괄호 속 성분을 빼고 '밀리그람/mg' 표기를 '밀리그램'으로 맞춘다.
    (2026-12-01 실제 확인: 허가정보에는 '노바스크정5밀리그람'처럼 '밀리그람'으로 등록된 약이 많다)"""
    n = re.sub(r"\([^()]*\)", "", name or "").replace(" ", "")
    n = n.replace("밀리그람", "밀리그램").replace("마이크로그람", "마이크로그램")
    n = re.sub(r"(?i)(?<=\d)mg", "밀리그램", n)
    return n


def search_variants(name: str) -> list[str]:
    """허가정보 검색어 후보: 그대로 → 밀리그램/밀리그람 바꾼 것 → 용량 앞 제품명(예: 노바스크정)."""
    ko, cands = _english_lookup(name)
    if ko is None and len(cands) > 1:  # 영어 이름에 맞는 제품이 여럿: 아무거나 짚지 않는다(도구가 후보로 되묻는다)
        return []
    out = [name.strip()]
    if ko:  # 영어 이름은 한글 제품명으로 먼저 찾는다
        out.insert(0, ko)
        if cands and ko not in cands:  # 상표명('리드')만 알 때: 검색 결과가 100건을 넘어 잘리면 그 상표 제품의 전체 이름으로
            out.insert(1, cands[0])
    out += mixed_parts(name)  # '타이레놀 ER'·'Tylenol(타이레놀)'처럼 섞어 쓴 이름
    if "밀리그램" in name:
        out.append(name.replace("밀리그램", "밀리그람"))
    elif "밀리그람" in name:
        out.append(name.replace("밀리그람", "밀리그램"))
    if " " in name.strip():  # '어린이 타이레놀 현탁액' → '어린이타이레놀현탁액'
        out.append(re.sub(r"\s+", "", name))
    stem = re.match(r"^\D+", name.strip())
    if stem and stem.group(0) != name.strip() and len(stem.group(0)) >= 2:
        out.append(stem.group(0))
    return list(dict.fromkeys(out))


def best_match(rows: list[dict], name: str, field: str = "ITEM_NAME") -> dict | None:
    """이름이 가장 잘 맞는 품목 하나(정확히 같음 > 앞부분 같음 > 포함). 순서를 고정해 결과를 재현한다."""
    key = normalize_drug_name(name)
    if not key:  # 빈 이름은 어떤 약과도 '포함' 관계가 되어 엉뚱한 약을 고르게 된다
        return None
    def norm(r):
        return normalize_drug_name(r.get(field) or r.get(field.lower()) or r.get("itemName") or "")
    raw = (name or "").replace(" ", "")

    def same_raw(r):  # 괄호까지 글자 그대로 같은 품목이 먼저('(1:80,000)'과 '(1:100,000)', '(수출용)' 구분)
        return 0 if (r.get(field) or r.get(field.lower()) or r.get("itemName") or "").replace(" ", "") == raw else 1
    ranked = sorted(rows, key=lambda r: (
        0 if norm(r) == key else 1 if norm(r).startswith(key) else 2 if key in norm(r) else 3,
        same_raw(r), len(norm(r)), norm(r)))
    if not ranked or key not in norm(ranked[0]):
        return None
    if len(rows) >= 100 and not norm(ranked[0]).startswith(key):
        # 식약처는 한 번에 100건까지만 준다. 꽉 찬 결과에서 이름 '중간'에만 든 품목은 엉뚱한 약일 수 있어
        # ('리드' → '가네리드정') 고르지 않고 다음 검색어로 넘어간다(2026-12-02 전체 점검)
        return None
    return ranked[0]


_AGE_RULE = re.compile(r"(\d+)(세|개월)(미만|이하|이상|초과)")
AGE_TEXT_FIELDS = ("AGE_BASE", "PROHBT_CONTENT", "REMARK")


def age_rule_text(row: dict) -> str:
    """DUR 특정연령대금기 행에서 나이 기준 글('12세 미만')을 찾는다. 항목 이름이 달라도 찾도록 내용 글까지 본다."""
    for f in AGE_TEXT_FIELDS:
        v = re.sub(r"\s+", "", str(row.get(f) or ""))
        if _AGE_RULE.search(v):
            return " ".join(m.group(0) for m in _AGE_RULE.finditer(v))
    return ""


def age_rule_applies(rule: str, age: int | None) -> bool | None:
    """나이 기준('12세 미만', '6개월 이상 12세 미만')에 만 나이 age 가 드는지.

    True: 확실히 든다 / False: 확실히 들지 않는다 / None: 기준을 못 읽었거나 만 나이만으로는 알 수 없다(단정하지 않음).
    """
    conds = _AGE_RULE.findall(re.sub(r"\s+", "", rule or ""))
    if not conds or age is None:
        return None
    lo, hi = age * 12, age * 12 + 11  # 만 나이 → 개월 범위
    result: bool | None = True
    for n, unit, cmp_ in conds:
        lim = int(n) * (12 if unit == "세" else 1)
        test = {"미만": lambda x: x < lim, "이하": lambda x: x <= lim if unit == "개월" else x < lim + 12,
                "이상": lambda x: x >= lim, "초과": lambda x: x > lim if unit == "개월" else x >= lim + 12}[cmp_]
        a, b = test(lo), test(hi)
        if not a and not b:
            return False
        if a != b:
            result = None
    return result


def overlapping(a: list[str], b: list[str]) -> list[str]:
    bb = {base_name(x) for x in b}
    return sorted({x for x in a if base_name(x) in bb})


def short(text: str, limit: int = 120) -> str:
    text = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", text or "")).strip()
    return text if len(text) <= limit else text[: limit - 1] + "…"
