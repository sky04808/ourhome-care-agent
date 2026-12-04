"""공공데이터포털(data.go.kr) API들: 에어코리아, 기상청, 식약처, 복지, 특일.

응답 형식이 기관마다 조금씩 달라서(JSON/XML, 항목이 1개면 dict) 여기서 목록으로 맞춘다.
확인 필요(TODO-VERIFY): 항목 이름은 기관 기술문서로 한 번 더 확인한다.
"""
from __future__ import annotations

import json
import re
import xml.etree.ElementTree as ET

from .. import config
from ..client import DataClient, DataUnavailable, clean_rows

OK_CODES = {"00", "0", "INFO-000", None}
NO_DATA_CODES = {"03", "3", "003", "INFO-200"}


def _no_data(code: str | None, msg: str | None) -> bool:
    """데이터 없음은 오류가 아니라 0건이다. (복지 API는 'NO DATA FOUND' 를 다른 코드로 준다: 2026-12-01 확인)"""
    return code in NO_DATA_CODES or "NO DATA" in (msg or "").upper()


def _key() -> dict:
    return {"serviceKey": config.data_go_kr_key()}


def _as_list(items) -> list[dict]:
    if items in (None, "", []):
        return []
    if isinstance(items, dict):
        inner = items.get("item", items)
        return clean_rows(inner if isinstance(inner, list) else [inner])
    if isinstance(items, list):
        return clean_rows(items)
    return []


def _json_items(text: str, source: str) -> list[dict]:
    try:
        data = json.loads(text)
    except json.JSONDecodeError as e:
        # 키 오류 등은 XML로 오는 경우가 많다
        raise DataUnavailable(source, _xml_error(text) or "응답 형식 오류") from e
    root = data.get("response", data) if isinstance(data, dict) else None
    if not isinstance(root, dict):
        raise DataUnavailable(source, "응답 형식 오류")
    header = root.get("header") if isinstance(root.get("header"), dict) else {}
    code = header.get("resultCode")
    if isinstance(code, (dict, list)):
        raise DataUnavailable(source, "응답 형식 오류")
    code = None if code is None else str(code)  # 기관에 따라 숫자 0 으로 오기도 한다
    msg = header.get("resultMsg")
    msg = msg.strip() if isinstance(msg, str) else ""
    if code not in OK_CODES:
        if _no_data(code, msg):
            return []
        raise DataUnavailable(source, msg or f"오류 코드 {code}")
    body = root.get("body") if isinstance(root.get("body"), dict) else {}
    return _as_list(body.get("items"))


def _xml_error(text: str) -> str | None:
    try:
        root = ET.fromstring(text)
    except ET.ParseError:
        return None
    msg = root.findtext(".//returnAuthMsg") or root.findtext(".//resultMsg")
    return msg


def _xml_root(text: str, source: str) -> ET.Element:
    try:
        root = ET.fromstring(text)
    except ET.ParseError as e:
        raise DataUnavailable(source, "응답 형식 오류") from e
    # 키 미등록·인증 오류는 resultCode 없이 OpenAPI_ServiceResponse/cmmMsgHeader 로 온다
    if root.tag == "OpenAPI_ServiceResponse" or root.find(".//cmmMsgHeader") is not None:
        raise DataUnavailable(source, root.findtext(".//returnAuthMsg") or root.findtext(".//errMsg") or "인증 오류")
    return root


def _xml_items(text: str, source: str, item_tag: str) -> list[dict]:
    root = _xml_root(text, source)
    code = root.findtext(".//resultCode")
    if code not in OK_CODES:
        msg = root.findtext(".//resultMessage") or root.findtext(".//resultMsg")
        if _no_data(code, msg):
            return []
        raise DataUnavailable(source, msg or f"오류 코드 {code}")
    out = []
    for el in root.iter(item_tag):
        out.append({child.tag: (child.text or "").strip() for child in el})
    return out


# --- 에어코리아 -------------------------------------------------------------
def air_realtime(client: DataClient, station: str) -> list[dict]:
    text = client.get("airkorea", config.AIRKOREA_REALTIME, {
        **_key(), "returnType": "json", "numOfRows": 100, "pageNo": 1,
        "stationName": station, "dataTerm": "DAILY", "ver": "1.0",
    }, check=lambda t: _json_items(t, "에어코리아"), hourly=True)
    return _json_items(text, "에어코리아")


def air_stations(client: DataClient, addr: str) -> list[dict]:
    """주소(예: '부산')로 측정소 목록. ver 1.1 은 dmX=경도, dmY=위도(측정소정보 기술문서 v1.2)."""
    text = client.get("airkorea", config.AIRKOREA_STATIONS, {
        **_key(), "returnType": "json", "numOfRows": 1000, "pageNo": 1, "addr": addr, "ver": "1.1",
    }, check=lambda t: _json_items(t, "에어코리아 측정소"))
    return _json_items(text, "에어코리아 측정소")


def air_forecast(client: DataClient, date_iso: str, code: str = "PM25") -> list[dict]:
    text = client.get("airkorea", config.AIRKOREA_FORECAST, {
        **_key(), "returnType": "json", "numOfRows": 100, "pageNo": 1,
        "searchDate": date_iso, "InformCode": code,
    }, check=lambda t: _json_items(t, "에어코리아 예보"), hourly=True)  # 05·11·17·23시에 새 발표
    return _json_items(text, "에어코리아 예보")


# --- 기상청 -----------------------------------------------------------------
def kma_forecast(client: DataClient, date_iso: str, nx: int, ny: int) -> list[dict]:
    """기준일 05시 발표 단기예보(그날 아침 7시에 볼 수 있는 가장 최신 발표). 오늘 새벽엔 전날 23시 발표."""
    # 저장본을 재생할 때는 지금 시각과 상관없이 저장해 둔 05시 발표를 쓴다
    base_date, base_time = (config.ymd(date_iso), "0500") if client.replaying else config.kma_base(date_iso)
    text = client.get("kma", config.KMA_VILAGE_FCST, {
        **_key(), "dataType": "JSON", "numOfRows": 1000, "pageNo": 1,
        "base_date": base_date, "base_time": base_time, "nx": nx, "ny": ny,
    }, check=lambda t: _json_items(t, "기상청 단기예보"))
    return _json_items(text, "기상청 단기예보")


def kma_warning_status(client: DataClient) -> list[dict]:
    """현재 발효 중인 특보 현황(기준일 아침에 저장해 재생)."""
    text = client.get("kma", config.KMA_WARNING_STATUS, {
        **_key(), "dataType": "JSON", "numOfRows": 10, "pageNo": 1,
    }, check=lambda t: _json_items(t, "기상청 특보"), hourly=True)  # 특보는 하루 중에도 새로 발표된다
    return _json_items(text, "기상청 특보")


# --- 식약처 -----------------------------------------------------------------
# 식약처 약 검색어에 있으면 서버가 'System Error'를 내는 글자(2026-12-02 실제 점검: '%' 9건, 작은따옴표 1건)
_BAD_QUERY_CHARS = re.compile(r"[%'’‘]")


def _drug_query(name: str) -> str:
    """식약처 약 검색어로 보낼 이름. 이름에 '%'나 작은따옴표가 있으면 식약처 서버가 'System Error'를 낸다
    (2026-12-02 실제 400개 점검: 실패 9건이 모두 '1%', '0.7%' 같은 이름). 검색은 이름 일부로도 찾으므로
    '%'로 나뉜 조각 중 괄호 밖 글자가 가장 긴 조각만 보낸다
    ('라미실덤겔1%(테르비나핀)' → '라미실덤겔1', '5%포도당키트주사' → '포도당키트주사'). 고르는 일은 원래 이름으로 한다."""
    name = (name or "").strip()
    if not _BAD_QUERY_CHARS.search(name):
        return name
    parts = [p.strip() for p in _BAD_QUERY_CHARS.split(name)]
    best = max(parts, key=lambda p: len(re.sub(r"\([^()]*\)", "", p)))
    return best if len(re.sub(r"\([^()]*\)", "", best)) >= 2 else _BAD_QUERY_CHARS.sub("", name)


def easy_drug(client: DataClient, name: str) -> list[dict]:
    name = _drug_query(name)
    text = client.get("mfds", config.EASY_DRUG, {
        **_key(), "type": "json", "numOfRows": 20, "pageNo": 1, "itemName": name,
    }, check=lambda t: _json_items(t, "식약처 e약은요"))
    return _json_items(text, "식약처 e약은요")


def drug_permit(client: DataClient, name: str) -> list[dict]:
    name = _drug_query(name)
    text = client.get("mfds", config.DRUG_PERMIT, {
        **_key(), "type": "json", "numOfRows": 100, "pageNo": 1, "item_name": name,  # 상표만 물으면 20건을 넘는 일이 많다
    }, check=lambda t: _json_items(t, "식약처 허가정보"))
    return _json_items(text, "식약처 허가정보")


DUR_OPS = {
    "병용금기": "getUsjntTabooInfoList03",
    "노인주의": "getOdsnAtentInfoList03",
    "특정연령대금기": "getSpcifyAgrdeTabooInfoList03",
    "효능군중복": "getEfcyDplctInfoList03",
}


def dur(client: DataClient, kind: str, item_name: str | None, rows: int = 100) -> list[dict]:
    """item_name 이 None 이면 조건 없이 앞쪽 몇 건(점검용: 제품명이 어떤 모양인지 보려고)."""
    params = {**_key(), "type": "json", "numOfRows": rows, "pageNo": 1}
    if item_name:
        params["itemName"] = _drug_query(item_name)
    text = client.get("mfds", f"{config.DUR_BASE}/{DUR_OPS[kind]}", params,
                      check=lambda t: _json_items(t, f"식약처 DUR({kind})"))
    return _json_items(text, f"식약처 DUR({kind})")


# --- 복지 (XML) ---------------------------------------------------------------
def welfare_central(client: DataClient, life: str | None, target: str | None, age: int | None) -> list[dict]:
    params = {**_key(), "callTp": "L", "pageNo": 1, "numOfRows": 100, "srchKeyCode": "003"}
    if life:
        params["lifeArray"] = life
    if target:
        params["trgterIndvdlArray"] = target
    if age is not None:
        params["age"] = age
    text = client.get("welfare", config.WELFARE_CENTRAL_LIST, params, check=lambda t: _xml_items(t, "중앙부처복지서비스", "servList"))
    return _xml_items(text, "중앙부처복지서비스", "servList")


def welfare_local(client: DataClient, ctpv: str, sgg: str, life: str | None, target: str | None,
                  age: int | None) -> list[dict]:
    params = {**_key(), "pageNo": 1, "numOfRows": 100, "ctpvNm": ctpv}
    if sgg:  # 세종처럼 시·군·구가 없는 곳은 시·도로만 찾는다
        params["sggNm"] = sgg
    if life:
        params["lifeArray"] = life
    if target:
        params["trgterIndvdlArray"] = target
    if age is not None:
        params["age"] = age
    text = client.get("welfare", config.WELFARE_LOCAL_LIST, params, check=lambda t: _xml_items(t, "지자체복지서비스", "servList"))
    return _xml_items(text, "지자체복지서비스", "servList")


def _welfare_detail(text: str) -> dict:
    root = _xml_root(text, "지자체복지서비스")
    code = root.findtext(".//resultCode")
    if code not in OK_CODES:
        raise DataUnavailable("지자체복지서비스", root.findtext(".//resultMessage") or f"오류 코드 {code}")
    # 상세는 최상위 바로 아래에 항목이 나열된다
    node = root.find(".//wantedDtl")
    if node is None:
        node = root
    return {child.tag: (child.text or "").strip() for child in node if len(child) == 0}


def welfare_local_detail(client: DataClient, serv_id: str) -> dict:
    text = client.get("welfare", config.WELFARE_LOCAL_DETAIL, {**_key(), "servId": serv_id}, check=_welfare_detail)
    return _welfare_detail(text)


# --- 특일 -------------------------------------------------------------------
def holidays(client: DataClient, year: int, month: int) -> list[dict]:
    text = client.get("kasi", config.HOLIDAY, {
        **_key(), "_type": "json", "numOfRows": 50, "solYear": year, "solMonth": f"{month:02d}",
    }, check=lambda t: _json_items(t, "특일 정보"))
    return _json_items(text, "특일 정보")
