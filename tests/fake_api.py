"""오프라인 테스트용 가짜 기관 응답. 실제 응답 모양을 흉내 낸 것이라, 실제 키로 한 번 더 확인해야 한다."""
from __future__ import annotations

import json


def _neis(service, rows):
    if not rows:
        return json.dumps({"RESULT": {"CODE": "INFO-200", "MESSAGE": "해당하는 데이터가 없습니다."}}, ensure_ascii=False)
    return json.dumps({service: [{"head": [{"list_total_count": len(rows)}, {"RESULT": {"CODE": "INFO-000"}}]},
                                 {"row": rows}]}, ensure_ascii=False)


def _dgk(items):
    return json.dumps({"response": {"header": {"resultCode": "00", "resultMsg": "NORMAL SERVICE."},
                                    "body": {"items": items, "totalCount": len(items) if isinstance(items, list) else 1}}},
                      ensure_ascii=False)


def _dgk_flat(items):
    """식약처 API처럼 header/body 가 최상위에 있는 모양."""
    return json.dumps({"header": {"resultCode": "00"}, "body": {"items": items, "totalCount": len(items)}}, ensure_ascii=False)


# 허가정보 08 버전 실제 응답 모양(2026-12-01 확인): 성분은 ITEM_INGR_NAME 에 영어로, '/' 로 구분
PERMIT = {
    "판콜에이": "Acetaminophen/Anhydrous Caffeine/Chlorpheniramine Maleate/Guaifenesin/Pentoxyverine Citrate/Phenylephrine Hydrochloride",
    "울트라셋이알서방정": "Acetaminophen/Acetaminophen/Tramadol Hydrochloride/Tramadol Hydrochloride",
    # 실제 허가정보처럼 '밀리그람' 표기·괄호 성분이 붙은 이름으로 등록(가족 데이터는 '밀리그램'으로 적혀 있음)
    "노바스크정5밀리그람(암로디핀베실산염)": "Amlodipine Besylate",
    "다이아벡스정500밀리그램": "Metformin Hydrochloride",
    "리피토정10밀리그램": "Atorvastatin Calcium Hydrate",
    "아스피린프로텍트정100밀리그람": "Aspirin",
}


SCHOOLS = [
    {"SD_SCHUL_CODE": "7000001", "SCHUL_NM": "테스트초등학교", "SCHUL_KND_SC_NM": "초등학교",
     "ORG_RDNMA": "서울특별시 강남구 테스트로 1"},
    {"SD_SCHUL_CODE": "7000002", "SCHUL_NM": "마포테스트초등학교", "SCHUL_KND_SC_NM": "초등학교",
     "ORG_RDNMA": "서울특별시 마포구 테스트로 2"},
    {"SD_SCHUL_CODE": "7000003", "SCHUL_NM": "테스트학교", "SCHUL_KND_SC_NM": "특수학교",
     "ORG_RDNMA": "서울특별시 종로구 테스트로 3"},
]


# 이름으로 찾는 전국 학교(같은 이름이 부산·서울에 모두 있는 경우 포함)
NATION_SCHOOLS = [
    {"ATPT_OFCDC_SC_CODE": "C10", "SD_SCHUL_CODE": "7150001", "SCHUL_NM": "해운대초등학교", "SCHUL_KND_SC_NM": "초등학교",
     "LCTN_SC_NM": "부산광역시", "ORG_RDNMA": "부산광역시 해운대구 테스트로 1"},
    {"ATPT_OFCDC_SC_CODE": "C10", "SD_SCHUL_CODE": "7150002", "SCHUL_NM": "중앙초등학교", "SCHUL_KND_SC_NM": "초등학교",
     "LCTN_SC_NM": "부산광역시", "ORG_RDNMA": "부산광역시 중구 테스트로 2"},
    {"ATPT_OFCDC_SC_CODE": "B10", "SD_SCHUL_CODE": "7010002", "SCHUL_NM": "중앙초등학교", "SCHUL_KND_SC_NM": "초등학교",
     "LCTN_SC_NM": "서울특별시", "ORG_RDNMA": "서울특별시 성북구 테스트로 3"},
]

# 에어코리아 측정소(ver 1.1: dmX=경도, dmY=위도). 가장 가까운 곳은 점검 중이라 측정값이 없다
STATIONS = [
    {"stationName": "점검중", "addr": "부산 해운대구 우동", "mangName": "도시대기", "dmX": "129.1660", "dmY": "35.1600"},
    {"stationName": "좌동", "addr": "부산 해운대구 좌동", "mangName": "도시대기", "dmX": "129.1780", "dmY": "35.1690"},
    {"stationName": "해운대도로", "addr": "부산 해운대구", "mangName": "도로변대기", "dmX": "129.1659", "dmY": "35.1601"},
    {"stationName": "광복동", "addr": "부산 중구 광복동", "mangName": "도시대기", "dmX": "129.0300", "dmY": "35.0990"},
]


def fake_fetch(url: str, params: dict) -> str:
    p = params
    if "schoolInfo" in url:
        if p.get("SCHUL_NM") and not p.get("ATPT_OFCDC_SC_CODE"):
            return _neis("schoolInfo", [s for s in NATION_SCHOOLS if p["SCHUL_NM"] in s["SCHUL_NM"]])
        kind = p.get("SCHUL_KND_SC_NM")
        return _neis("schoolInfo", [s for s in SCHOOLS if not kind or s["SCHUL_KND_SC_NM"] == kind])
    if "getMsrstnList" in url:
        return _dgk([s for s in STATIONS if s["addr"].startswith(p.get("addr", ""))])
    if "mealServiceDietInfo" in url:
        if not p.get("SD_SCHUL_CODE"):  # 실제 NEIS 도 학교 코드가 없으면 필수값 누락 오류
            return json.dumps({"RESULT": {"CODE": "ERROR-300", "MESSAGE": "필수 값이 누락되어 있습니다."}}, ensure_ascii=False)
        if p.get("MLSV_YMD") == "20261208":
            return _neis("mealServiceDietInfo", [{
                "MMEAL_SC_CODE": "2", "MMEAL_SC_NM": "중식", "MLSV_YMD": "20261208",
                "DDISH_NM": "현미밥 <br/>쇠고기미역국 (5.6.16.)<br/>땅콩멸치볶음 (4.5.13.)<br/>배추김치 (9.)<br/>우유 (2.)"}])
        return _neis("mealServiceDietInfo", [])
    if "SchoolSchedule" in url:
        # 실제 모양(2026-12-02 구미 옥계중): 12/29 방학식, 12/30 겨울방학
        events = {"20261229": [{"AA_YMD": "20261229", "EVENT_NM": "방학식", "SBTR_DD_SC_NM": "해당없음"}],
                  "20261230": [{"AA_YMD": "20261230", "EVENT_NM": "겨울방학", "SBTR_DD_SC_NM": "휴업일"}]}
        return _neis("SchoolSchedule", events.get(p.get("AA_YMD"), []))
    if "getRestDeInfo" in url:
        if p.get("solMonth") == "12":
            return _dgk({"item": {"dateKind": "01", "dateName": "기독탄신일", "isHoliday": "Y", "locdate": 20261225}})
        return _dgk("")
    if "getMsrstnAcctoRltmMesureDnsty" in url:
        if p.get("stationName") == "점검중":
            return _dgk([])
        return _dgk([
            {"dataTime": "2026-12-08 08:00", "pm10Value": "90", "pm25Value": "60"},
            {"dataTime": "2026-12-08 07:00", "pm10Value": "45", "pm25Value": "22"},
            {"dataTime": "2026-12-08 06:00", "pm10Value": "40", "pm25Value": "18"},
        ])
    if "getMinuDustFrcstDspth" in url:
        return _dgk([{"informCode": "PM25", "informGrade": "서울 : 보통", "dataTime": "2026-12-08 05시 발표",
                      "informData": "2026-12-09"},
                     {"informCode": "PM10", "informGrade": "서울 : 좋음", "dataTime": "2026-12-08 05시 발표",
                      "informData": "2026-12-09"}])
    if "getVilageFcst" in url:
        items = []
        for t, tmp in (("0600", "-3"), ("0700", "-2"), ("1200", "3")):
            items.append({"fcstDate": "20261208", "fcstTime": t, "category": "TMP", "fcstValue": tmp})
            items.append({"fcstDate": "20261208", "fcstTime": t, "category": "POP", "fcstValue": "20"})
            items.append({"fcstDate": "20261208", "fcstTime": t, "category": "PTY", "fcstValue": "0"})
        items.append({"fcstDate": "20261208", "fcstTime": "0600", "category": "TMN", "fcstValue": "-4.0"})
        items.append({"fcstDate": "20261208", "fcstTime": "1500", "category": "TMX", "fcstValue": "4.0"})
        return _dgk({"item": items})
    if "getPwnStatus" in url:
        return _dgk({"item": [{"t6": "o 한파주의보 : 서울, 경기도(가평, 양평)\no 건조주의보 : 강원도(강릉)"}]})
    if "getDrugPrdtPrmsnInq" in url:
        name = p.get("item_name", "")
        rows = [{"ITEM_SEQ": str(i), "ITEM_NAME": k, "ITEM_INGR_NAME": v} for i, (k, v) in enumerate(PERMIT.items())
                if name.replace(" ", "") in k]
        if name == "판콜에이":
            rows.append({"ITEM_SEQ": "99", "ITEM_NAME": "판콜에이내복액", "ITEM_INGR_NAME": PERMIT["판콜에이"]})
        return _dgk_flat(rows)
    if "getDrbEasyDrugList" in url:
        if p.get("itemName") == "판콜에이":
            return _dgk_flat([{"itemName": "판콜에이내복액", "efcyQesitm": "이 약은 감기의 제증상 완화에 사용합니다.",
                               "atpnQesitm": "다른 해열진통제와 함께 복용하지 마십시오."}])
        return _dgk_flat([])
    # DUR 실제 모양(2026-12-01): 제품명에 성분이 괄호로 붙고, 제품명 일부로 검색된다. 판콜에이 제품 행은 없다
    if "getOdsnAtentInfoList03" in url and "클로르페니라민" in (p.get("itemName") or ""):
        return _dgk_flat([{"ITEM_SEQ": "196000011", "ITEM_NAME": "페니라민정(클로르페니라민말레산염)",
                           "INGR_CODE": "D000893", "INGR_NAME": "클로르페니라민", "INGR_ENG_NAME": "Chlorpheniramine",
                           "PROHBT_CONTENT": None}])
    if "DURPrdlstInfoService03" in url:
        return _dgk_flat([])
    if "NationalWelfarelistV001" in url:
        life = p.get("lifeArray")
        names = {"002": ("WLF00000024", "아동수당", "만 9세 미만 아동에게 매월 수당 지급"),
                 "004": ("WLF00004661", "청년월세 지원", "무주택 청년의 월세 부담을 덜어 줍니다"),
                 "005": ("WLF00000100", "국민내일배움카드", "직업훈련비 지원"),
                 "006": ("WLF00000200", "기초연금", "만 65세 이상 어르신 연금")}
        sid, nm, dg = names.get(life, ("WLF00009999", "기타 지원", "설명"))
        return (f"<wantedList><resultCode>0</resultCode><servList><servId>{sid}</servId><servNm>{nm}</servNm>"
                f"<jurMnofNm>보건복지부</jurMnofNm><servDgst>{dg}</servDgst><inqNum>100</inqNum>"
                f"<onapPsbltYn>Y</onapPsbltYn></servList></wantedList>")
    if "LcgvWelfarelist" in url:
        return ("<wantedList><resultCode>0</resultCode>"
                "<servList><servId>SGG001</servId><servNm>장애아동 돌봄 바우처</servNm><servDgst>돌봄 서비스 이용권</servDgst>"
                "<lastModYmd>20261205</lastModYmd><trgterIndvdlNmArray>장애인</trgterIndvdlNmArray>"
                "<ctpvNm>서울특별시</ctpvNm><sggNm>종로구</sggNm><inqNum>50</inqNum></servList>"
                "<servList><servId>SGG002</servId><servNm>오래된 지원</servNm><servDgst>예전 사업</servDgst><lastModYmd>20250101</lastModYmd>"
                "<inqNum>80</inqNum></servList></wantedList>")
    if "LcgvWelfaredetailed" in url:
        sid = p.get("servId")
        mod = "20261205" if sid == "SGG001" else "20250101"
        return (f"<wantedDtl><resultCode>0</resultCode><servId>{sid}</servId><lastModYmd>{mod}</lastModYmd>"
                f"<enfcBgngYmd>20260101</enfcBgngYmd><enfcEndYmd>20261231</enfcEndYmd>"
                f"<aplyMtdCn>주민센터 방문 신청</aplyMtdCn></wantedDtl>")
    raise AssertionError(f"예상하지 못한 호출: {url} {params}")
