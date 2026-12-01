"""NEIS 교육정보 개방 포털: 학교기본정보, 급식식단정보, 학사일정."""
from __future__ import annotations

import json

from .. import config
from ..client import DataClient, DataUnavailable, clean_rows

NO_DATA = "INFO-200"  # 해당하는 데이터가 없습니다


def _parse(service: str, text: str) -> list[dict]:
    try:
        data = json.loads(text)
    except json.JSONDecodeError as e:
        raise DataUnavailable("NEIS", "응답 형식 오류") from e
    if not isinstance(data, dict):
        raise DataUnavailable("NEIS", "응답 형식 오류")
    if service not in data:
        result = data.get("RESULT") if isinstance(data.get("RESULT"), dict) else {}
        code = result.get("CODE") if isinstance(result.get("CODE"), str) else ""
        msg = result.get("MESSAGE") if isinstance(result.get("MESSAGE"), str) else ""
        if code == NO_DATA or "데이터가 없습니다" in msg:
            return []
        msg = msg.strip() or "알 수 없는 오류"
        raise DataUnavailable("NEIS", f"{msg} ({code})" if code.strip() else msg)
    rows: list[dict] = []
    parts = data[service] if isinstance(data[service], list) else []
    for part in parts:
        if isinstance(part, dict) and isinstance(part.get("row"), list):
            rows.extend(part["row"])
    return clean_rows(rows)


def _call(client: DataClient, service: str, params: dict, page: int = 1) -> list[dict]:
    q = {"KEY": config.neis_key(), "Type": "json", "pIndex": page, "pSize": 1000, **params}
    text = client.get("neis", f"{config.NEIS_BASE}/{service}", q, check=lambda t: _parse(service, t))
    return _parse(service, text)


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


def schools_in_office(client: DataClient, atpt: str, kind: str | None = None) -> list[dict]:
    """교육청의 학교 목록(kind: 초등학교, 중학교, 고등학교, 특수학교). 테스트 학교 고를 때 사용.

    급식식단정보는 학교 코드(SD_SCHUL_CODE)가 필수라서 교육청 전체 급식을 한 번에 받을 수 없다.
    """
    params = {"ATPT_OFCDC_SC_CODE": atpt}
    if kind:
        params["SCHUL_KND_SC_NM"] = kind
    rows: list[dict] = []
    for page in range(1, 11):
        part = _call(client, "schoolInfo", params, page=page)
        rows += part
        if len(part) < 1000:
            break
    if kind:  # 서버가 종류 조건을 무시하더라도 결과가 맞게
        rows = [r for r in rows if r.get("SCHUL_KND_SC_NM", kind) == kind]
    return rows


def schedule(client: DataClient, atpt: str, school: str, date_iso: str) -> list[dict]:
    return _call(client, "SchoolSchedule", {
        "ATPT_OFCDC_SC_CODE": atpt,
        "SD_SCHUL_CODE": school,
        "AA_YMD": config.ymd(date_iso),
    })
