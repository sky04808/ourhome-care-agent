"""기획서 테스트 시나리오에 필요한 도구 호출 목록과 실행기.

- 저장(기준일 아침): python -m scripts.scenarios capture
- 확인(저장 뒤, 제출 전): python -m scripts.scenarios check
  → 저장본만으로 모든 호출이 끝나는지, 같은 결과가 두 번 나오는지 본다.
- 미리 보기(사람이 읽기 쉬운 줄): python -m scripts.scenarios brief --date 2026-12-01
  → 저장본이 없는 날짜는 실시간으로 불러, 실제 데이터로 판정이 어떻게 나오는지 본다.
- 다른 지역(전국): python -m scripts.scenarios brief --date 2026-12-02 --region "부산 해운대구" --school "해운대초등학교"
  → 테스트 가족 3을 그 지역으로 옮겨(학교는 이름으로 찾음) 네 도구를 실시간으로 부른다.
"""
from __future__ import annotations

import argparse
import json
import sys

from ourhome import config, families, tools
from ourhome.client import DataClient

BASE = config.JUDGING_BASE_DATE
EXTRA_DATES = ["2026-12-25", "2027-03-02"]
NATION_EXAMPLE = "부산광역시 해운대구"  # 시나리오 6(성탄절, 식단 미등록)
# 심사위원이 물어볼 만한 일반약: 기준일 저장본에 넣어 두면 식약처가 느린 날에도 바로 답한다
COMMON_OTC = ["타이레놀", "게보린", "부루펜", "판피린", "베아제", "지르텍"]


def calls(base: str = BASE) -> list[tuple[str, callable, dict]]:
    out = []
    for fid in (1, 2, 3, 4):
        out += [
            (f"가족{fid} 급식", tools.check_school_meal, {"as_of": base, "family_id": fid}),
            (f"가족{fid} 공기·날씨", tools.check_air_weather, {"as_of": base, "family_id": fid}),
            (f"가족{fid} 약 시간표", tools.check_medicine, {"as_of": base, "family_id": fid}),
            (f"가족{fid} 지원", tools.find_family_support, {"as_of": base, "family_id": fid}),
        ]
    out += [
        ("시나리오2 판콜에이", tools.check_medicine,
         {"as_of": base, "family_id": 3, "member_name": "할머니", "otc_name": "판콜에이"}),
        ("시나리오6 없는약정", tools.check_medicine,
         {"as_of": base, "family_id": 3, "member_name": "할머니",
          "members": _with_unknown_drug()}),
    ]
    out += [(f"자주 묻는 약 {n}", tools.check_medicine,
             {"as_of": base, "family_id": 3, "member_name": "할머니", "otc_name": n}) for n in COMMON_OTC]
    # 전국 예시: 저장본에 서울 밖 지역도 하나 남겨, 심사 때 '다른 지역' 질문에도 기준일 데이터로 답한다
    out += region_calls(base, NATION_EXAMPLE, None)
    for d in EXTRA_DATES:
        out.append((f"시나리오6 급식 {d}", tools.check_school_meal, {"as_of": d, "family_id": 3, "member_name": "아들"}))
    return out


def region_calls(base: str, address: str, school: str | None) -> list[tuple[str, callable, dict]]:
    """테스트 가족 3을 다른 지역으로 옮겨 본다(전국 지원 확인용)."""
    members = families.test_family(3)["members"]
    for m in members:
        if m.get("school"):
            m["school"] = {"name": school} if school else {"type": "daycare", "name": "어린이집"}
    kw = {"as_of": base, "family_id": 3, "members": members, "region": {"address": address}}
    return [
        (f"{address} 급식" + (f"({school})" if school else ""), tools.check_school_meal, kw),
        (f"{address} 공기·날씨", tools.check_air_weather, kw),
        (f"{address} 지원", tools.find_family_support, kw),
    ]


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


def run(mode: str, base: str = BASE, strict: bool = False) -> int:
    tools.CLIENT_FACTORY = lambda d: DataClient(d, mode=mode, live_fallback=not strict)
    problems = 0
    for name, fn, kwargs in calls(base):
        if mode == "record" and kwargs.get("as_of") != base:
            # 급식·공휴일은 날짜와 상관없이 실시간으로 받는 자료라 저장하지 않는다.
            # 그날 폴더를 만들면 실제 그날(12/25 등)의 '오늘' 미세먼지·날씨가 저장본에 막힌다.
            continue
        res = fn(**kwargs)
        flag = "OK " if not res["errors"] else "ERR"
        problems += bool(res["errors"])
        print(f"[{flag}] {name}: 항목 {len(res['items'])}개 · {res['data_basis']}")
        for e in res["errors"]:
            print(f"      - {e}")
    return problems


# ✅ 는 "괜찮아요"로 읽혀서 할 일(챙길 것)에는 쓰지 않는다
MARK = {"위험": "⚠️", "할 일": "📌", "참고": "ℹ️"}


def brief_lines(name: str, res: dict) -> list[str]:
    """도구 결과를 사람이 읽기 쉬운 줄로(판정은 그대로, 문장만 줄임)."""
    out = [f"\n=== {name} · {res['data_basis']} ==="]
    for i in res["items"]:
        new = "[새 지원] " if i.get("new") and "[새 지원]" not in i["text"] else ""
        out.append(f"{MARK.get(i['level'], '·')} {i['who']} · {i['topic']}: {new}{i['text']} ({i['source']})")
    for e in res["errors"]:
        out.append(f"❗ {e}")
    if not res["items"] and not res["errors"]:
        out.append("(항목 없음)")
    return out


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("action", choices=["capture", "check", "show", "brief"])
    p.add_argument("--force", action="store_true", help="기준일이 오늘이 아니어도 저장(연습용)")
    p.add_argument("--date", default=BASE, help="check·show·brief 기준일(기본 2026-12-08). 저장본이 없으면 실시간")
    p.add_argument("--region", help='brief: 다른 지역으로 보기. 예) "부산 해운대구"')
    p.add_argument("--school", help='--region 과 함께: 학교 이름. 예) "해운대초등학교"')
    a = p.parse_args()
    base = config.parse_date(a.date)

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
        # 저장본만으로 끝나는지 보려고 실시간 대체를 끈다
        first = run("auto", base, strict=True)
        # 두 번 실행해 결과가 같은지 확인
        tools.CLIENT_FACTORY = lambda d: DataClient(d, mode="auto", live_fallback=False)
        same = all(json.dumps(fn(**kw), ensure_ascii=False) == json.dumps(fn(**kw), ensure_ascii=False)
                   for _, fn, kw in calls(base))
        print("재실행 결과 동일" if same else "재실행 결과가 달라요!")
        sys.exit(1 if first or not same else 0)

    if a.action == "show":
        tools.CLIENT_FACTORY = lambda d: DataClient(d, mode="auto")
        for name, fn, kw in calls(base):
            print(f"\n=== {name} ===")
            print(json.dumps(fn(**kw), ensure_ascii=False, indent=1))

    if a.action == "brief":
        tools.CLIENT_FACTORY = lambda d: DataClient(d, mode="auto")
        for name, fn, kw in (region_calls(base, a.region, a.school) if a.region else calls(base)):
            try:
                print("\n".join(brief_lines(name, fn(**kw))))
            except ValueError as e:  # 도구가 되묻는 경우(예: 시·군·구 없이 '대구'만): 멈추지 않고 질문을 보여 준다
                print(f"\n=== {name} ===\n❓ 되물음: {e}")


if __name__ == "__main__":
    main()
