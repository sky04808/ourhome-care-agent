"""기획서 테스트 시나리오에 필요한 도구 호출 목록과 실행기.

- 저장(기준일 아침): python -m scripts.scenarios capture
- 확인(저장 뒤, 제출 전): python -m scripts.scenarios check
  → 저장본만으로 모든 호출이 끝나는지, 같은 결과가 두 번 나오는지 본다.
"""
from __future__ import annotations

import argparse
import json
import sys

from ourhome import config, families, tools
from ourhome.client import DataClient

BASE = config.JUDGING_BASE_DATE
EXTRA_DATES = ["2026-12-25", "2027-03-02"]  # 시나리오 6(성탄절, 식단 미등록)


def calls() -> list[tuple[str, callable, dict]]:
    out = []
    for fid in (1, 2, 3, 4):
        out += [
            (f"가족{fid} 급식", tools.check_school_meal, {"as_of": BASE, "family_id": fid}),
            (f"가족{fid} 공기·날씨", tools.check_air_weather, {"as_of": BASE, "family_id": fid}),
            (f"가족{fid} 약 시간표", tools.check_medicine, {"as_of": BASE, "family_id": fid}),
            (f"가족{fid} 지원", tools.find_family_support, {"as_of": BASE, "family_id": fid}),
        ]
    out += [
        ("시나리오2 판콜에이", tools.check_medicine,
         {"as_of": BASE, "family_id": 3, "member_name": "할머니", "otc_name": "판콜에이"}),
        ("시나리오6 없는약정", tools.check_medicine,
         {"as_of": BASE, "family_id": 3, "member_name": "할머니",
          "members": _with_unknown_drug()}),
    ]
    for d in EXTRA_DATES:
        out.append((f"시나리오6 급식 {d}", tools.check_school_meal, {"as_of": d, "family_id": 3, "member_name": "아들"}))
    return out


def _with_unknown_drug() -> list[dict]:
    members = families.test_family(3)["members"]
    for m in members:
        if m["name"] == "할머니":
            m["medicines"].append({"name": "없는약정", "times": ["아침"]})
    return members


def _check_school_codes() -> list[str]:
    missing = []
    for fid in (1, 3, 4):
        for m in families.test_family(fid)["members"]:
            s = m.get("school") or {}
            if s and s.get("type") != "daycare" and not s.get("code"):
                missing.append(f"테스트 가족 {fid} {m['name']}")
    return missing


def run(mode: str) -> int:
    tools.CLIENT_FACTORY = lambda d: DataClient(d, mode=mode)
    problems = 0
    for name, fn, kwargs in calls():
        res = fn(**kwargs)
        flag = "OK " if not res["errors"] else "ERR"
        problems += bool(res["errors"])
        print(f"[{flag}] {name}: 항목 {len(res['items'])}개 · {res['data_basis']}")
        for e in res["errors"]:
            print(f"      - {e}")
    return problems


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("action", choices=["capture", "check", "show"])
    p.add_argument("--force", action="store_true", help="기준일이 오늘이 아니어도 저장(연습용)")
    a = p.parse_args()

    if a.action == "capture":
        missing = _check_school_codes()
        if missing:
            print("학교 코드가 비어 있어요: " + ", ".join(missing))
            sys.exit(1)
        if config.today_kst() != BASE and not a.force:
            print(f"오늘({config.today_kst()})은 기준일({BASE})이 아니에요. 연습이면 --force 를 붙이세요.")
            sys.exit(1)
        sys.exit(1 if run("record") else 0)

    if a.action == "check":
        first = run("auto")
        # 두 번 실행해 결과가 같은지 확인
        tools.CLIENT_FACTORY = lambda d: DataClient(d, mode="auto")
        same = all(json.dumps(fn(**kw), ensure_ascii=False) == json.dumps(fn(**kw), ensure_ascii=False)
                   for _, fn, kw in calls())
        print("재실행 결과 동일" if same else "재실행 결과가 달라요!")
        sys.exit(1 if first or not same else 0)

    if a.action == "show":
        tools.CLIENT_FACTORY = lambda d: DataClient(d, mode="auto")
        for name, fn, kw in calls():
            print(f"\n=== {name} ===")
            print(json.dumps(fn(**kw), ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
