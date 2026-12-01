"""테스트 가족에 넣을 학교 고르기.

예) 12/8 서울 초등학교 중 급식에 땅콩(4번)이 있는 학교:
    python -m scripts.find_school --atpt B10 --date 2026-12-08 --allergen 4 --kind 초등학교

교육청 코드: B10 서울, C10 부산, D10 대구, E10 인천, F10 광주, G10 대전, H10 울산, I10 세종,
J10 경기, K10 강원, M10 충북, N10 충남, P10 전북, Q10 전남, R10 경북, S10 경남, T10 제주
"""
from __future__ import annotations

import argparse

from ourhome.client import DataClient
from ourhome.rules import allergy
from ourhome.sources import neis


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--atpt", required=True)
    p.add_argument("--date", required=True)
    p.add_argument("--allergen", type=int, default=4)
    p.add_argument("--kind", default="초등학교", help="학교 이름에 들어가는 말(예: 초등학교, 특수학교 이름 일부)")
    p.add_argument("--limit", type=int, default=20)
    a = p.parse_args()

    client = DataClient(a.date, mode="live")
    rows = neis.lunches_in_office(client, a.atpt, a.date)
    found = 0
    for r in sorted(rows, key=lambda r: r.get("SD_SCHUL_CODE", "")):
        if a.kind not in (r.get("SCHUL_NM") or ""):
            continue
        dishes = allergy.parse_neis_dishes(r.get("DDISH_NM", ""))
        hit = [d["name"] for d in dishes if a.allergen in d["codes"]]
        if hit:
            found += 1
            print(f"{r.get('SCHUL_NM')}\t학교코드 {r.get('SD_SCHUL_CODE')}\t{', '.join(hit)}")
            if found >= a.limit:
                break
    print(f"\n{len(rows)}개 학교 급식 중 {found}곳 표시(최대 {a.limit}).")


if __name__ == "__main__":
    main()
