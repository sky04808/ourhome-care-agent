"""테스트 가족에 넣을 학교 고르기.

NEIS 급식식단정보는 학교 코드가 꼭 있어야 해서, 교육청 학교 목록을 받은 뒤 학교마다 그날 급식을 확인한다.
--gu 로 구를 좁히면 수십 곳만 확인하므로 금방 끝난다(서울 초등학교 전체는 600곳쯤이라 몇 분 걸림).

예) 테스트 가족 3: 12/8 강남구 초등학교 중 급식에 땅콩(4번)이 있는 학교
    python -m scripts.find_school --atpt B10 --gu 강남구 --date 2026-12-08 --allergen 4
예) 테스트 가족 1: 12/8 급식이 올라온 마포구 초등학교 (알레르기 번호 상관없음)
    python -m scripts.find_school --atpt B10 --gu 마포구 --date 2026-12-08 --allergen 0
예) 테스트 가족 4: 12/8 급식이 올라온 종로구 특수학교
    python -m scripts.find_school --atpt B10 --gu 종로구 --kind 특수학교 --date 2026-12-08 --allergen 0

교육청 코드: B10 서울, C10 부산, D10 대구, E10 인천, F10 광주, G10 대전, H10 울산, I10 세종,
J10 경기, K10 강원, M10 충북, N10 충남, P10 전북, Q10 전남, R10 경북, S10 경남, T10 제주
"""
from __future__ import annotations

import argparse
import json
import sys
from typing import Callable

from ourhome import config
from ourhome.client import DataClient, DataUnavailable
from ourhome.rules import allergy
from ourhome.sources import neis

GIVE_UP_AFTER = 3  # 처음부터 연달아 이만큼 실패하면 키나 주소 문제로 보고 멈춘다


def search(client: DataClient, atpt: str, date_iso: str, allergen: int, kind: str = "초등학교",
           gu: str = "", name: str = "", limit: int = 10,
           progress: Callable[[str], None] = lambda _msg: None) -> tuple[list[dict], dict]:
    """allergen 이 0이면 그날 급식이 있는 학교를 모두, 아니면 그 번호가 든 메뉴가 있는 학교만 고른다."""
    schools = [s for s in neis.schools_in_office(client, atpt, kind)
               if gu in (s.get("ORG_RDNMA") or "") and name in (s.get("SCHUL_NM") or "")]
    schools.sort(key=lambda s: s.get("SD_SCHUL_CODE", ""))
    stats = {"schools": len(schools), "checked": 0, "with_lunch": 0, "errors": 0}
    found: list[dict] = []
    progress(f"학교 {len(schools)}곳의 {date_iso} 급식을 확인해요.")
    for s in schools:
        if len(found) >= limit:
            break
        stats["checked"] += 1
        if stats["checked"] % 50 == 0:
            progress(f"  {stats['checked']}/{len(schools)}곳 확인 중…")
        try:
            row = neis.lunch(client, atpt, s["SD_SCHUL_CODE"], date_iso)
        except DataUnavailable:
            stats["errors"] += 1
            if stats["errors"] == stats["checked"] >= GIVE_UP_AFTER:
                raise
            continue
        if not row:
            continue
        stats["with_lunch"] += 1
        dishes = allergy.parse_neis_dishes(row.get("DDISH_NM", ""))
        hit = [d["name"] for d in dishes if allergen == 0 or allergen in d["codes"]]
        if hit:
            found.append({"name": s.get("SCHUL_NM", ""), "code": s.get("SD_SCHUL_CODE", ""),
                          "address": s.get("ORG_RDNMA", ""), "dishes": hit})
    return found, stats


def main() -> None:
    p = argparse.ArgumentParser(description="테스트 가족에 넣을 학교 고르기")
    p.add_argument("--atpt", required=True, help="교육청 코드(서울 B10)")
    p.add_argument("--date", required=True, help="급식 날짜(예: 2026-12-08)")
    p.add_argument("--allergen", type=int, default=4, help="알레르기 번호(땅콩 4). 0이면 급식이 있는 학교 전부")
    p.add_argument("--kind", default="초등학교", help="학교 종류: 초등학교, 중학교, 고등학교, 특수학교")
    p.add_argument("--gu", default="", help="주소에 들어가는 구 이름(예: 강남구). 비우면 교육청 전체")
    p.add_argument("--name", default="", help="학교 이름 일부")
    p.add_argument("--limit", type=int, default=10, help="찾으면 멈출 학교 수")
    a = p.parse_args()

    if not config.neis_key():
        print(".env 에 NEIS_API_KEY 가 비어 있어요. NEIS 인증키를 넣고 저장한 뒤 다시 실행하세요.")
        sys.exit(1)

    date_iso = config.parse_date(a.date)
    client = DataClient(date_iso, mode="live")
    try:
        found, st = search(client, a.atpt, date_iso, a.allergen, a.kind, a.gu, a.name, a.limit, progress=print)
    except DataUnavailable as e:
        print(f"NEIS 조회가 안 돼요: {e.reason}")
        print("인증키가 맞는지(.env 의 NEIS_API_KEY), 교육청 코드가 맞는지 확인해 주세요.")
        sys.exit(1)

    print()
    for f in found:
        print(f"{f['name']}\t학교코드 {f['code']}\t{f['address']}")
        print(f"    {', '.join(f['dishes'])}")
        school = {"atpt": a.atpt, "code": f["code"], "name": f["name"]}
        print(f"    test_families.json 에 넣을 값: \"school\": {json.dumps(school, ensure_ascii=False)}")
    what = "급식이 있는" if a.allergen == 0 else f"{a.allergen}번 재료가 든 메뉴가 있는"
    print(f"\n학교 {st['schools']}곳 중 {st['checked']}곳 확인 · 그날 급식이 올라온 곳 {st['with_lunch']}곳 · "
          f"{what} 곳 {len(found)}곳 표시(최대 {a.limit})" + (f" · 조회 실패 {st['errors']}곳" if st["errors"] else ""))
    if st["checked"] and not st["with_lunch"]:
        print("이 날짜 식단을 올린 학교가 아직 없어요. 날짜를 확인하거나 며칠 뒤 다시 해 보세요.")


if __name__ == "__main__":
    main()
