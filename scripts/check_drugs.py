"""허가 의약품 전체로 '약 이름 찾기'를 점검한다(data/drug_names.json 필요, API 는 부르지 않음).

    python -m scripts.check_drugs

품목마다 다음 이름으로 물었을 때 그 약(또는 같은 상표의 약)을 찾는지 본다.
  1) 한글 제품명 그대로
  2) 영어 제품명 그대로(허가정보 ITEM_ENG_NAME)
  3) 영어 상표만(영어 이름 첫 낱말, 예: 'Tylenol')
  4) 한글과 영어를 섞어서('타이레놀정500밀리그람 (Tylenol Tablet 500mg)', 'Tylenol 타이레놀정500밀리그람')
식약처 검색은 '이름에 검색어가 들어 있으면 찾음'으로 흉내 낸다. 결과는 drug_check_report.json.
"""
from __future__ import annotations

import collections
import json
import re
import time

from ourhome import config
from ourhome.rules import medicine

REPORT = config.ROOT / "drug_check_report.json"


class FakeSearch:
    """식약처 허가정보 이름 검색 흉내(이름에 검색어가 들어 있으면 찾음)."""

    def __init__(self, names: list[str]):
        self.names = names
        self.exact = set(names)
        self._memo: dict[str, list[dict]] = {}

    def __call__(self, q: str) -> list[dict]:
        q = q.strip()
        if q in self.exact and q not in self._memo:  # 정확히 같은 이름은 그 품목이 1순위라 훑지 않아도 된다
            return [{"ITEM_NAME": q}]
        if q not in self._memo:
            self._memo[q] = [{"ITEM_NAME": n} for n in self.names if q and q in n]
        return self._memo[q]


def resolve(search: FakeSearch, name: str) -> str | None:
    """도구의 _permit 과 같은 순서로 찾는다."""
    for q in medicine.search_variants(name):
        hit = medicine.best_match(search(q), q, "ITEM_NAME")
        if hit:
            return hit["ITEM_NAME"]
    return None


def audit(items: list[list], limit: int | None = None) -> dict:
    names = [it[0] for it in items]
    search = FakeSearch(names)
    en_count = collections.Counter(medicine._en_tokens(it[1]).__str__() for it in items if it[1])
    counts: collections.Counter = collections.Counter()
    problems: dict[str, list] = collections.defaultdict(list)

    def judge(kind: str, ko: str, asked: str, got: str | None, brand: str | None = None) -> None:
        if got == ko:
            counts[f"{kind}: 그 약"] += 1
        elif got and brand and got.startswith(brand):
            counts[f"{kind}: 같은 상표의 다른 약"] += 1
        elif got:
            counts[f"{kind}: 다른 약"] += 1
            problems[f"{kind}: 다른 약을 찾음"].append(f"{asked} → {got} (원래 {ko})")
        elif medicine.english_candidates(asked):
            counts[f"{kind}: 제품이 여럿이라 후보를 보여 주고 되물음(정상)"] += 1
        else:
            counts[f"{kind}: 못 찾음(되물음)"] += 1
            problems[f"{kind}: 못 찾음"].append(f"{asked} (원래 {ko})")

    for i, (ko, en, *_rest) in enumerate(items[:limit] if limit else items, 1):
        counts["품목"] += 1
        judge("한글", ko, ko, resolve(search, ko))
        if not en or not medicine._LATIN.search(en):
            counts["영어 이름 없음"] += 1
            continue
        same_en = en_count[medicine._en_tokens(en).__str__()] > 1
        got = resolve(search, en)
        if same_en and got != ko:  # 영어 이름이 같은 품목이 여럿이면 그중 하나면 맞다
            counts["영어: 같은 영어 이름의 다른 품목(정상)"] += 1
        else:
            judge("영어", ko, en, got)
        brand_en = en.split()[0]
        if re.fullmatch(r"[A-Za-z][A-Za-z\-]{2,}", brand_en):  # '10%', '0.9%' 같은 숫자는 상표가 아니다
            brand_ko = medicine.korean_name(brand_en)
            judge("영어 상표만", ko, brand_en, resolve(search, brand_en), brand_ko)
        judge("섞어서 ko(en)", ko, f"{ko} ({en})", resolve(search, f"{ko} ({en})"))
        judge("섞어서 en ko", ko, f"{en} {ko}", resolve(search, f"{en} {ko}"))
        if i % 5000 == 0:
            print(f"  {i}개 점검")
    return {"counts": dict(counts), "problems": {k: v for k, v in problems.items()}}


def main() -> None:
    t0 = time.monotonic()
    path = config.DATA_DIR / "drug_names.json"
    if not path.exists():
        print("data/drug_names.json 이 없어요. 먼저 python -m scripts.build_drug_names 를 실행해 주세요.")
        raise SystemExit(1)
    items = json.loads(path.read_text(encoding="utf-8"))["items"]
    print(f"허가 품목 {len(items)}개 점검 중…")
    rep = audit(items)
    for k, v in rep["counts"].items():
        print(f"  {k}: {v}")
    print("\n문제:")
    for k, v in rep["problems"].items():
        print(f"  [{len(v)}건] {k}")
        for line in v[:5]:
            print(f"      - {line}")
    REPORT.write_text(json.dumps(rep, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"\n자세한 목록: {REPORT.name} ({time.monotonic() - t0:.0f}초)")


if __name__ == "__main__":
    main()
