"""우리집 돌봄 MCP 조회 도구 4개의 본체(아침 알림 설정은 briefing.py).

모든 판정은 여기서 공공데이터와 규칙으로 끝낸다. 에이전트(LLM)는 결과를 문장으로만 옮긴다.
각 도구는 같은 모양의 결과를 돌려준다:
  {family, as_of, data_basis, items:[{level, who, topic, text, source}], errors:[...]}
level 은 '위험' → '할 일' → '참고' 순서로 보여 준다.
"""
from __future__ import annotations

import datetime as dt
import os
import re
import time
from concurrent.futures import ThreadPoolExecutor, wait
from typing import Any

from . import config, families, regions
from .korean import josa
from .client import DataClient, DataUnavailable
from .rules import air_weather as aw
from .rules import allergy, medicine, welfare
from .sources import datagokr, neis

LEVEL_ORDER = {"위험": 0, "할 일": 1, "참고": 2}


class Report:
    def __init__(self, fam: dict, client: DataClient):
        self.fam, self.client = fam, client
        self.items: list[dict] = []
        self.errors: list[str] = []
        self.extra: dict[str, Any] = {}
        self._order = {m.get("name"): i for i, m in enumerate(fam.get("members", []))}

    def add(self, level: str, who: str, topic: str, text: str, source: str, **more):
        self.items.append({"level": level, "who": who, "topic": topic, "text": text, "source": source, **more})

    def fail(self, err: Exception, what: str):
        if isinstance(err, DataUnavailable):
            noun = what if what.endswith("정보") else f"{what} 정보"
            msg = f"지금 {noun}를 가져올 수 없어요({err.reason}). 이 항목만 빼고 안내합니다."
        else:
            msg = f"{what}: {err}"
        if msg not in self.errors:  # 구성원마다 같은 오류가 반복되면 한 번만
            self.errors.append(msg)

    def done(self) -> dict:
        items = sorted(self.items, key=lambda i: (LEVEL_ORDER.get(i["level"], 9),
                                                   0 if i.get("new") else 1,
                                                   self._order.get((i.get("members") or [i["who"]])[0], 99),
                                                   i["topic"]))
        return {"family": self.fam.get("name"), "as_of": self.client.as_of,
                "data_basis": self.client.source_note(), "items": items,
                "errors": self.errors, **self.extra}


def _default_client(date_iso: str) -> DataClient:
    return DataClient(date_iso)


# 테스트에서 가짜 응답을 넣을 수 있게 바꿀 수 있는 생성 함수
CLIENT_FACTORY = _default_client


def _client(as_of: str | None) -> DataClient:
    return CLIENT_FACTORY(config.parse_date(as_of))


def _day_word(client: DataClient) -> str:
    """문장 속 날짜: 오늘 실시간이면 '오늘', 기준일 저장본·다른 날짜면 '12월 8일'(내일을 물었는데 '오늘'이라 하지 않게)."""
    if client.as_of == config.today_kst() and not client.replaying:
        return "오늘"
    d = dt.date.fromisoformat(client.as_of)
    return f"{d.month}월 {d.day}일"


def _morning_hour(client: DataClient) -> int:
    """기준일 저장본·다른 날짜는 아침 7시 값. 오늘 실시간은 지금 시각(as_of 를 오늘로 적어 넘겼든 비웠든 같게)."""
    if client.replaying or client.as_of != config.today_kst():
        return config.MORNING_HOUR
    return max(dt.datetime.now(config.KST).hour, 1)


# ---------------------------------------------------------------------------
# 1. 급식 알레르기 도구
# ---------------------------------------------------------------------------
def _holiday_name(client: DataClient, date_iso: str) -> str | None:
    d = dt.date.fromisoformat(date_iso)
    if d.weekday() >= 5:
        return "주말"
    rows = datagokr.holidays(client, d.year, d.month)
    for r in rows:
        if str(r.get("locdate")) == config.ymd(date_iso) and r.get("isHoliday") == "Y":
            name = (r.get("dateName") or "").strip()
            return f"{name} 공휴일" if name else "공휴일"
    return None


def _unknown_allergy(rep: Report, m: dict, unknown: list[str], topic: str) -> None:
    """표시 대상 19종이 아닌 알레르기는 '없어요'라고 하지 않고 직접 확인하도록 알린다."""
    if unknown:
        names = ", ".join(unknown)
        rep.add("할 일", m["name"], topic,
                f"{names}{josa(names, '은/는')} 알레르기 표시 대상(19종)이 아니라 메뉴 이름만으로는 확인할 수 없어요. 재료를 직접 확인해 주세요.",
                "식약처 알레르기 표시 대상 목록")


def check_school_meal(as_of: str | None = None, family_id: int | None = None,
                      members: list[dict] | None = None, member_name: str | None = None,
                      pasted_menu: str | None = None, region: dict | None = None) -> dict:
    fam = families.resolve(family_id, members, region)
    client = _client(as_of)
    rep = Report(fam, client)
    date = client.as_of
    day = _day_word(client)
    targets = families.find_member(fam, member_name)

    if pasted_menu:
        allergic = [m for m in targets if m.get("allergies")]
        if not allergic:
            rep.extra["note"] = "알레르기 정보가 있는 구성원이 없어요. 누구의 어떤 알레르기를 확인할지 알려 주세요."
        for m in allergic:
            known, unknown = allergy.split_known(m["allergies"])
            _unknown_allergy(rep, m, unknown, "식단(붙여넣기)")
            if not known:
                continue
            hits, clear = allergy.pasted_menu_hits(pasted_menu, known)
            for h in hits:
                names = "·".join(h["allergens"])
                rep.add("위험", m["name"], "식단(붙여넣기)",
                        f"‘{h['dish']}’에 {names}{josa(names, '이/가')} 들어갈 수 있어요. 선생님께 재료를 확인해 주세요.",
                        "식단표 + 식약처 알레르기 표시 대상 재료 사전", allergens=h["allergens"])
            if clear:
                # 메뉴 이름만으로는 양념·반죽 속 재료를 알 수 없으니 '해당 없음'이라고 단정하지 않는다
                rep.add("참고", m["name"], "식단(붙여넣기)",
                        f"{', '.join(clear)}: 메뉴 이름에는 {', '.join(known)} 관련 낱말이 보이지 않아요. "
                        "양념·반죽 속 재료는 이름만으로 알 수 없으니 선생님께 확인해 주세요.",
                        "식단표 + 식약처 알레르기 표시 대상 재료 사전")
        return rep.done()

    school_kids = [m for m in targets if m.get("school")]
    if not school_kids:
        rep.extra["note"] = "학교나 어린이집에 다니는 구성원이 없어요."
        return rep.done()

    try:
        off = _holiday_name(client, date)
    except DataUnavailable as e:
        off = None
        rep.fail(e, "공휴일")

    for m in school_kids:
        sch = m["school"]
        # 유치원·어린이집은 NEIS 급식 정보가 없다(이름만 넘겨도 학교 검색으로 보내지 않는다)
        if sch.get("type") == "daycare" or any(k in (sch.get("name") or "") for k in ("어린이집", "유치원")):
            # 알레르기가 있는 아이인데 식단을 확인하지 못했으면 '위험 없음'으로 보이지 않게 할 일로 올린다
            rep.add("할 일" if m.get("allergies") else "참고", m["name"], "급식",
                    "어린이집·유치원 식단은 공개된 급식 API가 없어요. 받은 식단표를 붙여넣어 주시면 알레르기 재료를 확인할게요.",
                    "안내")
            continue
        if off:
            rep.add("참고", m["name"], "급식", f"{off}{josa(off, '이라/라')} 급식이 없어요.", "한국천문연구원 특일 정보")
            continue
        if not sch.get("code"):
            if not sch.get("name"):
                rep.errors.append(f"{m['name']}의 학교 이름을 알려 주세요.")
                continue
            try:  # 전국 어느 학교든 이름으로 찾는다(같은 이름이 여러 곳이면 사는 지역으로 좁힘)
                sch = {**sch, **regions.pick_school(neis.find_school(client, sch["name"]), sch["name"], fam.get("region"))}
            except regions.RegionError as e:
                rep.errors.append(f"{m['name']}: {e}")
                continue
            except DataUnavailable as e:
                rep.fail(e, "학교 정보")
                continue
        # 학교 이름을 함께 보여 줘야 어느 학교 결과인지 안다('옥계중' 검색 → '옥계중학교')
        school = sch.get("name") or "학교"
        schedule_ok = True
        try:
            events = neis.schedule(client, sch["atpt"], sch["code"], date)
        except DataUnavailable as e:
            events, schedule_ok = [], False
            rep.fail(e, "학사일정")
        # '방학식'·'방학식 및 졸업식'은 학교에 가는 날이므로 쉬는 날로 보지 않는다(2026-12-02 구미 옥계중 학사일정에서 확인)
        closed = [e for e in events if e.get("SBTR_DD_SC_NM") == "휴업일"
                  or ("방학" in (e.get("EVENT_NM") or "") and "방학식" not in (e.get("EVENT_NM") or ""))]
        shown = 0
        for e in events:
            name = (e.get("EVENT_NM") or "").strip()
            if name and name != "해당없음":
                rep.add("참고", m["name"], "학사일정", f"{school}: {day} 학교 일정은 {name}", "NEIS 학사일정", school=school)
                shown += 1
        if schedule_ok and not shown:  # 줄이 없으면 오류로 오해할 수 있어 '없음'도 알린다
            rep.add("참고", m["name"], "학사일정", f"{school}: {day} NEIS에 올라온 학교 일정은 없어요.", "NEIS 학사일정",
                    school=school)
        # 식단을 먼저 본다: 학사일정에 쉬는 날로 적혀 있어도 식단이 올라와 있으면 그 식단이 맞다
        try:
            meal = neis.lunch(client, sch["atpt"], sch["code"], date)
        except DataUnavailable as e:
            if not closed:
                rep.fail(e, "급식")
                continue
            meal = None
        if meal is None and closed:
            why = (closed[0].get("EVENT_NM") or "").strip() or "휴업일"
            rep.add("참고", m["name"], "급식", f"{school}: {day}은 {why}{josa(why, '이라/라')} 급식이 없어요.", "NEIS 학사일정",
                    school=school)
            continue
        if meal is None:
            allergic = bool(m.get("allergies"))
            rep.add("할 일" if allergic else "참고", m["name"], "급식",
                    f"{school}: 학교가 아직 이날 식단을 올리지 않았어요."
                    + (" 알레르기 확인을 하지 못했으니 학교 식단표를 직접 확인해 주세요." if allergic else ""),
                    "NEIS 급식식단정보", school=school)
            continue
        dishes = allergy.parse_neis_dishes(meal.get("DDISH_NM", ""))
        rep.add("참고", m["name"], "급식", f"{school} {day} 급식: " + ", ".join(d["name"] for d in dishes),
                "NEIS 급식식단정보", dishes=dishes, school=school)
        known, unknown = allergy.split_known(m.get("allergies") or [])
        _unknown_allergy(rep, m, unknown, "급식 알레르기")
        if known:
            hits = allergy.school_meal_hits(dishes, known)
            for h in hits:
                rep.add("위험", m["name"], "급식 알레르기",
                        f"{day} 급식 ‘{h['dish']}’에 {', '.join(h['allergens'])}{josa(h['allergens'][-1], '이/가')} 들어 있어요. 도시락이나 대체식을 챙겨 주세요.",
                        "NEIS 급식식단정보(알레르기 번호)", allergens=h["allergens"])
            if not hits:
                rep.add("참고", m["name"], "급식 알레르기",
                        f"{day} 급식에는 {', '.join(known)} 표시 메뉴가 없어요.", "NEIS 급식식단정보(알레르기 번호)")
    return rep.done()


# ---------------------------------------------------------------------------
# 2. 공기·날씨 도구
# ---------------------------------------------------------------------------
def _stations(client: DataClient, reg: dict) -> list[str]:
    """측정소 이름 후보. 테스트 가족처럼 정해져 있으면 그것만, 아니면 시군구청에서 가까운 순서로 3곳.

    가장 가까운 측정소가 점검 중이라 값이 없으면 다음 측정소를 쓴다.
    """
    if reg.get("station"):
        return [reg["station"]]
    found: list[dict] = []
    for addr in reg.get("air_addr") or []:
        found += datagokr.air_stations(client, addr)
    near = regions.nearest_stations(found, reg["lat"], reg["lon"])
    if not near:
        raise DataUnavailable("에어코리아 측정소", f"{reg.get('ctpv', '')} 측정소 목록이 비어 있어요")
    return [n["station"] for n in near]


class _Done(Exception):
    pass


def _air_forecast(client: DataClient, rep: Report, fam: dict, reg: dict, date: str) -> None:
    """내일·모레 미세먼지: 에어코리아 대기질 예보(오늘·어제 발표 중 가장 최근)로 등급을 본다."""
    today = config.today_kst()
    yesterday = (dt.date.fromisoformat(today) - dt.timedelta(days=1)).isoformat()
    rows: list[dict] = []
    for day in (today, yesterday):
        for code in ("PM10", "PM25"):
            rows += datagokr.air_forecast(client, day, code)
    g = aw.forecast_grade(rows, date, reg.get("ctpv", ""))
    if g is None:
        rep.errors.append("그날 미세먼지 예보가 아직 없어요. 에어코리아 예보는 보통 내일·모레까지 나와요.")
        return
    src = f"에어코리아 대기질 예보({g['issued']})"
    level, _, text = aw.air_advice(g["grade"], False)
    rep.add(level, "가족", "대기질", f"{g['by']} 예보 {aw.GRADES[g['grade']]}. {text}", src,
            grade=aw.GRADES[g["grade"]], forecast=True)
    for m in fam["members"]:
        if aw.is_sensitive(m):
            lv, eg, t = aw.air_advice(g["grade"], True)
            cond = "·".join(aw.sensitive_conditions(m))
            rep.add(lv, m["name"], "대기질(질환 기준)",
                    f"{cond}{josa(cond, '이/가')} 있어 한 단계 엄격하게 봤어요(예보 {aw.GRADES[g['grade']]} → {aw.GRADES[eg]} 기준). {t}",
                    src + " + 질환별 기준", grade=aw.GRADES[eg], forecast=True)


def check_air_weather(as_of: str | None = None, family_id: int | None = None,
                      members: list[dict] | None = None, region: dict | None = None) -> dict:
    fam = families.resolve(family_id, members, region)
    client = _client(as_of)
    rep = Report(fam, client)
    reg = fam.get("region") or {}
    date, hour = client.as_of, _morning_hour(client)
    if not (reg.get("station") or reg.get("lat")):
        raise ValueError("사는 지역(시·도와 시·군·구)을 알려 주세요. 예) 부산광역시 해운대구")

    future = date > config.today_kst() and not client.replaying
    try:
        if future:  # 아직 측정값이 없는 날은 에어코리아 대기질 예보로 본다
            _air_forecast(client, rep, fam, reg, date)
            raise _Done
        g, station = None, None
        for station in _stations(client, reg):
            row = aw.pick_morning(datagokr.air_realtime(client, station), date, hour)
            g = aw.base_grade(row) if row else None
            if g is not None:
                break
        if g is None:
            rep.errors.append("이 시각 미세먼지 측정값이 없어요.")
        else:
            src = f"에어코리아 {station} 측정소 {g['time']}"
            level, _, text = aw.air_advice(g["grade"], False)
            rep.add(level, "가족", "대기질",
                    f"{g['by']} {aw.GRADES[g['grade']]}(미세먼지 {g['pm10']:g}, 초미세먼지 {g['pm25']:g}㎍/㎥). {text}"
                    if g["pm10"] is not None and g["pm25"] is not None else f"{g['by']} {aw.GRADES[g['grade']]}. {text}",
                    src, grade=aw.GRADES[g["grade"]])
            for m in fam["members"]:
                if aw.is_sensitive(m):
                    lv, eg, t = aw.air_advice(g["grade"], True)
                    cond = "·".join(aw.sensitive_conditions(m))
                    rep.add(lv, m["name"], "대기질(질환 기준)",
                            f"{cond}{josa(cond, '이/가')} 있어 한 단계 엄격하게 봤어요({aw.GRADES[g['grade']]} → {aw.GRADES[eg]} 기준). {t}",
                            src + " + 질환별 기준", grade=aw.GRADES[eg])
    except _Done:
        pass
    except DataUnavailable as e:
        rep.fail(e, "미세먼지")

    try:
        s = aw.forecast_summary(datagokr.kma_forecast(client, date, reg["nx"], reg["ny"]), date, hour)
        if s:
            temp = s["tmp_morning"] if s["tmp_morning"] is not None else s["tmn"]
            wear = aw.clothing(temp)
            # 실시간으로 오후에 물으면 그 시각 기온이므로 '아침'이라고 하지 않는다
            when = "아침" if hour <= 9 else "지금"
            parts = [f"{when} {temp:g}도"] if s["tmp_morning"] is not None else []
            if s["tmn"] is not None and s["tmx"] is not None:
                parts.append(f"최저 {s['tmn']:g}도·최고 {s['tmx']:g}도")
            if wear:
                rep.add("참고", "가족", "옷차림", (", ".join(parts) + ". " if parts else "") + wear, "기상청 단기예보")
            rain = aw.rain_advice(s)
            if rain:
                rep.add("할 일", "가족", "비·눈", rain, "기상청 단기예보")
        elif future:
            rep.errors.append("기상청 단기예보는 오늘부터 사흘 뒤까지만 있어요. 그 뒤 날짜는 날씨를 볼 수 없어요.")
    except DataUnavailable as e:
        rep.fail(e, "날씨 예보")

    if client.replaying or date == config.today_kst():
        try:
            rows = datagokr.kma_warning_status(client)
            text = "\n".join(str(r.get("t6", "")) for r in rows)
            for w in aw.parse_warnings(text, reg.get("warn_area") or ""):
                who = [m["name"] for m in fam["members"]
                       if m.get("age") is not None and (m["age"] >= 65 or m["age"] <= 12)]
                level = "참고" if w["kind"] in aw.MILD_WARNINGS else "위험"
                rep.add(level, "가족", "기상특보", f"{w['name']} 발효 중. {w['advice']}", "기상청 기상특보",
                        affects=who)
        except DataUnavailable as e:
            rep.fail(e, "기상특보")
    return rep.done()


# ---------------------------------------------------------------------------
# 3. 일반약 병용 확인 도구
# ---------------------------------------------------------------------------
def _permit_rows(client: DataClient, name: str) -> tuple[dict | None, list[dict], str]:
    """이름 표기가 조금 달라도 찾는다(밀리그램/밀리그람, 용량 띄어쓰기 등). 첫 검색에서 찾으면 더 부르지 않는다.

    (고른 제품, 그 검색어로 받은 제품 목록, 검색어)를 돌려준다. 목록은 같은 상표의 다른 제품을 알리는 데 쓴다.
    """
    err = None
    for q in medicine.search_variants(name):
        try:
            rows = datagokr.drug_permit(client, q)
            hit = medicine.best_match(rows, q, "ITEM_NAME")
        except DataUnavailable as e:  # 한 검색어에서 서버 오류가 나도 다른 쓰는 법으로 계속 찾아본다
            err = err or e
            continue
        if hit:
            return hit, rows, q
    if err:
        raise err
    return None, [], name


def _permit(client: DataClient, name: str) -> dict | None:
    return _permit_rows(client, name)[0]


_FORM_AFTER = re.compile(r"(\d|정|캡슐|연질|내복|시럽|건조시럽|액|산|과립|현탁|츄어블|서방|이알|ER|에스|S|플러스|콜드|$)", re.I)


def _same_brand_others(rows: list[dict], query: str, chosen: dict) -> list[str]:
    """같은 이름으로 시작하는 다른 허가 제품 가운데 성분이 다른 것(상표만 말했을 때 다른 제품일 수 있음)."""
    key = medicine.normalize_drug_name(query)
    mine = {medicine.base_name(i) for i in medicine.ingredients_of([chosen])}
    out = set()
    for r in rows:
        name = r.get("ITEM_NAME") or ""
        norm = medicine.normalize_drug_name(name)
        if not norm.startswith(key) or not _FORM_AFTER.match(norm[len(key):]):
            continue  # '판콜에이' 뒤가 '치…'처럼 이어지면 다른 상표다. 제형·함량이 이어질 때만 같은 상표로 본다
        ings = {medicine.base_name(i) for i in medicine.ingredients_of([r])}
        if ings and ings != mine:
            out.add(medicine.product_key(name))
    return sorted(out)


def _easy(client: DataClient, name: str, permit: dict | None) -> dict | None:
    """e약은요 설명. 띄어쓰기를 달리 쓴 이름, 허가정보에서 찾은 정식 제품명으로도 찾아본다."""
    tries = medicine.search_variants(name) + ([permit["ITEM_NAME"]] if permit and permit.get("ITEM_NAME") else [])
    err = None
    for q in dict.fromkeys(tries):
        try:
            hit = medicine.best_match(datagokr.easy_drug(client, q), q, "itemName")
        except DataUnavailable as e:
            err = err or e
            continue
        if hit:
            return hit
    if err and not permit:
        raise err
    return None


DUR_INGREDIENT_ROWS = 30


def _dur_by_ingredient(client: DataClient, kind: str, ingredient: str) -> list[dict]:
    """성분 기준 DUR 조회.

    2026-12-01 실제 호출로 확인한 것:
    - DUR 품목 목록의 제품명은 '페니라민정(클로르페니라민말레산염)'처럼 성분이 괄호 안에 붙고,
      itemName 은 제품명 일부만 맞아도 찾는다.
    - 판콜에이내복액 같은 복합 일반약은 노인주의 품목 목록에 없다(품목기준코드로도 0건).
    그래서 사려는 약의 각 성분을 한글 이름으로 검색하고, 그 성분 행만 골라 성분 단위로 판단한다.
    """
    ko = medicine.korean_ingredient(ingredient)  # 허가정보 성분은 영어라 한글 성분명으로 바꿔 찾는다
    if not ko:
        return []
    key = medicine.base_name(ko)
    rows = datagokr.dur(client, kind, ko, rows=DUR_INGREDIENT_ROWS)
    return [r for r in rows if medicine.base_name(r.get("INGR_NAME") or r.get("INGR_KOR_NAME") or "") == key]


def _ask_if_ambiguous(name: str) -> None:
    """'Ibuprofen'처럼 영어 이름에 맞는 허가 제품이 여럿이면 '찾을 수 없음'이 아니라 후보를 보여 주고 되묻는다."""
    cands = medicine.english_candidates(name)
    if len(cands) > 1:
        raise ValueError(f"‘{name}’에 맞는 허가 제품이 여러 개예요({', '.join(cands[:3])} 등). "
                         "상자에 적힌 제품 이름을 알려 주세요.")


def check_medicine(otc_name: str | None = None, member_name: str | None = None,
                   family_id: int | None = None, members: list[dict] | None = None,
                   as_of: str | None = None) -> dict:
    otc_name = (otc_name or "").strip() or None
    member_name = str(member_name or "").strip() or None
    # 영어만, 또는 한글·영어를 섞어 쓴 이름이면 찾은 국내 허가 제품명으로 바꿔 말하고 DUR 도 그 이름으로 찾는다
    asked_as = otc_name if otc_name and medicine._LATIN.search(otc_name) else None
    if otc_name and medicine.korean_name(otc_name):  # 'Tylenol' → '타이레놀'로 찾고 그렇게 말한다
        otc_name = medicine.korean_name(otc_name)
    elif otc_name:
        _ask_if_ambiguous(otc_name)
    if otc_name and not family_id and not members:
        # 가족 정보 없이 약만 물어도("판콜에이 무슨 약이야?") 약 설명과 DUR 주의는 알려 준다
        members = [{"name": member_name or "가족"}]
    fam = families.resolve(family_id, members)
    client = _client(as_of)
    rep = Report(fam, client)
    people = [m for m in families.find_member(fam, member_name) if m.get("medicines") or member_name]
    if otc_name and len(people) > 1:
        # 여러 사람의 약을 한데 섞어 비교하면 누구 약과 겹치는지 틀리게 말하게 된다
        raise ValueError(f"누가 드실 약인가요? 약을 드시는 가족: {families.labels(people)}")

    # 복용 중인 약 확인(이름이 실제 허가 품목인지)과 오늘 시간표
    rx_info: dict[str, dict] = {}
    for m in people:
        schedule: dict[str, list[str]] = {}
        for med in m.get("medicines", []):
            failed = False
            try:
                hit = _permit(client, med["name"])
            except DataUnavailable as e:
                rep.fail(e, "의약품 허가정보")
                hit, failed = None, True
            cands = medicine.english_candidates(med["name"]) if hit is None and not failed else []
            if len(cands) > 1:  # 'Ibuprofen'처럼 영어 이름에 맞는 제품이 여럿: 없는 약이 아니라 어느 것인지 묻는다
                rep.add("할 일", m["name"], "복용 약 확인",
                        f"‘{med['name']}’에 맞는 허가 제품이 여러 개예요({', '.join(cands[:3])} 등). "
                        "약 봉투에 적힌 제품 이름을 알려 주시면 함께 드시는 약과 겹치는지도 확인할게요.",
                        "식약처 의약품 제품 허가정보(영어 제품명)")
                continue
            if hit is None and not failed:
                # '혈압약'처럼 제품 이름이 아닌 말일 수 있어 위험이 아니라 할 일로 알린다
                rep.add("할 일", m["name"], "복용 약 확인",
                        f"‘{med['name']}’{josa(med['name'], '은/는')} 허가 제품 이름으로 찾지 못했어요. 약 봉투에 적힌 제품 이름을 알려 주시면 함께 드시는 약과 겹치는지도 확인할게요.",
                        "식약처 의약품 제품 허가정보")
                continue
            label = med["name"]
            if hit:
                if medicine._LATIN.search(label) and hit.get("ITEM_NAME"):  # 'Norvasc' → 'Norvasc(노바스크정5밀리그람)'
                    label = f"{label}({medicine.product_key(hit['ITEM_NAME'])})"
                rx_info[label] = {"row": hit, "ingredients": medicine.ingredients_of([hit]),
                                  "key": medicine.product_key(hit.get("ITEM_NAME") or med["name"]),
                                  "asked": med["name"]}
            for t in med.get("times", []):
                schedule.setdefault(t, []).append(label)
        if schedule and not otc_name:
            order = ["아침", "점심", "저녁", "자기 전"]
            text = " / ".join(f"{t}: {', '.join(schedule[t])}" for t in sorted(schedule, key=lambda x: order.index(x) if x in order else 9))
            rep.add("할 일", m["name"], "오늘 드실 약", text, "가족 프로필(복용 시간)")

    if not otc_name:
        return rep.done()

    who = people[0] if people else None
    who_name = who["name"] if who else "가족"
    who_age = who.get("age") if who else None
    try:
        permit, permit_rows, permit_q = _permit_rows(client, otc_name)
        easy = _easy(client, otc_name, permit)
    except DataUnavailable as e:
        rep.fail(e, "의약품")
        return rep.done()
    if permit is None and easy is None:
        hint = " 한글 제품명으로 알려 주세요." if re.fullmatch(r"[A-Za-z0-9 .\-]+", otc_name) else " 상자에 적힌 제품명을 다시 알려 주세요."
        rep.add("위험", who_name, "사려는 약", f"‘{otc_name}’{josa(otc_name, '은/는')} 찾을 수 없는 약이에요.{hint}",
                "식약처 의약품 제품 허가정보·e약은요")
        return rep.done()

    if asked_as and permit and permit.get("ITEM_NAME"):  # 영어로 물었으면 실제로 찾은 허가 제품명으로 말한다
        otc_name = medicine.product_key(permit["ITEM_NAME"])
    if asked_as and otc_name != asked_as:
        rep.add("참고", who_name, "약 이름", f"영어 이름 ‘{asked_as}’ → 국내 제품 ‘{otc_name}’{josa(otc_name, '으로/로')} 찾았어요.",
                "식약처 의약품 제품 허가정보(영어 제품명)")
    # DUR 품목 검색어: 사용자가 쓴 이름(일부·영어·섞어 쓴 이름)이 아니라 찾은 허가 제품명
    otc_key = medicine.product_key(permit["ITEM_NAME"]) if permit and permit.get("ITEM_NAME") else otc_name
    otc_ing = medicine.ingredients_of([permit]) if permit else []
    findings: list[str] = []

    # 어떤 허가 제품으로 확인했는지 밝힌다. 같은 상표에 성분이 다른 제품이 있으면 전체 이름으로 다시 묻게 한다.
    if permit and permit.get("ITEM_NAME") and not asked_as:
        found = medicine.product_key(permit["ITEM_NAME"])
        if medicine.normalize_drug_name(found) != medicine.normalize_drug_name(otc_name):
            others = _same_brand_others(permit_rows, permit_q, permit)
            if others:
                rep.add("할 일", who_name, "약 이름",
                        f"‘{otc_name}’ 이름의 제품이 여러 개이고 성분이 달라요. 이번에는 ‘{found}’ 기준으로 확인했어요. "
                        f"다른 제품({', '.join(others[:3])} 등)이면 상자에 적힌 전체 이름으로 다시 물어봐 주세요.",
                        "식약처 의약품 제품 허가정보")
            else:
                rep.add("참고", who_name, "약 이름",
                        f"‘{otc_name}’{josa(otc_name, '은/는')} 허가 제품 ‘{found}’ 기준으로 확인했어요.",
                        "식약처 의약품 제품 허가정보")

    # (1) 같은 주성분 중복
    for rx, info in rx_info.items():
        common = medicine.overlapping(otc_ing, info["ingredients"])
        if common:
            names = ", ".join(medicine.display_name(c) for c in common)
            msg = f"‘{otc_name}’{josa(otc_name, '과/와')} 드시는 ‘{rx}’에 같은 성분({names})이 들어 있어요. 함께 드시면 같은 성분을 겹쳐 드시게 돼요."
            rep.add("위험", who_name, "성분 중복", msg, "식약처 의약품 제품 허가정보(주성분)")
            findings.append(msg)

    # (2) DUR 병용금기 / 노인주의 / 연령금기 / 효능군 중복
    dur_failed = mix_cut = False
    try:
        rx_ings = {medicine.base_name(i) for info in rx_info.values() for i in info["ingredients"]}
        mix_rows = datagokr.dur(client, "병용금기", otc_key)
        mix_cut = len(mix_rows) >= 100  # 식약처는 한 번에 100건까지: 넘으면 일부만 본 것
        for r in mix_rows:
            mix_item = (r.get("MIXTURE_ITEM_NAME") or "").replace(" ", "")
            # 허가정보 성분은 영어, DUR 는 한글·영어 둘 다 준다(2026-12-01 확인)
            mix_ings = {medicine.base_name(r.get(f) or "") for f in ("MIXTURE_INGR_KOR_NAME", "MIXTURE_INGR_ENG_NAME")} - {""}
            rx_hit = next((rx for rx, info in rx_info.items()
                           if mix_item and any(n and (n in mix_item or mix_item in n)
                                  for n in {info["key"].replace(" ", ""), info["asked"].replace(" ", "")})), None)
            if rx_hit or (mix_ings & rx_ings):
                msg = f"병용금기: {r.get('INGR_KOR_NAME', '')} + {r.get('MIXTURE_INGR_KOR_NAME', '')}. {medicine.short(r.get('PROHBT_CONTENT', ''))}"
                rep.add("위험", who_name, "병용금기", msg, "식약처 DUR 병용금기")
                findings.append(msg)
        # 노인주의(65세 이상) · 특정연령대금기(19세 미만): 제품 기준으로 먼저, 없으면 성분 기준으로
        age_checks = []
        if who_age is not None and who_age >= 65:
            age_checks.append(("노인주의", "할 일", "DUR 노인주의 성분"))
        if who_age is not None and who_age < 19:
            age_checks.append(("특정연령대금기", "위험", "DUR 특정연령대 금기 성분"))
        for kind, level, label in age_checks:
            flagged: dict[str, tuple[str, str]] = {}  # 성분(기본형) → (분류, 주의 내용)

            def judge(row: dict, this_product: bool, kind=kind, level=level) -> tuple[str, str] | None:
                content = medicine.short(row.get("PROHBT_CONTENT") or "")
                if kind != "특정연령대금기":
                    return level, content
                # 연령 금기는 그 행의 나이 기준과 드실 분의 나이를 대조한다(17세에게 '12세 미만' 금기를 띄우지 않음)
                rule = medicine.age_rule_text(row)
                hit = medicine.age_rule_applies(rule, who_age)
                if hit is False:
                    return None
                if hit and this_product:  # 이 제품이 이 나이에 금기
                    return "위험", content
                # 나이 기준을 못 읽었거나, 같은 성분의 다른 제품(제형) 기준이면 단정하지 않는다
                return "할 일", (content + " 제품·제형에 따라 다를 수 있어 약사님께 나이를 말하고 확인해 주세요.").strip()

            for r in datagokr.dur(client, kind, otc_key)[:3]:
                got = judge(r, True)
                if got:
                    flagged.setdefault(medicine.base_name(r.get("INGR_NAME") or r.get("INGR_KOR_NAME") or ""), got)
            for ing in otc_ing:
                for r in _dur_by_ingredient(client, kind, ing):
                    got = judge(r, False)
                    if got:
                        flagged.setdefault(medicine.base_name(medicine.display_name(ing)), got)
                        break
            for ing, (lv, content) in sorted(flagged.items()):
                if not ing:
                    continue
                msg = f"‘{otc_name}’에 든 {medicine.topic_particle(ing)} {label}이에요." + (f" {content}" if content else "")
                rep.add(lv, who_name, kind, msg, f"식약처 DUR {kind}")
                findings.append(msg)

        # 효능군 중복: 제품 기준 + 성분 기준(같은 성분은 위 (1)에서 이미 알렸으므로 다른 성분끼리만)
        def effects_of(ing: str) -> set[str]:
            return {r.get("EFFECT_NAME") for r in _dur_by_ingredient(client, "효능군중복", ing) if r.get("EFFECT_NAME")}

        otc_eff = {r.get("EFFECT_NAME") for r in datagokr.dur(client, "효능군중복", otc_key) if r.get("EFFECT_NAME")}
        otc_ing_eff = {ing: effects_of(ing) for ing in otc_ing}
        for rx, info in rx_info.items():
            pairs: dict[str, str] = {}
            rx_eff = {r.get("EFFECT_NAME") for r in datagokr.dur(client, "효능군중복", info["key"]) if r.get("EFFECT_NAME")}
            for eff in otc_eff & rx_eff:
                pairs.setdefault(eff, "")
            for ri in info["ingredients"]:
                r_eff = effects_of(ri)
                for oi, o_eff in otc_ing_eff.items():
                    if medicine.base_name(oi) == medicine.base_name(ri):
                        continue
                    for eff in o_eff & r_eff:
                        pairs.setdefault(eff, f"{medicine.display_name(oi)}·{medicine.display_name(ri)}")
            for eff, why in sorted(pairs.items()):
                msg = f"‘{otc_name}’{josa(otc_name, '과/와')} ‘{rx}’{josa(rx, '은/는')} 같은 효능군({eff})이에요." + (f" ({why})" if why else "")
                rep.add("할 일", who_name, "효능군 중복", msg, "식약처 DUR 효능군중복")
                findings.append(msg)
    except DataUnavailable as e:
        rep.fail(e, "DUR")
        dur_failed = True

    gaps: list[str] = []
    if dur_failed:
        gaps.append("DUR(병용금기·주의 성분) 정보를 가져오지 못했어요")
    if not otc_ing:
        gaps.append("이 약의 성분 정보를 찾지 못해 성분 중복은 확인하지 못했어요")
    all_meds = [med["name"] for m in people for med in m.get("medicines", []) if med.get("name")]
    unverified = [n for n in dict.fromkeys(all_meds) if not any(k == n or k.startswith(f"{n}(") for k in rx_info)]
    unverified_gap = "복용 약 가운데 확인하지 못한 약이 있어요"
    if len(all_meds) > len(rx_info):
        gaps.append(unverified_gap)
    if mix_cut and rx_info:
        gaps.append("병용금기 목록이 길어 앞쪽 100건만 확인했어요")
    if who_age is None and rx_info:
        gaps.append("나이를 몰라 어르신·어린이 주의 성분은 확인하지 않았어요")
    # 확인하지 못한 복용 약은 약마다 '복용 약 확인' 할 일로 이미 알렸으니, 그것만 빠졌으면 같은 말을 한 번 더 하지 않는다
    if gaps and gaps != [unverified_gap]:  # 확인이 빠졌으면 '없었어요'라고 하지 않는다
        rep.add("할 일", who_name, "병용 확인",
                "확인이 끝나지 않았어요: " + " / ".join(gaps) + ". 살 때 약사님께 메모를 보여 주고 확인해 주세요.",
                "식약처 DUR·허가정보")
    elif not findings and not gaps:
        if rx_info:
            text = (f"확인한 범위(성분 중복, DUR 병용금기·노인주의·연령금기·효능군 중복)에서 "
                    f"‘{otc_name}’{josa(otc_name, '과/와')} 겹치는 주의 항목은 없었어요. "
                    "목록에 없는 조합도 있으니 살 때 약사님께 메모를 보여 주세요.")
        else:  # 비교할 복용 약이 없으면 '겹치지 않음'이라고 단정하지 않는다
            text = "등록된 복용 약이 없어 함께 먹는 약과의 비교는 하지 않았어요."
            if who_age is None:
                text += " 드실 분의 나이를 알려 주시면 어르신·어린이 주의 성분도 확인할게요."
        rep.add("참고", who_name, "병용 확인", text, "식약처 DUR·허가정보")
    parts = [f"{label}: {medicine.short(easy.get(f) or '', n)}" for label, f, n in
             (("효능", "efcyQesitm", 80), ("주의", "atpnQesitm", 100)) if (easy.get(f) or "").strip()] if easy else []
    if parts:
        rep.add("참고", who_name, "약 설명", " ".join(parts), "식약처 e약은요")
    elif permit:  # e약은요에 없는 약(일부 일반약)은 허가정보의 분류만 알려 준다
        kind = re.sub(r"^\[\d+\]", "", permit.get("PRDUCT_TYPE") or "").replace(".", "·").strip()
        sort = permit.get("SPCLTY_PBLC") or ""
        what = ", ".join(x for x in (sort, kind) if x)
        rep.add("참고", who_name, "약 설명",
                f"{permit.get('ITEM_NAME') or otc_name}" + (f"({what})" if what else "")
                + ". 쉬운 설명(e약은요)이 없는 약이라 효능·주의는 상자 설명서나 약사님께 확인해 주세요.",
                "식약처 의약품 제품 허가정보")
    age_txt = f"({who_age}세)" if who_age is not None else ""
    subj = f"{who_name}{age_txt}{josa(who_name, '이/가')}"
    ask = f"‘{otc_name}’{josa(otc_name, '을/를')} 사려고 하는데 함께 먹어도 되는지 확인 부탁드립니다. "
    rep.extra["pharmacist_memo"] = (
        (f"약사님께: {subj} 복용 중인 처방약은 {', '.join(list(rx_info) + [f'{n}(제품 이름 확인 필요)' for n in unverified])}입니다. {ask}"
         if rx_info or unverified
         else f"약사님께: {subj} ‘{otc_name}’{josa(otc_name, '을/를')} 먹으려고 하는데 괜찮은지 확인 부탁드립니다. "
              "등록된 복용 약은 없습니다. ")
        + (f"공공데이터 확인 결과: {' / '.join(findings)}" if findings
           else "" if gaps else "공공데이터에서 찾은 주의 항목은 없었습니다.")
        + (f"{' ' if findings else ''}공공데이터 확인이 끝나지 않았습니다({' / '.join(gaps)})." if gaps else "")
    )
    rep.extra["notice"] = "의료 판단이 아닌 주의 정보예요. 최종 결정은 약사·의사와 상의해 주세요."
    return rep.done()


# ---------------------------------------------------------------------------
# 4. 가족 지원 찾기 도구
# ---------------------------------------------------------------------------
LOCAL_DETAIL_LIMIT = 40
# 한 구성원에게 보여 줄 '새 지원' 최대 개수. 2026-12-05 빌더 Playground 에서 테스트 가족 3의 결과가 길어
# 에이전트가 "지원 결과 끝부분이 잘렸다"고 답했다. 나머지는 개수만 알린다.
NEW_PER_MEMBER = 4
# 화면·에이전트 답변에 쓰지 않는 내부 필드(같은 서비스 합치기에만 쓰고 응답에서는 뺀다)
_INTERNAL_FIELDS = ("serv_id", "last_modified", "period", "link")
# 가족 지원 찾기의 응답 시간 상한(초). 복지 API 는 한 번에 15~30초 걸릴 때가 있어 구성원·분류마다 차례로 부르면
# 2분을 넘겼다(2026-12-03 배포 서버 127초). 미리 한꺼번에 부르고, 상한 안에 온 것만으로 답한다. 0 이면 끔.
TOOL_BUDGET = float(os.environ.get("OURHOME_TOOL_BUDGET", "25"))
_POOL = ThreadPoolExecutor(max_workers=16, thread_name_prefix="welfare")  # 늦게 끝나는 호출이 자리를 오래 잡아도 다음 질문이 밀리지 않게


def _wait_until(futs: list, until: float) -> None:
    if futs:
        wait(futs, timeout=max(0.0, until - time.monotonic()))


def _local_candidates(raw: list[dict], m: dict, fam: dict, date: str) -> list[dict]:
    """_support_for 가 상세조회할 지자체 서비스 후보(새 지원 먼저, 나머지는 몇 개 여유를 두고)."""
    local = welfare.rank([s for s in raw if s.get("servId") and s.get("servNm") and welfare.fits(s, m, fam)])
    new_ones = [s for s in local if welfare.is_new(s.get("lastModYmd", ""), date)]
    others = [s for s in local if s not in new_ones]
    return new_ones[: NEW_PER_MEMBER + 4] + others[: welfare.TOP_PER_MEMBER + 4]


def _prefetch_support(client: DataClient, reg: dict, date: str, jobs: list[tuple[dict, str, str | None]],
                      fam: dict, start: float, rep: Report | None = None) -> None:
    """복지 목록·상세를 한꺼번에(동시에) 불러 client 에 담아 두고, 상한이 지나면 새 호출을 막는다.
    그 뒤 _support_for 는 받아 둔 응답만 쓰고, 못 받은 것은 '응답이 늦어 뺐다'고 안내한다."""
    if TOOL_BUDGET <= 0 or client.mode == "record":  # 기준일 저장(capture)은 끝까지 기다린다
        return
    lists, seen = [], set()
    for m, life, target in jobs:
        if reg.get("ctpv") and reg.get("sgg"):
            for ctpv, sgg in reg.get("welfare_names") or [(reg["ctpv"], reg["sgg"])]:
                if ("L", ctpv, sgg, life, target) not in seen:
                    seen.add(("L", ctpv, sgg, life, target))
                    lists.append((m, _POOL.submit(datagokr.welfare_local, client, ctpv, sgg, life, target, None)))
        if ("C", life, target, int(m["age"])) not in seen:
            seen.add(("C", life, target, int(m["age"])))
            lists.append((None, _POOL.submit(datagokr.welfare_central, client, life, target, int(m["age"]))))
    _wait_until([f for _, f in lists], start + TOOL_BUDGET * 0.6)
    details, ids = [], set()
    for m, f in lists:
        if m is None or not f.done() or f.exception() is not None:
            continue
        for s in _local_candidates(f.result(), m, fam, date):
            if s["servId"] not in ids:
                ids.add(s["servId"])
                details.append(_POOL.submit(datagokr.welfare_local_detail, client, s["servId"]))
    _wait_until(details, start + TOOL_BUDGET)
    client.no_new_calls = True
    if rep is not None:  # 빠진 까닭(기관 오류인지, 아직 기다리는 중인지)을 함께 알린다
        for m, f in lists:
            what = "지자체 복지서비스" if m is not None else "중앙부처 복지서비스"
            if not f.done():
                rep.extra.setdefault("waiting", []).append(f"{what}: {TOOL_BUDGET * 0.6:.0f}초 안에 응답 없음(계속 기다리는 중)")
            elif isinstance(f.exception(), DataUnavailable):
                rep.fail(f.exception(), what)


def _merge_same_service(rep: Report, searched: list[str]) -> None:
    """같은 서비스가 여러 구성원에게 나오면 한 줄로 합친다(who: '아들·딸', 모두면 '가족').
    members 에 구성원 이름을 그대로 남겨 화면에서 사람별로 거를 수 있게 한다."""
    merged: dict[tuple, dict] = {}
    out = []
    for it in rep.items:
        sid = it.get("serv_id")
        if not sid:
            out.append(it)
            continue
        key = (it["topic"], sid)
        if key in merged:
            merged[key]["members"].append(it["who"])
            continue
        it["members"] = [it["who"]]
        merged[key] = it
        out.append(it)
    for it in merged.values():
        ms = it["members"]
        it["who"] = "가족" if len(ms) > 1 and set(ms) == set(searched) else "·".join(ms)
    rep.items = out


def _support_for(client: DataClient, rep: Report, reg: dict, date: str, seen: set[str],
                 m: dict, fam: dict, life: str, target: str | None) -> None:
    """한 구성원·한 생애주기 코드로 지자체·중앙부처 지원을 찾아 rep 에 더한다."""
    # 지자체: 우리 동네 서비스(새 지원 판정 포함)
    if reg.get("ctpv") and reg.get("sgg"):
        try:
            # 나이(age) 조건은 넣지 않는다: 2026-12-01 실제 호출에서 강남구 노년 4건이 age=78 을 더하면 0건이 됨
            raw: list[dict] = []
            for ctpv, sgg in reg.get("welfare_names") or [(reg["ctpv"], reg["sgg"])]:
                raw = datagokr.welfare_local(client, ctpv, sgg, life, target, None)
                if raw:  # 이름이 바뀐 지역은 옛 이름으로 한 번 더 찾는다
                    break
            local = welfare.rank([s for s in raw if s.get("servId") and s.get("servNm") and welfare.fits(s, m, fam)])
            # 새 지원은 목록의 최종수정일(lastModYmd)로 먼저 고르고, 상세조회는 보여 줄 것만 부른다
            new_ones = [s for s in local if welfare.is_new(s.get("lastModYmd", ""), date)]
            others = [s for s in local if s not in new_ones]
            picked = []
            for group, limit in ((new_ones, NEW_PER_MEMBER), (others, welfare.TOP_PER_MEMBER)):
                count = 0
                for i, s in enumerate(group[:LOCAL_DETAIL_LIMIT]):
                    if count >= limit:
                        if group is new_ones:  # 못 보여 준 새 지원은 개수만 알린다
                            rep.extra.setdefault("_more_new", {}).setdefault(m["name"], set()).update(
                                x["servId"] for x in group[i:])
                        break
                    try:
                        det = datagokr.welfare_local_detail(client, s["servId"])
                    except DataUnavailable as e:  # 상세만 실패하면 목록 정보로 보여 준다
                        rep.fail(e, "지자체 복지서비스 상세(신청 방법·기간)")
                        det = {}
                    if not welfare.in_period(det.get("enfcBgngYmd", ""), det.get("enfcEndYmd", ""), date):
                        continue
                    new = welfare.is_new(s.get("lastModYmd") or det.get("lastModYmd", ""), date)
                    picked.append((s, det, new))
                    count += 1
            for s, det, new in picked:
                key = f"{m['name']}:{s['servId']}"
                if key in seen:
                    continue
                seen.add(key)
                how = medicine.short(det.get("aplyMtdCn") or s.get("aplyMtdNm", ""), 80)
                rep.add("할 일" if new else "참고", m["name"], "지자체 지원",
                        f"{'[새 지원] ' if new else ''}{s.get('servNm', '')}: {medicine.short(s.get('servDgst') or det.get('alwServCn', ''), 90)}"
                        + (f" 신청: {how}" if how else ""),
                        f"한국사회보장정보원 지자체복지서비스({s.get('ctpvNm', reg['ctpv'])} {s.get('sggNm', reg['sgg'])})",
                        new=new, serv_id=s["servId"], last_modified=s.get("lastModYmd") or det.get("lastModYmd", ""),
                        period=f"{det.get('enfcBgngYmd', '')}~{det.get('enfcEndYmd', '')}")
        except DataUnavailable as e:
            rep.fail(e, "지자체 복지서비스")

    # 중앙부처: 전국 서비스
    try:
        central = welfare.rank([s for s in datagokr.welfare_central(client, life, target, int(m["age"]))
                                if s.get("servId") and s.get("servNm") and welfare.fits(s, m, fam)])
        for s in central[: welfare.TOP_PER_MEMBER]:
            key = f"{m['name']}:{s['servId']}"
            if key in seen:
                continue
            seen.add(key)
            rep.add("참고", m["name"], "전국 지원",
                    f"{s.get('servNm', '')}({s.get('jurMnofNm', '')}): {medicine.short(s.get('servDgst', ''), 90)}"
                    + (" 온라인 신청 가능." if s.get("onapPsbltYn") == "Y" else ""),
                    "한국사회보장정보원 중앙부처복지서비스", serv_id=s["servId"], link=s.get("servDtlLink", ""))
    except DataUnavailable as e:
        rep.fail(e, "중앙부처 복지서비스")


def find_family_support(as_of: str | None = None, family_id: int | None = None,
                        members: list[dict] | None = None, region: dict | None = None,
                        member_name: str | None = None) -> dict:
    fam = families.resolve(family_id, members, region)
    client = _client(as_of)
    rep = Report(fam, client)
    reg = fam.get("region") or {}
    date = client.as_of
    seen: set[str] = set()
    searched: list[str] = []
    no_age: list[str] = []

    start = time.monotonic()
    jobs: list[tuple[dict, str, str | None]] = []
    for m in families.find_member(fam, member_name):
        age = m.get("age")
        if age is None:  # 나이를 지어내지 않고 되묻는다
            no_age.append(m["name"])
            continue
        searched.append(m["name"])
        target = welfare.target_code(m, fam)
        for life in welfare.life_codes(m):  # 임신 중이면 '임신·출산' 분류도 함께 찾는다
            jobs.append((m, life, target))
    _prefetch_support(client, reg, date, jobs, fam, start, rep)
    for m, life, target in jobs:
        _support_for(client, rep, reg, date, seen, m, fam, life, target)

    if searched and not (reg.get("ctpv") and reg.get("sgg")):
        rep.errors.append("사는 시·군·구를 알려 주시면 우리 동네(지자체) 지원도 찾아볼게요. 지금은 전국 지원만 보여 드려요.")
    if no_age:
        names = "·".join(no_age)
        rep.errors.append(f"{names}의 나이를 알려 주시면 맞는 지원을 찾아볼게요.")
    _merge_same_service(rep, searched)
    if client.stale_days.get("welfare"):
        rep.errors.append(f"복지 기관 응답이 늦어 일부 지원은 {client.stale_days['welfare']}일 전에 받아 둔 목록으로 안내해요.")
    more = rep.extra.pop("_more_new", {})
    if more:
        rep.extra["more_new"] = ", ".join(f"{who} {len(ids)}건" for who, ids in more.items()) + \
            " 더 있어요(최근 바뀐 지원 후보, 복지로·주민센터에서 확인)."
    for it in rep.items:  # 응답을 짧게: 에이전트 도구 결과 글자 수 상한에 걸리지 않게
        for k in _INTERNAL_FIELDS:
            it.pop(k, None)
    rep.extra["notice"] = ("나이·가구상황·지역 조건에 맞는 지원 후보예요. 소득 등 세부 선정기준은 판정하지 않으니 "
                           "신청 전에 주민센터나 복지로에서 확인해 주세요.")
    return rep.done()
