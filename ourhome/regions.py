"""전국 시군구 찾기.

사용자가 "부산 해운대구"처럼 말하면, 도구에 필요한 값(기상청 격자 nx·ny, 특보 구역, 복지 API 지역명,
측정소를 고를 좌표)을 data/regions.json 에서 찾아 채운다. 표는 기상청 격자 엑셀(2026-09-30 갱신본)에서
scripts/build_regions.py 로 만들었다(전국 256개 시군구, 2026년 행정구역 개편 반영).

판단은 공식 표와 규칙이 하고, 모델은 사용자가 말한 지역명을 그대로 넘기기만 한다.
"""
from __future__ import annotations

import json
import math
import re
import unicodedata
from functools import lru_cache

from . import config
from .korean import josa

# 사용자가 줄여 말하거나 예전 이름으로 말해도 알아듣도록(첫 값이 공식 이름)
CTPV_ALIASES: dict[str, list[str]] = {
    "서울특별시": ["서울", "서울시"],
    "부산광역시": ["부산", "부산시"],
    "대구광역시": ["대구", "대구시"],
    "인천광역시": ["인천", "인천시"],
    "대전광역시": ["대전", "대전시"],
    "울산광역시": ["울산", "울산시"],
    "세종특별자치시": ["세종", "세종시"],
    "경기도": ["경기"],
    "강원특별자치도": ["강원", "강원도"],
    "충청북도": ["충북"],
    "충청남도": ["충남"],
    "전북특별자치도": ["전북", "전라북도", "전북자치도"],
    "전남광주통합특별시": ["전남광주", "전남광주통합시", "전남", "전라남도", "광주", "광주광역시"],
    "경상북도": ["경북"],
    "경상남도": ["경남"],
    "제주특별자치도": ["제주", "제주도"],
}

# 통합 전 광주광역시 자치구(통합특별시 안에서 '광주' 특보 구역·옛 복지 지역명에 해당)
GWANGJU_GU = {"동구", "서구", "남구", "북구", "광산구"}

# 특보 문구의 묶음 이름(예: 'o 한파주의보 : 서울, 경기도(가평, 양평)')에 이 시도가 나오는 모양.
# 기상청 특보구역 코드표(2025-11-25)에서 부산·울산은 경상남도, 대구는 경상북도, 대전은 충청남도,
# 인천 강화·옹진은 경기도 아래 구역으로 들어 있어 그 이름도 함께 본다.
WARN_HEADERS: dict[str, list[str]] = {
    "서울특별시": ["서울"],
    "부산광역시": ["부산", "경상남도", "경남"],
    "대구광역시": ["대구", "경상북도", "경북"],
    "인천광역시": ["인천", "경기도", "경기"],
    "대전광역시": ["대전", "충청남도", "충남"],
    "울산광역시": ["울산", "경상남도", "경남"],
    "세종특별자치시": ["세종", "충청남도", "충남"],
    "경기도": ["경기도", "경기"],
    "강원특별자치도": ["강원도", "강원특별자치도", "강원"],
    "충청북도": ["충청북도", "충북"],
    "충청남도": ["충청남도", "충남"],
    "전북특별자치도": ["전북자치도", "전북특별자치도", "전라북도", "전북"],
    "전남광주통합특별시": ["전남광주통합시", "전남광주통합특별시", "전라남도", "전남", "광주"],
    "경상북도": ["경상북도", "경북"],
    "경상남도": ["경상남도", "경남"],
    "제주특별자치도": ["제주도", "제주특별자치도", "제주"],
}
METROS = {"서울특별시", "부산광역시", "대구광역시", "인천광역시", "대전광역시", "울산광역시", "세종특별자치시"}

# 에어코리아 측정소 주소는 '부산 해운대구 …'처럼 시도를 줄여 쓴다. 이 글자로 시도 안 측정소를 모두 받는다.
AIR_ADDR: dict[str, list[str]] = {c: [a[0]] for c, a in CTPV_ALIASES.items()}
AIR_ADDR["전남광주통합특별시"] = ["광주", "전남"]


class RegionError(ValueError):
    """지역을 못 찾았거나 여러 곳이 겹칠 때. 메시지는 사용자에게 그대로 보여 줄 수 있다."""


@lru_cache(maxsize=1)
def table() -> list[dict]:
    return json.loads((config.DATA_DIR / "regions.json").read_text(encoding="utf-8"))


def _plain(text: str | None) -> str:
    """보이지 않는 글자(BOM·폭 없는 공백 등)를 빼고 한글 자모를 합친다(NFC). 복사·붙여넣기 주소 대비."""
    if not text:
        return ""
    text = unicodedata.normalize("NFC", str(text))
    return "".join(" " if ch == "\u00a0" else ch for ch in text if unicodedata.category(ch) != "Cf")


def _squash(text: str | None) -> str:
    return re.sub(r"\s+", "", _plain(text))


def official_ctpv(name: str | None) -> str | None:
    s = _squash(name)
    if not s:
        return None
    for full, short in CTPV_ALIASES.items():
        if s == full or s in short:
            return full
    for full in CTPV_ALIASES:  # '부산광역시해운대구'처럼 붙여 쓴 경우는 parse 에서 처리
        if full.startswith(s):
            return full
    return None


def city_of(sgg: str) -> str:
    """'수원시장안구' → '수원시'. 일반구가 없으면 그대로."""
    m = re.match(r"^(.+?시)(.+구)$", sgg)
    return m.group(1) if m else sgg


def _short(sgg: str) -> str:
    """특보 구역 이름 모양: '가평군'→'가평', '수원시장안구'→'수원', '제주시'→'제주'."""
    base = city_of(sgg)
    return base[:-1] if len(base) > 2 and base[-1] in "시군구" else base


def split_address(text: str) -> tuple[str | None, str]:
    """'부산 해운대구', '경기도 수원시 장안구', '서울특별시강남구' 를 (시도, 시군구)로 나눈다."""
    s = (text or "").strip()
    parts = s.split()
    if parts and official_ctpv(parts[0]):
        return official_ctpv(parts[0]), "".join(parts[1:])
    flat = _squash(s)
    for full, short in CTPV_ALIASES.items():
        for name in sorted([full, *short], key=len, reverse=True):
            if flat.startswith(name) and len(flat) > len(name):
                return full, flat[len(name):]
    return None, flat


def _drop_tag(s: str | None) -> str | None:
    """앞에 붙은 '(본교)'·'[분교]' 같은 꼬리표를 뗀다."""
    return re.sub(r"^\s*(?:[(\[][^)\]]*[)\]]\s*)+", "", _plain(s)) if s else s


def find(ctpv: str | None, sgg: str | None) -> dict:
    """시도·시군구 이름으로 표의 한 줄을 찾는다. 시도를 빼먹어도 시군구가 한 곳뿐이면 찾는다."""
    ctpv, sgg = _drop_tag(ctpv), _drop_tag(sgg)
    if sgg and not ctpv and not any(r["sgg"] == _squash(sgg) for r in table()):
        ctpv, sgg = split_address(sgg)
    elif ctpv and not sgg and len(ctpv.split()) > 1:
        ctpv, sgg = split_address(ctpv)
    full = official_ctpv(ctpv)
    if ctpv and not full:
        raise RegionError(f"'{ctpv}'{josa(ctpv, '이라는/라는')} 시·도를 찾지 못했어요. 예) 부산광역시 해운대구")
    want = _squash(sgg)
    rows = [r for r in table() if not full or r["ctpv"] == full]
    if not want:
        if len(rows) == 1 or (full and len({r["sgg"] for r in rows}) == 1):
            return rows[0]
        raise RegionError("사는 시·군·구를 알려 주세요. 예) 부산광역시 해운대구")
    if full and len(rows) == 1:  # 세종처럼 시·군·구가 하나뿐인 곳은 뒤에 도로명이 붙어도 그 한 곳
        return rows[0]
    # 개편 전 이름: '인천 중구 신흥동'처럼 뒤에 동·도로명이 붙어도 알아본다(지금 이름과 겹치지 않을 때만)
    old_key = next((k for (c, k) in OLD_SGG if c == full and want.startswith(k)
                    and not _match_sgg(rows, want)), None)
    old = OLD_SGG.get((full, old_key)) if old_key else None
    if old:
        want = old_key  # 하나로 정해지면 새 이름으로, 둘로 나뉘었으면 되묻는다
        if len(old) > 1:
            raise RegionError(f"{full} {want}{josa(want, '은/는')} 2026년에 {'·'.join(old)}로 나뉘었어요. 어느 쪽인지 알려 주세요.")
        want = old[0]
    hits = _match_sgg(rows, want)
    if not hits:
        where = f"{full} " if full else ""
        raise RegionError(f"'{where}{sgg}'{josa(sgg, '을/를')} 찾지 못했어요. 시·군·구 이름을 한 번 더 확인해 주세요.")
    places = {r["ctpv"] for r in hits}
    if len(places) > 1:
        raise RegionError(f"'{sgg}'{josa(sgg, '은/는')} {', '.join(sorted(places))}에 모두 있어요. 어느 시·도인지 알려 주세요.")
    # '수원시'처럼 일반구가 여러 개인 시는 첫 구의 좌표를 쓴다(날씨 격자 차이는 거의 없다)
    return hits[0]


# 2026년 인천 행정체제 개편 전 이름 → 지금 이름
# 새 구 → 나뉘기 전 구(2026-07 인천 행정체제 개편). 복지 API 이름 대체용
NEW_SGG_FROM: dict[tuple[str, str], list[str]] = {
    ("인천광역시", "검단구"): ["서구", "서해구"],  # 옛 서구 자료가 서해구로 옮겨 갔을 수 있다
    ("인천광역시", "서해구"): ["서구"],
    ("인천광역시", "영종구"): ["중구"],
    ("인천광역시", "제물포구"): ["중구", "동구"],
}

OLD_SGG: dict[tuple[str | None, str], list[str]] = {
    ("인천광역시", "남구"): ["미추홀구"],
    ("인천광역시", "동구"): ["제물포구"],
    ("인천광역시", "중구"): ["제물포구", "영종구"],
    ("인천광역시", "서구"): ["서해구", "검단구"],
}


def _no_si(sgg: str) -> str:
    """'포항시북구' → '포항북구' (사람들이 '포항 북구'처럼 '시'를 빼고 말해도 맞추려고)"""
    return re.sub(r"^(.+?)시(.+구)$", r"\1\2", sgg)


def _match_sgg(rows: list[dict], want: str) -> list[dict]:
    exact = [r for r in rows if r["sgg"] == want or _no_si(r["sgg"]) == want]
    if exact:
        return exact
    hits = [r for r in rows if r["sgg"].startswith(want) or city_of(r["sgg"]).startswith(want)]
    if hits:
        return hits
    stem = want.rstrip("시군구")
    if len(stem) >= 2:  # '세종시'→'세종특별자치시'. '남구'→'남'처럼 한 글자로 넓게 찾지는 않는다(남동구 오인)
        hits = [r for r in rows if r["sgg"].startswith(stem)]
        if hits:
            return hits
    # '강남구 역삼동', '해운대구 우동 123'처럼 동·번지까지 말한 경우: 앞부분이 시군구 이름과 같은 줄(가장 긴 것)
    longer = [r for r in rows if len(r["sgg"]) >= 2 and want.startswith((r["sgg"], _no_si(r["sgg"])))]
    if longer:
        best = max(len(r["sgg"]) for r in longer)
        return [r for r in longer if len(r["sgg"]) == best]
    # '구미 옥계동', '가평 청평면'처럼 시·군을 빼고 동·면을 붙여 말한 경우: '구미'·'가평'으로 시작하는 줄
    by_stem = [r for r in rows if len(_short(r["sgg"])) >= 2 and want.startswith(_short(r["sgg"]))]
    if by_stem:
        best = max(len(_short(r["sgg"])) for r in by_stem)
        hits = [r for r in by_stem if len(_short(r["sgg"])) == best]
        # 일반구가 여러 개인 시는 동 이름에 구 이름이 들어 있으면 그 구('수원 영통동' → 영통구)
        gu = [r for r in hits if r["sgg"] != city_of(r["sgg"]) and r["sgg"][len(city_of(r["sgg"])):-1] in want]
        return gu or hits
    return []


SEOUL_ZONES = {"동남권": "강남구 서초구 송파구 강동구",
               "서남권": "양천구 강서구 구로구 금천구 영등포구 동작구 관악구",
               "동북권": "성동구 광진구 동대문구 중랑구 성북구 강북구 도봉구 노원구",
               "서북권": "종로구 중구 용산구 서대문구 마포구 은평구"}


def warn_spec(row: dict) -> dict:
    ctpv, sgg = row["ctpv"], row["sgg"]
    headers = list(WARN_HEADERS.get(ctpv, []))
    if ctpv in METROS:
        zones = [CTPV_ALIASES[ctpv][0]]
        if ctpv == "서울특별시":  # 기상청은 서울 특보를 권역으로 나눠 낼 때가 있다('서울(동남권)', '서울동남권')
            zones = [z for zone, gus in SEOUL_ZONES.items() if sgg in gus.split() for z in (zone, "서울" + zone)] or zones
        if ctpv == "인천광역시" and sgg in ("강화군", "옹진군"):
            zones += [_short(sgg)] + (["서해5도", "백령도", "연평도"] if sgg == "옹진군" else [])
        if ctpv == "대구광역시" and sgg in ("달성군", "군위군"):
            zones += [_short(sgg)]
            headers += ["경상북도", "경북"]
    elif ctpv == "전남광주통합특별시" and sgg in GWANGJU_GU:
        zones = ["광주"]
    else:
        zones = [_short(sgg)]
        if sgg == "울릉군":
            zones += ["울릉도"]
            headers += ["울릉도.독도"]
    return {"headers": headers, "zones": zones}


def welfare_names(row: dict) -> list[tuple[str, str]]:
    """복지 API(지자체복지서비스)에 넣을 (시도, 시군구) 이름. 첫 조합이 0건이면 다음 조합을 쓴다.

    통합특별시처럼 이름이 바뀐 곳은 복지 API 가 아직 옛 이름을 쓸 수 있어 함께 본다.
    """
    ctpv, sgg = row["ctpv"], city_of(row["sgg"])
    names = [(ctpv, sgg)]
    if ctpv == "전남광주통합특별시":
        names.append(("광주광역시" if row["sgg"] in GWANGJU_GU else "전라남도", sgg))
    elif ctpv == "강원특별자치도":
        names.append(("강원도", sgg))
    elif ctpv == "전북특별자치도":
        names.append(("전라북도", sgg))
    if sgg != row["sgg"]:
        names.append((ctpv, row["sgg"]))
    # 2026년에 새로 생긴 구는 복지 자료가 아직 옛 구 이름으로 올라와 있을 수 있다
    names += [(ctpv, old) for old in NEW_SGG_FROM.get((ctpv, row["sgg"]), [])]
    if len({r["sgg"] for r in table() if r["ctpv"] == ctpv}) == 1:  # 세종: 시·군·구 이름 없이 찾는다
        names.append((ctpv, ""))
    return names


def complete(region: dict | None) -> dict:
    """사용자가 준 지역에 빠진 값을 채운다. 이미 있는 값(테스트 가족의 확인된 값)은 그대로 둔다."""
    reg = dict(region or {})
    if not (reg.get("ctpv") or reg.get("sgg") or reg.get("address")):
        return reg
    if all(reg.get(k) for k in ("ctpv", "sgg", "nx", "ny", "station", "warn_area")):
        return reg
    only = official_ctpv(reg.get("address") if not reg.get("ctpv") else reg.get("ctpv"))
    if only and not reg.get("sgg") and (not reg.get("address") or official_ctpv(reg["address"])) \
            and len({r["sgg"] for r in table() if r["ctpv"] == only}) > 1:
        # '부산'처럼 시·도만 안 경우: 학교 찾기에는 이것으로 충분하다. 시·군·구가 꼭 필요한 도구가 따로 되묻는다
        return {"ctpv": only}
    if reg.get("address") and not reg.get("sgg"):  # {ctpv, address}만 온 경우 주소를 쓴다
        row = find(None, reg["address"])
    elif reg.get("ctpv") or reg.get("sgg"):
        row = find(reg.get("ctpv"), reg.get("sgg"))
    else:
        row = find(None, reg["address"])
    reg.setdefault("nx", row["nx"])
    reg.setdefault("ny", row["ny"])
    reg["ctpv"], reg["sgg"] = row["ctpv"], row["sgg"]
    reg.setdefault("lat", row["lat"])
    reg.setdefault("lon", row["lon"])
    reg.setdefault("warn_area", warn_spec(row))
    reg.setdefault("welfare_names", [list(p) for p in welfare_names(row)])
    reg.setdefault("air_addr", AIR_ADDR[row["ctpv"]])
    return reg


def distance_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    p = math.pi / 180
    a = (math.sin((lat2 - lat1) * p / 2) ** 2
         + math.cos(lat1 * p) * math.cos(lat2 * p) * math.sin((lon2 - lon1) * p / 2) ** 2)
    return 12742 * math.asin(math.sqrt(a))


def station_latlon(s: dict) -> tuple[float, float] | None:
    """측정소 좌표. 버전에 따라 dmX·dmY 순서가 바뀌므로 한국 위도 범위(33~39)로 가린다."""
    try:
        x, y = float(s.get("dmX")), float(s.get("dmY"))
    except (TypeError, ValueError):
        return None
    if 32 < x < 40 and 123 < y < 133:
        return x, y
    if 32 < y < 40 and 123 < x < 133:
        return y, x
    return None


def nearest_stations(stations: list[dict], lat: float, lon: float, limit: int = 3) -> list[dict]:
    """시군구청에서 가까운 측정소 순서. 도로변이 아닌 '도시대기' 측정소를 먼저 쓴다."""
    scored = []
    for s in stations:
        ll = station_latlon(s)
        if ll and s.get("stationName"):
            roadside = "도로변" in (s.get("mangName") or "")
            scored.append((roadside, distance_km(lat, lon, *ll), s["stationName"], s))
    scored.sort(key=lambda t: t[:3])
    seen, out = set(), []
    for _, km, name, s in scored:
        if name not in seen:
            seen.add(name)
            out.append({"station": name, "km": round(km, 1), "addr": s.get("addr", "")})
        if len(out) == limit:
            break
    return out


def pick_school(rows: list[dict], name: str, region: dict | None) -> dict:
    """NEIS 학교 검색 결과에서 한 곳을 고른다. 같은 이름이 여러 곳이면 사는 지역으로 좁힌다.
    학교 코드가 아직 없는 곳(개교 전 '(가칭)' 학교 등)도 후보에 넣어, 다른 지역 학교를 잘못 고르지 않게 한다."""
    target = _squash(name)
    rows = [r for r in rows if r.get("ATPT_OFCDC_SC_CODE") and r.get("SCHUL_NM")]
    exact = [r for r in rows if _squash(_drop_tag(r.get("SCHUL_NM"))) == _squash(_drop_tag(name))
             or _squash(r.get("SCHUL_NM")) == target] or rows
    reg = region or {}
    if len(exact) > 1 and reg.get("ctpv"):
        shorts = [reg["ctpv"], *CTPV_ALIASES.get(reg["ctpv"], [])]
        near = [r for r in exact if any(s in (r.get("LCTN_SC_NM") or "") or (r.get("ORG_RDNMA") or "").startswith(s)
                                        for s in shorts)]
        sgg = city_of(reg.get("sgg") or "")
        near = [r for r in near if sgg and sgg in _squash(r.get("ORG_RDNMA"))] or near
        exact = near or exact
    if len(exact) > 1 and reg.get("ctpv"):  # 지역으로 좁혔는데도 여럿이면 코드 있는 학교가 먼저
        exact = [r for r in exact if r.get("SD_SCHUL_CODE")] or exact
    if not exact:
        raise RegionError(f"'{name}'{josa(name, '을/를')} NEIS 학교 목록에서 찾지 못했어요. 학교 이름을 정확히 알려 주세요.")
    if len(exact) > 1:
        where = ", ".join(sorted({f"{r.get('LCTN_SC_NM', '')} {r.get('SCHUL_NM', '')}" for r in exact})[:5])
        raise RegionError(f"'{name}'{josa(name, '이/가')} 여러 곳 있어요({where}). 사는 지역을 함께 알려 주세요.")
    r = exact[0]
    if not r.get("SD_SCHUL_CODE"):
        raise RegionError(f"{r['SCHUL_NM']}{josa(r['SCHUL_NM'], '은/는')} 아직 NEIS에 학교 코드가 없어요(개교 전). "
                          "급식·학사일정은 개교 뒤에 볼 수 있어요.")
    return {"atpt": r["ATPT_OFCDC_SC_CODE"], "code": r["SD_SCHUL_CODE"], "name": r["SCHUL_NM"]}
