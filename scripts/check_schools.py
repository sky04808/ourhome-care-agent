"""전국 NEIS 학교 전체로 '학교 찾기'가 맞는 학교를 고르는지 점검한다(실제 키 필요).

    python -m scripts.check_schools

17개 교육청의 학교 목록을 모두 받은 뒤(교육청마다 몇 번씩, 모두 20~30번 호출), 학교마다 다음을 본다.
  1) 교육청 코드와 학교 소재지 시·도가 맞는지
  2) 학교 주소로 우리 시·군·구 표에서 지역을 찾을 수 있는지
  3) 정식 이름 + 사는 지역으로 찾으면 그 학교가 나오는지
  4) 줄임말('옥계초', '오상고') + 사는 지역으로 찾으면 그 학교가 나오는지(같은 시·군·구에 비슷한 이름이 여럿이면 되묻는 것도 정상)
  5) 정식 이름만으로 찾으면 그 학교가 나오거나, 같은 이름이 여러 곳이면 되묻는지
이름 검색은 받은 목록 안에서 NEIS 처럼 '이름에 들어 있으면' 찾는 것으로 흉내 낸다(API 를 학교마다 부르지 않음).
결과는 school_check_report.json 에 남는다(키는 들어가지 않음).
"""
from __future__ import annotations

import collections
import json
import re
import sys
import time

from ourhome import config, regions
from ourhome.client import DataClient, DataUnavailable
from ourhome.sources import neis

# NEIS 시도교육청 코드 → 우리 표의 시·도(2026년 통합: 광주·전남은 전남광주통합특별시)
OFFICES = {
    "B10": "서울특별시", "C10": "부산광역시", "D10": "대구광역시", "E10": "인천광역시", "F10": "전남광주통합특별시",
    "G10": "대전광역시", "H10": "울산광역시", "I10": "세종특별자치시", "J10": "경기도", "K10": "강원특별자치도",
    "M10": "충청북도", "N10": "충청남도", "P10": "전북특별자치도", "Q10": "전남광주통합특별시", "R10": "경상북도",
    "S10": "경상남도", "T10": "제주특별자치도",
}
SHORT = (("고등학교", "고"), ("중학교", "중"), ("초등학교", "초"))


def _sq(s: str | None) -> str:
    return re.sub(r"\s+", "", s or "")


def short_name(name: str) -> str | None:
    for full, short in SHORT:
        if name.endswith(full) and len(name) > len(full):
            return name[: -len(full)] + short
    return None


class NameIndex:
    """NEIS 이름 검색(이름에 검색어가 들어 있으면 찾음) 흉내. 같은 검색어는 한 번만 훑는다."""

    def __init__(self, rows: list[dict]):
        self.rows = rows
        self.names = [_sq(r.get("SCHUL_NM")) for r in rows]
        self._memo: dict[str, list[dict]] = {}

    def search(self, q: str) -> list[dict]:
        q = _sq(q)
        if q not in self._memo:
            self._memo[q] = [r for r, n in zip(self.rows, self.names) if q in n]
        return self._memo[q]


def _pick(index: NameIndex, query: str, region: dict | None) -> tuple[str, dict | None]:
    try:
        return "picked", regions.pick_school(index.search(query), query, region)
    except regions.RegionError as e:
        return ("asked" if "여러 곳" in str(e) else "notfound"), None
    except Exception as e:  # noqa: BLE001  # 점검이 멈추지 않게
        return f"error {type(e).__name__}: {e}", None


def audit(rows: list[dict]) -> dict:
    index = NameIndex(rows)
    problems: dict[str, list] = collections.defaultdict(list)
    counts = collections.Counter()
    region_cache: dict[str, tuple[dict | None, str]] = {}
    for r in rows:
        counts["학교"] += 1
        atpt, code, name = r.get("ATPT_OFCDC_SC_CODE"), r.get("SD_SCHUL_CODE"), r.get("SCHUL_NM") or ""
        me = {"atpt": atpt, "code": code, "name": name}
        where = f"{r.get('LCTN_SC_NM', '')} {name} ({atpt} {code}) {r.get('ORG_RDNMA', '')}"

        # 1) 교육청 코드와 소재지
        office = OFFICES.get(atpt)
        lctn = regions.official_ctpv(r.get("LCTN_SC_NM"))
        if office is None:
            problems["모르는 교육청 코드"].append(where)
        elif lctn and lctn != office:
            problems["교육청과 소재지 시·도가 다름"].append(where)

        if not code:  # 개교 전 '(가칭)' 학교 등: 급식·일정이 없으니 찾기 점검은 건너뛴다
            counts["학교 코드 없음(개교 전, 점검 제외)"] += 1
            continue

        # 2) 주소 → 우리 지역 표
        addr = (r.get("ORG_RDNMA") or "").strip()
        key = " ".join(addr.split()[:3])
        if key not in region_cache:
            try:
                got = regions.complete({"address": key}) if key else {}
                region_cache[key] = (got, "") if got.get("ctpv") else (None, "NEIS 주소 비어 있음")
            except regions.RegionError as e:
                region_cache[key] = (None, str(e))
            except Exception as e:  # noqa: BLE001  # 점검이 중간에 멈추지 않게, 예상 못 한 오류도 문제로 모은다
                region_cache[key] = (None, f"예상 못 한 오류 {type(e).__name__}: {e}")
        reg, err = region_cache[key]
        if reg is None:
            kind = ("개편 전 주소라 되물음(정상: 인천 중구·서구)" if "나뉘었어요" in err
                    else "NEIS 주소가 비어 있음(부설·병설 등, 지역 점검만 못 함)" if "비어 있음" in err
                    else "주소로 지역을 못 찾음")
            problems[kind].append(f"{where} → {err}")
        elif office and reg["ctpv"] != office:
            problems["주소의 시·도와 교육청이 다름"].append(f"{where} → {reg['ctpv']} {reg['sgg']}")

        # 3) 정식 이름 + 지역
        if reg is not None:
            how, got = _pick(index, name, reg)
            if how == "picked" and got == me:
                counts["정식+지역 맞음"] += 1
            elif how == "asked":
                counts["정식+지역 되물음"] += 1
                problems["정식 이름+지역인데 되물음(같은 시군구에 같은 이름)"].append(where)
            else:
                problems["정식 이름+지역으로 다른 학교/못 찾음"].append(f"{where} → {how} {got}")

            # 4) 줄임말 + 지역
            short = short_name(name)
            if short:
                how, got = _pick(index, short, reg)
                if how == "picked" and got == me:
                    counts["줄임말+지역 맞음"] += 1
                elif how == "asked":
                    counts["줄임말+지역 되물음"] += 1
                else:
                    problems["줄임말+지역으로 다른 학교/못 찾음"].append(f"{where} [{short}] → {how} {got}")

        # 5) 정식 이름만
        how, got = _pick(index, name, None)
        if how == "picked":
            if got == me:
                counts["이름만 맞음"] += 1
            else:
                problems["이름만으로 다른 학교"].append(f"{where} → {got}")
        elif how == "asked":
            counts["이름만 되물음(같은 이름 여러 곳)"] += 1
        else:
            problems["이름만으로 못 찾음"].append(where)
    return {"counts": dict(counts), "problems": dict(problems)}


def fetch_all(client: DataClient) -> tuple[list[dict], list[str]]:
    rows, errors = [], []
    for atpt, ctpv in OFFICES.items():
        try:
            part = neis.schools_in_office(client, atpt)
            print(f"  {atpt} {ctpv}: {len(part)}개")
            rows += part
        except DataUnavailable as e:
            errors.append(f"{atpt}: {e}")
            print(f"  {atpt}: 오류 {e}")
    return rows, errors


def main() -> None:
    t0 = time.monotonic()
    client = DataClient(config.today_kst(), mode="live")
    print("NEIS 학교 목록 받는 중…")
    rows, errors = fetch_all(client)
    if not rows:
        print("학교 목록을 받지 못했어요. NEIS 키(.env)를 확인해 주세요.")
        sys.exit(1)
    print(f"모두 {len(rows)}개 학교 점검 중…")
    report = audit(rows)
    report["fetch_errors"] = errors
    for k, v in report["counts"].items():
        print(f"  {k}: {v}")
    print("\n문제:")
    for k, v in report["problems"].items():
        print(f"  [{len(v)}건] {k}")
        for line in v[:5]:
            print(f"      - {line}")
    if not report["problems"] and not errors:
        print("  없음")
    with open("school_check_report.json", "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=1)
    print(f"\n자세한 목록: school_check_report.json ({time.monotonic() - t0:.0f}초)")


if __name__ == "__main__":
    main()
