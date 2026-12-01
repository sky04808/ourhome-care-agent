"""허가 의약품 전체로 '약 이름 찾기'를 점검한다(data/drug_names.json 필요).

    python -m scripts.check_drugs              # 전체 35,000여 개, API 는 부르지 않고 검색을 흉내 냄
    python -m scripts.check_drugs --live 400   # 무작위 400개를 실제 식약처 API 로(실제 키 필요, 10~20분)
    python -m scripts.check_drugs --live-chars 20   # 특수문자 종류마다 20개씩(약 600개) 실제 API 로

품목마다 다음 이름으로 물었을 때 그 약(또는 같은 상표의 약)을 찾는지 본다.
  1) 한글 제품명 그대로
  2) 영어 제품명 그대로(허가정보 ITEM_ENG_NAME)
  3) 영어 상표만(영어 이름 첫 낱말, 예: 'Tylenol')
  4) 한글과 영어를 섞어서('타이레놀정500밀리그람 (Tylenol Tablet 500mg)', 'Tylenol 타이레놀정500밀리그람')
전체 점검은 식약처 검색을 '이름에 검색어가 들어 있으면 찾음'으로 흉내 낸다. 결과는 drug_check_report.json.
--live 는 흉내로는 알 수 없는 것(한 번에 100건까지만 주는 제한, 괄호·%·/ 처리, 서버 오류)을 실제로 본다.
결과는 drug_check_live_report.json. 같은 날 다시 돌리면 받아 둔 응답(cache/)을 써서 빠르다.
"""
from __future__ import annotations

import collections
import json
import random
import re
import sys
import time
from collections.abc import Callable

from ourhome import config, tools
from ourhome.client import DataUnavailable
from ourhome.rules import medicine
from ourhome.sources import datagokr

REPORT = config.ROOT / "drug_check_report.json"
LIVE_REPORT = config.ROOT / "drug_check_live_report.json"


class FakeSearch:
    """식약처 허가정보 이름 검색 흉내. 실제처럼 한 번에 100건까지만 주고, '%'는 도구처럼 빼고 보낸다.

    실제 서버가 100건을 어떤 순서로 주는지는 모르므로, 100건을 넘은 검색어(over)를 모아 보고서에 남긴다.
    """

    CAP = 100

    def __init__(self, names: list[str]):
        self.names = names
        self.exact = set(names)
        self._memo: dict[str, list[dict]] = {}
        self.over: dict[str, int] = {}

    def __call__(self, q: str) -> list[dict]:
        q = datagokr._drug_query(q)
        if q not in self._memo:
            rows = [{"ITEM_NAME": n} for n in self.names if q and q in n]
            if len(rows) > self.CAP:
                self.over[q] = len(rows)
            self._memo[q] = rows[: self.CAP]
        return self._memo[q]


class LiveSearch:
    """실제 식약처 허가정보 검색(도구와 같은 함수). 100건이 꽉 찬 검색어는 따로 모은다."""

    def __init__(self):
        self.client = tools.CLIENT_FACTORY(config.today_kst())
        self.full: set[str] = set()

    def __call__(self, q: str) -> list[dict]:
        rows = datagokr.drug_permit(self.client, q.strip())
        if len(rows) >= 100:
            self.full.add(q.strip())
        return rows


def resolve(search: Callable[[str], list[dict]], name: str) -> str | None:
    """도구의 _permit 과 같은 순서로 찾는다(한 검색어가 서버 오류여도 다음 쓰는 법으로)."""
    err = None
    for q in medicine.search_variants(name):
        try:
            hit = medicine.best_match(search(q), q, "ITEM_NAME")
        except DataUnavailable as e:
            err = err or e
            continue
        if hit:
            return hit["ITEM_NAME"]
    if err:
        raise err
    return None


def audit(items: list[list], limit: int | None = None, search: Callable[[str], list[dict]] | None = None,
          only: list[list] | None = None) -> dict:
    """items 는 전체 목록(영어 이름이 같은 품목 세기용), only 를 주면 그 품목들만 점검한다."""
    names = [it[0] for it in items]
    search = search or FakeSearch(names)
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

    todo = only if only is not None else (items[:limit] if limit else items)
    for i, (ko, en, *_rest) in enumerate(todo, 1):
        counts["품목"] += 1
        try:
            _check_one(judge, counts, search, en_count, ko, en)
        except DataUnavailable as e:  # 실제 API 점검에서 서버가 답하지 않은 경우: 멈추지 않고 모은다
            counts["API 오류"] += 1
            problems["API 오류"].append(f"{ko} → {e}")
        if i % 5000 == 0 or (only is not None and i % 50 == 0):
            print(f"  {i}개 점검")
    return {"counts": dict(counts), "problems": {k: v for k, v in problems.items()}}


def _check_one(judge, counts, search, en_count, ko: str, en: str) -> None:
    judge("한글", ko, ko, resolve(search, ko))
    if not en or not medicine._LATIN.search(en):
        counts["영어 이름 없음"] += 1
        return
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


# 한글·영문·숫자·띄어쓰기·괄호·마침표 말고 이름에 나오는 글자(%, /, -, 쉼표, :, ·, →, [, ~, &, μ, ®, ㎍, ① 등)
_PLAIN = re.compile(r"[가-힣A-Za-z0-9\s().]")


def by_special_char(items: list[list], per_char: int) -> list[list]:
    """특수문자 종류마다 그 글자가 든 품목을 per_char 개까지(시드 고정). 실제 서버 오류는 글자 모양에서 나온다."""
    groups: dict[str, list[list]] = collections.defaultdict(list)
    for it in items:
        for ch in set(_PLAIN.sub("", f"{it[0]} {it[1] or ''}")):
            groups[ch].append(it)
    rnd, picked, seen = random.Random(20261202), [], set()
    for ch in sorted(groups):
        group = groups[ch]
        for it in rnd.sample(group, min(per_char, len(group))):
            if it[0] not in seen:
                seen.add(it[0])
                picked.append(it)
    return picked


def main() -> None:
    t0 = time.monotonic()
    path = config.DATA_DIR / "drug_names.json"
    if not path.exists():
        print("data/drug_names.json 이 없어요. 먼저 python -m scripts.build_drug_names 를 실행해 주세요.")
        raise SystemExit(1)
    items = json.loads(path.read_text(encoding="utf-8"))["items"]
    live = int(sys.argv[sys.argv.index("--live") + 1]) if "--live" in sys.argv else 0
    per_char = int(sys.argv[sys.argv.index("--live-chars") + 1]) if "--live-chars" in sys.argv else 0
    report = REPORT
    if live or per_char:
        if per_char:
            sample = by_special_char(items, per_char)
            print(f"이름에 특수문자가 든 약을 글자 종류마다 {per_char}개까지, 모두 {len(sample)}개를 실제 식약처 API 로 점검 중…")
        else:
            sample = random.Random(20261202).sample(items, min(live, len(items)))
            print(f"허가 품목 {len(items)}개 중 무작위 {len(sample)}개를 실제 식약처 API 로 점검 중…")
        search = LiveSearch()
        rep = audit(items, search=search, only=sample)
        rep["problems"]["검색 결과가 100건으로 꽉 참(원하는 약이 뒤에 있으면 못 찾을 수 있음, 확인용)"] = sorted(search.full)
        report = LIVE_REPORT
    else:
        print(f"허가 품목 {len(items)}개 점검 중…")
        search = FakeSearch([it[0] for it in items])
        rep = audit(items, search=search)
        rep["counts"]["결과가 100건을 넘은 검색어"] = len(search.over)
        rep["over_100"] = dict(sorted(search.over.items(), key=lambda x: -x[1]))  # 확인용(문제 아님)
    for k, v in rep["counts"].items():
        print(f"  {k}: {v}")
    print("\n문제:")
    for k, v in rep["problems"].items():
        print(f"  [{len(v)}건] {k}")
        for line in v[:5]:
            print(f"      - {line}")
    report.write_text(json.dumps(rep, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"\n자세한 목록: {report.name} ({time.monotonic() - t0:.0f}초)")


if __name__ == "__main__":
    main()
