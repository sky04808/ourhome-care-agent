"""실제 키로 공공데이터 API를 한 번씩 불러 보고, 코드가 쓰는 항목 이름이 응답에 있는지 확인한다.

    python -m scripts.check_apis

- 화면: API마다 [OK ] / [?? ](항목 이름이 다름) / [ERR](호출 실패) 한 줄
- 파일: api_check_report.json (항목 이름과 첫 줄 예시. 키는 들어가지 않음)
  → 이 파일을 보내 주면 기술문서와 다른 항목 이름(TODO-VERIFY)을 코드에 맞춘다.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Callable

from ourhome import config, regions
from ourhome.client import DataClient, DataUnavailable
from ourhome.rules import medicine
from ourhome.sources import datagokr, neis

REPORT = config.ROOT / "api_check_report.json"

# 확인에 쓰는 예시 값(테스트 가족 3: 서울 강남구, 할머니 78세)
ATPT, GU, STATION, NX, NY = "B10", "강남구", "강남구", 61, 126
OTC, RX = "판콜에이", "울트라셋이알서방정"
_HAEUNDAE = (35.16002, 129.16581)  # 부산 해운대구청(기상청 격자 엑셀)

Fields = list  # 항목 이름 목록. 튜플은 '이 중 하나만 있으면 됨'


def _first_school(c: DataClient) -> dict:
    rows = [s for s in neis.schools_in_office(c, ATPT, "초등학교") if GU in (s.get("ORG_RDNMA") or "")]
    if not rows:
        raise DataUnavailable("NEIS", f"{GU} 초등학교를 찾지 못했어요")
    return sorted(rows, key=lambda s: s["SD_SCHUL_CODE"])[0]


def _lunch(c: DataClient, d: str) -> list[dict]:
    s = _first_school(c)
    row = neis.lunch(c, ATPT, s["SD_SCHUL_CODE"], d)
    return [row] if row else []


# 지자체 복지: 조건 없음과 생애주기만 넣은 조회(나이를 넣으면 0건이라 도구에서도 빼고 부름: 2026-12-01)
LOCAL_VARIANTS = {
    "조건 없음": (None, None),
    "노년": ("006", None),
}


def _local(c: DataClient, variant: str) -> list[dict]:
    life, age = LOCAL_VARIANTS[variant]
    return datagokr.welfare_local(c, "서울특별시", GU, life, None, age)


def _local_detail(c: DataClient) -> list[dict]:
    for v in LOCAL_VARIANTS:
        rows = _local(c, v)
        if rows:
            return [datagokr.welfare_local_detail(c, rows[0]["servId"])]
    return []


def _note_air(rows):
    r = max(rows, key=lambda r: r.get("dataTime", ""), default={})
    return f"최근 {r.get('dataTime')} 미세먼지 {r.get('pm10Value')} 초미세먼지 {r.get('pm25Value')}" if r else ""


def _ingr_keys(row: dict) -> str:
    return ",".join(k for k in row if "INGR" in k.upper())


def _note_permit(rows):
    hit = medicine.best_match(rows, OTC, "ITEM_NAME")
    if not hit:
        return f"'{OTC}' 제품을 못 찾음"
    used = next((f for f in medicine.INGREDIENT_FIELDS if hit.get(f)), "없음")
    return (f"{hit.get('ITEM_NAME')} 주성분: {', '.join(medicine.ingredients_of([hit])) or '(성분 항목 없음)'}"
            f" · 성분 항목들: {_ingr_keys(hit)} (사용: {used})")


def _dur_probe(op: str, extra: dict) -> Callable[[DataClient, str], list[dict]]:
    """DUR 검색 조건 시험: 조건이 먹히면 그 품목만, 무시되면 엉뚱한 앞쪽 품목이 나온다."""
    def fn(c: DataClient, d: str) -> list[dict]:
        params = {**datagokr._key(), "type": "json", "numOfRows": 3, "pageNo": 1, **extra}
        text = c.get("mfds", f"{config.DUR_BASE}/{op}", params, check=lambda t: datagokr._json_items(t, "DUR 시험"))
        return datagokr._json_items(text, "DUR 시험")
    return fn


def _note_probe(rows):
    return " | ".join(f"{x.get('ITEM_NAME')} [{x.get('INGR_NAME') or x.get('INGR_KOR_NAME')}]"
                      + (f" {x.get('EFFECT_NAME')}" if x.get("EFFECT_NAME") else "") for x in rows[:3])


DUR_PROBES = [  # 성분 기준 조회가 되는지(제품명 일부 검색으로 그 성분 행이 나오는지)
    ("노인주의 성분 '클로르페니라민'", "getOdsnAtentInfoList03", {"itemName": "클로르페니라민"}),
    ("효능군중복 성분 '아세트아미노펜'", "getEfcyDplctInfoList03", {"itemName": "아세트아미노펜"}),
    ("효능군중복 성분 '트라마돌'", "getEfcyDplctInfoList03", {"itemName": "트라마돌"}),
    ("특정연령대금기 성분 '덱스트로메토르판'", "getSpcifyAgrdeTabooInfoList03", {"itemName": "덱스트로메토르판"}),
]

CHECKS: list[tuple[str, Callable[[DataClient, str], list[dict]], Fields, Callable[[list[dict]], str] | None]] = [
    ("NEIS 학교기본정보", lambda c, d: [_first_school(c)], ["SD_SCHUL_CODE", "SCHUL_NM", "ORG_RDNMA"],
     lambda r: f"{r[0].get('SCHUL_NM')} {r[0].get('SD_SCHUL_CODE')}"),
    ("NEIS 급식식단정보", _lunch, ["DDISH_NM", "MMEAL_SC_CODE"], None),
    ("NEIS 학사일정", lambda c, d: neis.schedule(c, ATPT, _first_school(c)["SD_SCHUL_CODE"], d),
     ["EVENT_NM", "SBTR_DD_SC_NM"], None),
    (f"에어코리아 실시간({STATION})", lambda c, d: datagokr.air_realtime(c, STATION),
     ["dataTime", "pm10Value", "pm25Value"], _note_air),
    ("에어코리아 측정소 목록(부산 해운대구 가까운 곳)", lambda c, d: datagokr.air_stations(c, "부산"),
     ["stationName", "addr", "dmX", "dmY"],
     lambda r: ", ".join(f"{s['station']} {s['km']}km" for s in regions.nearest_stations(r, *_HAEUNDAE))),
    ("NEIS 학교 이름 검색(해운대초등학교)", lambda c, d: neis.find_school(c, "해운대초등학교"),
     ["ATPT_OFCDC_SC_CODE", "SD_SCHUL_CODE", "SCHUL_NM", "LCTN_SC_NM"],
     lambda r: ", ".join(f"{x.get('LCTN_SC_NM')} {x.get('SCHUL_NM')} {x.get('ATPT_OFCDC_SC_CODE')}" for x in r[:3])),
    ("에어코리아 예보", lambda c, d: datagokr.air_forecast(c, d), ["informCode", "informGrade"], None),
    (f"기상청 단기예보({NX},{NY})", lambda c, d: datagokr.kma_forecast(c, d, NX, NY),
     ["category", "fcstDate", "fcstTime", "fcstValue"],
     lambda r: "항목: " + ",".join(sorted({x.get("category", "") for x in r}))),
    ("기상청 특보현황", lambda c, d: datagokr.kma_warning_status(c), ["t6"],
     lambda r: (str(r[0].get("t6", "")).replace("\n", " / ")[:120] if r else "")),
    (f"식약처 허가정보({OTC})", lambda c, d: datagokr.drug_permit(c, OTC),
     ["ITEM_NAME", medicine.INGREDIENT_FIELDS], _note_permit),
    (f"식약처 허가정보({RX})", lambda c, d: datagokr.drug_permit(c, RX),
     ["ITEM_NAME", medicine.INGREDIENT_FIELDS],
     lambda r: ", ".join(medicine.ingredients_of(r[:1]))),
    (f"식약처 e약은요({OTC})", lambda c, d: datagokr.easy_drug(c, OTC), ["itemName"],
     lambda r: "제품명: " + ", ".join(x.get("itemName", "") for x in r[:5])),
    (f"DUR 병용금기({OTC})", lambda c, d: datagokr.dur(c, "병용금기", OTC),
     ["MIXTURE_ITEM_NAME", "MIXTURE_INGR_KOR_NAME", "INGR_KOR_NAME", "PROHBT_CONTENT"], None),
    (f"DUR 노인주의({OTC})", lambda c, d: datagokr.dur(c, "노인주의", OTC),
     [("INGR_NAME", "INGR_KOR_NAME"), "PROHBT_CONTENT"], None),
    (f"DUR 특정연령대금기({OTC})", lambda c, d: datagokr.dur(c, "특정연령대금기", OTC), ["PROHBT_CONTENT"], None),
    (f"DUR 효능군중복({OTC})", lambda c, d: datagokr.dur(c, "효능군중복", OTC), ["EFFECT_NAME"],
     lambda r: ", ".join(sorted({x.get("EFFECT_NAME", "") for x in r}))),
    *[(f"DUR {label}", _dur_probe(op, extra), [], _note_probe) for label, op, extra in DUR_PROBES],
    ("복지 중앙부처(노년 78세)", lambda c, d: datagokr.welfare_central(c, "006", None, 78),
     ["servId", "servNm", "servDgst", "inqNum", "jurMnofNm", "onapPsbltYn", "servDtlLink"], None),
    *[(f"복지 지자체({GU}, {v})", (lambda v: lambda c, d: _local(c, v))(v),
       ["servId", "servNm", "servDgst", "inqNum"],
       lambda r: ", ".join(x.get("servNm", "") for x in r[:3])) for v in LOCAL_VARIANTS],
    ("복지 지자체 상세", lambda c, d: _local_detail(c),
     ["lastModYmd", "enfcBgngYmd", "enfcEndYmd", "aplyMtdCn"], None),
    ("특일 정보(12월)", lambda c, d: datagokr.holidays(c, 2026, 12), ["locdate", "isHoliday", "dateName"],
     lambda r: ", ".join(f"{x.get('locdate')} {x.get('dateName')}" for x in r)),
]


def _missing(rows: list[dict], fields: Fields) -> list[str]:
    keys = set().union(*(r.keys() for r in rows[:5])) if rows else set()
    out = []
    for f in fields:
        alts = f if isinstance(f, tuple) else (f,)
        if not any(a in keys for a in alts):
            out.append("/".join(alts))
    return out


def run_checks(client: DataClient, date_iso: str, checks=CHECKS) -> tuple[list[str], dict]:
    lines, report = [], {}
    for name, fn, fields, note in checks:
        try:
            rows = fn(client, date_iso)
        except DataUnavailable as e:
            lines.append(f"[ERR] {name}: {e.reason}")
            report[name] = {"ok": False, "error": e.reason}
            continue
        except (KeyError, IndexError, TypeError, ValueError) as e:
            lines.append(f"[ERR] {name}: 응답 모양이 예상과 달라요 ({type(e).__name__}: {e})")
            report[name] = {"ok": False, "error": f"{type(e).__name__}: {e}"}
            continue
        miss = _missing(rows, fields) if rows else []
        keys = sorted(set().union(*(r.keys() for r in rows[:5]))) if rows else []
        sample = {k: str(v)[:150] for k, v in (rows[0].items() if rows else [])}
        extra = ""
        if rows and note:
            try:
                extra = note(rows)
            except Exception as e:  # 메모 만들기 실패는 점검 결과에 영향 없음
                extra = f"(메모 실패: {type(e).__name__})"
        flag = "?? " if miss else "OK "
        msg = f"[{flag}] {name}: {len(rows)}건"
        if not rows:
            msg += " (결과 0건이라 항목 이름은 확인 못 함)"
        if miss:
            msg += f" · 응답에 없는 항목: {', '.join(miss)}"
        if extra:
            msg += f" · {extra}"
        lines.append(msg)
        report[name] = {"ok": not miss, "count": len(rows), "missing": miss, "keys": keys, "sample": sample}
    return lines, report


def main() -> None:
    if not config.neis_key():
        print("주의: .env 의 NEIS_API_KEY 가 비어 있어요.")
    if not config.data_go_kr_key():
        print("주의: .env 의 DATA_GO_KR_API_KEY 가 비어 있어요(공공데이터포털 Decoding 키).")
    today = config.today_kst()
    client = DataClient(today, mode="live")
    print(f"{today} 기준으로 API {len(CHECKS)}개를 차례로 불러요.\n")
    lines, report = run_checks(client, today)
    for line in lines:
        print(line)
    ok = sum(1 for v in report.values() if v.get("ok"))
    Path(REPORT).write_text(json.dumps({"date": today, "results": report}, ensure_ascii=False, indent=1),
                            encoding="utf-8")
    print(f"\n{len(CHECKS)}개 중 {ok}개 정상. 자세한 내용은 {REPORT.name} 에 저장했어요(키는 들어 있지 않아요).")


if __name__ == "__main__":
    main()
