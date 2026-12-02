"""전국 256개 시·군·구를 사람들이 쓰는 여러 모양으로 적어 '지역 찾기'를 점검한다(API 는 부르지 않음).

    python -m scripts.check_regions

공기·날씨·지원 도구는 모두 이 지역 찾기로 측정소·예보 격자·특보 구역·복지 지역을 정한다.
256곳 자체는 실제 API 로 이미 확인했으므로(check_tools air), 여기서는 같은 곳을 다르게 적어도
그 한 곳으로 가는지, 애매하면 엉뚱한 곳 대신 되묻는지를 본다. 결과는 region_check_report.json.
"""
from __future__ import annotations

import collections
import json

from ourhome import config, regions

REPORT = config.ROOT / "region_check_report.json"


def variants(row: dict) -> list[tuple[str, str, bool]]:
    """(어떻게 적었나, 입력, 꼭 하나로 찾아야 하나). 시·도 없이 구 이름만 쓴 것은 되물어도 정상."""
    ctpv, sgg = row["ctpv"], row["sgg"]
    city = regions.city_of(sgg)
    gu = sgg[len(city):] if city != sgg else ""
    out = [("정식", f"{ctpv} {sgg}", True), ("붙여 씀", f"{ctpv}{sgg}", True)]
    if gu:
        out.append(("시와 구 띄어 씀", f"{ctpv} {city} {gu}", True))
    for alias in regions.CTPV_ALIASES[ctpv]:
        out.append((f"시·도 줄임({alias})", f"{alias} {sgg}", True))
        if gu:
            out.append(("'시' 빼고", f"{alias} {city[:-1]} {gu}", True))
        short = regions._short(sgg)
        if not gu and short != sgg and len(short) >= 2:
            out.append(("시·군 글자 빼고", f"{alias} {short}", True))
    out.append(("동·번지까지", f"{ctpv} {sgg} 중앙동 123-4", True))
    out.append(("시·군·구만", sgg, False))
    return out


def judge(row: dict, text: str) -> tuple[str, str]:
    try:
        reg = regions.complete({"address": text})
    except regions.RegionError as e:
        return "되물음", str(e)
    except Exception as e:  # noqa: BLE001  # 점검이 멈추지 않게
        return "멈춤", f"{type(e).__name__}: {e}"
    got = reg.get("sgg")
    if not got:
        return "되물음", "시·도만 알아들음"
    if (reg["ctpv"], got) == (row["ctpv"], row["sgg"]):
        return "맞음", got
    return "다른 곳", f"{reg['ctpv']} {got}"


def audit() -> dict:
    counts: collections.Counter = collections.Counter()
    problems: dict[str, list[str]] = collections.defaultdict(list)
    for row in regions.table():
        for kind, text, must in variants(row):
            result, detail = judge(row, text)
            counts[f"{kind}: {result}"] += 1
            if result == "다른 곳":
                problems[f"다른 곳으로 감({kind})"].append(f"{text} → {detail} (원래 {row['ctpv']} {row['sgg']})")
            elif result == "멈춤":
                problems["멈춤"].append(f"{text} → {detail}")
            elif result == "되물음" and must:
                problems[f"되물음({kind})"].append(f"{text} → {detail}")
    return {"counts": dict(sorted(counts.items())), "problems": dict(problems)}


def main() -> None:
    rep = audit()
    for k, v in rep["counts"].items():
        print(f"  {k}: {v}")
    print("\n문제:" if rep["problems"] else "\n문제 없음")
    for k, v in rep["problems"].items():
        print(f"  [{len(v)}건] {k}")
        for line in v[:8]:
            print(f"      - {line}")
    REPORT.write_text(json.dumps(rep, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"\n자세한 목록: {REPORT.name}")


if __name__ == "__main__":
    main()
