"""NEIS 교육정보 개방 포털: 학교기본정보, 급식식단정보, 학사일정."""
from __future__ import annotations

import json

from .. import config
from ..client import DataClient, DataUnavailable

NO_DATA = "INFO-200"  # 해당하는 데이터가 없습니다


def _call(client: DataClient, service: str, params: dict, page: int = 1) -> list[dict]:
    q = {"KEY": config.neis_key(), "Type": "json", "pIndex": page, "pSize": 1000, **params}
    text = client.get("neis", f"{config.NEIS_BASE}/{service}", q)
    try:
        data = json.loads(text)
    except json.JSONDecodeError as e:
        raise DataUnavailable("NEIS", "응답 형식 오류") from e
    if service not in data:
        result = data.get("RESULT", {})
        if result.get("CODE") == NO_DATA:
            return []
        raise DataUnavailable("NEIS", result.get("MESSAGE", "알 수 없는 오류"))
    rows: list[dict] = []
    for part in data[service]:
        rows.extend(part.get("row", []))
    return rows


def find_school(client: DataClient, name: str, atpt: str | None = None) -> list[dict]:
    params = {"SCHUL_NM": name}
    if atpt:
        params["ATPT_OFCDC_SC_CODE"] = atpt
    return _call(client, "schoolInfo", params)


def lunch(client: DataClient, atpt: str, school: str, date_iso: str) -> dict | None:
    """그날 중식 한 끼(없으면 None)."""
    rows = _call(client, "mealServiceDietInfo", {
        "ATPT_OFCDC_SC_CODE": atpt,
        "SD_SCHUL_CODE": school,
        "MLSV_YMD": config.ymd(date_iso),
    })
    lunches = [r for r in rows if r.get("MMEAL_SC_CODE") == "2" or r.get("MMEAL_SC_NM") == "중식"]
    return lunches[0] if lunches else None


def lunches_in_office(client: DataClient, atpt: str, date_iso: str) -> list[dict]:
    """교육청 단위로 그날 모든 학교의 급식(테스트 학교 고를 때 사용)."""
    rows: list[dict] = []
    for page in range(1, 11):
        part = _call(client, "mealServiceDietInfo", {
            "ATPT_OFCDC_SC_CODE": atpt,
            "MLSV_YMD": config.ymd(date_iso),
        }, page=page)
        rows += part
        if len(part) < 1000:
            break
    return [r for r in rows if r.get("MMEAL_SC_CODE") == "2" or r.get("MMEAL_SC_NM") == "중식"]


def schedule(client: DataClient, atpt: str, school: str, date_iso: str) -> list[dict]:
    return _call(client, "SchoolSchedule", {
        "ATPT_OFCDC_SC_CODE": atpt,
        "SD_SCHUL_CODE": school,
        "AA_YMD": config.ymd(date_iso),
    })
