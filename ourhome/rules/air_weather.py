"""공기·날씨 판정 규칙. 등급은 환경부 통합대기 기준 구간으로 직접 계산한다."""
from __future__ import annotations

import datetime as dt

GRADES = ["좋음", "보통", "나쁨", "매우나쁨"]
# 상한값(이하이면 그 등급). 환경부 미세먼지 예보 등급 기준(㎍/㎥)
PM10_CUTS = [30, 80, 150]
PM25_CUTS = [15, 35, 75]
SENSITIVE = {"천식", "아토피", "비염", "호흡기", "기관지"}


def _grade(value: float, cuts: list[int]) -> int:
    for i, cut in enumerate(cuts):
        if value <= cut:
            return i
    return 3


def _num(v) -> float | None:
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _data_time(text: str) -> dt.datetime | None:
    """에어코리아 dataTime. 자정 값은 '2026-12-01 24:00'(= 12-02 00:00)으로 온다."""
    try:
        day, hm = text.strip().split(" ")
        h, m = (int(x) for x in hm.split(":"))
        return dt.datetime.fromisoformat(day) + dt.timedelta(hours=h, minutes=m)
    except (ValueError, AttributeError):
        return None


def pick_morning(rows: list[dict], date_iso: str, hour: int) -> dict | None:
    """기준일 hour시 측정값. 없으면 그 시각 이전 가장 가까운 값(그날 0시 값까지)."""
    target = dt.datetime.fromisoformat(date_iso) + dt.timedelta(hours=hour)
    start = dt.datetime.fromisoformat(date_iso)
    usable = [(t, r) for r in rows if (t := _data_time(r.get("dataTime") or "")) and start <= t <= target]
    if not usable:
        return None
    return max(usable, key=lambda x: x[0])[1]


def base_grade(row: dict) -> dict | None:
    pm10, pm25 = _num(row.get("pm10Value")), _num(row.get("pm25Value"))
    parts = []
    if pm10 is not None:
        parts.append(("미세먼지", pm10, _grade(pm10, PM10_CUTS)))
    if pm25 is not None:
        parts.append(("초미세먼지", pm25, _grade(pm25, PM25_CUTS)))
    if not parts:
        return None
    worst = max(parts, key=lambda p: p[2])
    return {"grade": worst[2], "by": worst[0], "pm10": pm10, "pm25": pm25,
            "time": row.get("dataTime")}


def sensitive_conditions(member: dict) -> list[str]:
    """'소아천식', '알레르기 비염'처럼 말해도 찾는다(정확히 같은 글자만 보면 놓친다)."""
    return [c for c in member.get("conditions", []) if any(k in c for k in SENSITIVE)]


def is_sensitive(member: dict) -> bool:
    return bool(sensitive_conditions(member))


def air_advice(grade: int, sensitive: bool) -> tuple[str, int, str]:
    """(분류, 적용 등급, 안내문). 민감 프로필은 한 단계 엄격하게 본다."""
    g = min(grade + 1, 3) if sensitive else grade
    if g == 0:
        return "참고", g, "실외활동 괜찮아요."
    if g == 1:
        return "참고", g, "평소처럼 지내도 돼요."
    if g == 2:
        return "할 일", g, "마스크(KF80 이상)를 챙기고 오래 뛰는 실외활동은 줄여 주세요."
    return "위험", g, "KF94 마스크를 쓰고 실외활동은 피하세요. 체육 시간이 있으면 선생님께 알려 주세요."


# 에어코리아 예보 권역. 경기·강원은 둘로 나뉘어 있어 두 권역 중 나쁜 쪽으로 본다.
FORECAST_AREAS = {
    "서울": ["서울"], "부산": ["부산"], "대구": ["대구"], "인천": ["인천"], "광주": ["광주"], "대전": ["대전"],
    "울산": ["울산"], "세종": ["세종"], "경기": ["경기북부", "경기남부"], "강원": ["영서", "영동"],
    "충청북": ["충북"], "충청남": ["충남"], "전라북": ["전북"], "전북": ["전북"], "전라남": ["전남"],
    "경상북": ["경북"], "경상남": ["경남"], "제주": ["제주"],
    "전남광주": ["광주", "전남"],  # 통합특별시: 두 권역 가운데 나쁜 쪽
}


def forecast_areas(ctpv: str) -> list[str]:
    for prefix, areas in FORECAST_AREAS.items():
        if (ctpv or "").startswith(prefix):
            return areas
    return []


def forecast_grade(rows: list[dict], date_iso: str, ctpv: str) -> dict | None:
    """대기질 예보(미세먼지·초미세먼지 행)에서 그날 그 지역 등급. 가장 최근 발표를 쓰고 둘 중 나쁜 쪽으로 본다.
    반환: {grade, by, issued} / 그날 예보가 없으면 None"""
    areas = forecast_areas(ctpv)
    if not areas:
        return None
    best: dict[str, tuple[str, int]] = {}  # informCode -> (발표시각, 등급)
    for r in rows:
        if r.get("informData") != date_iso or r.get("informCode") not in ("PM10", "PM25"):
            continue
        grades = {}
        for part in str(r.get("informGrade", "")).split(","):
            name, _, g = part.partition(":")
            if name.strip() in areas and g.strip() in GRADES:
                grades[name.strip()] = GRADES.index(g.strip())
        if not grades:
            continue
        issued = str(r.get("dataTime", ""))
        if r["informCode"] not in best or issued > best[r["informCode"]][0]:
            best[r["informCode"]] = (issued, max(grades.values()))
    if not best:
        return None
    code, (issued, grade) = max(best.items(), key=lambda kv: kv[1][1])
    return {"grade": grade, "by": "미세먼지" if code == "PM10" else "초미세먼지",
            "issued": max(v[0] for v in best.values())}


def forecast_summary(items: list[dict], date_iso: str, hour: int) -> dict | None:
    ymd = date_iso.replace("-", "")
    day = [i for i in items if i.get("fcstDate") == ymd]
    if not day:
        return None
    def val(cat: str, time: str | None = None):
        for i in day:
            if i.get("category") == cat and (time is None or i.get("fcstTime") == time):
                return i.get("fcstValue")
        return None
    morning = f"{hour:02d}00"
    tmp = _num(val("TMP", morning))
    tmn, tmx = _num(val("TMN")), _num(val("TMX"))
    daytime = [i for i in day if "0700" <= i.get("fcstTime", "") <= "1800"]
    pop = max((_num(i.get("fcstValue")) or 0 for i in daytime if i.get("category") == "POP"), default=0)
    pty = sorted({i.get("fcstValue") or "0" for i in daytime if i.get("category") == "PTY"} - {"0"})
    return {"tmp_morning": tmp, "tmn": tmn, "tmx": tmx, "pop_max": pop, "pty": pty}


PTY_NAMES = {"1": "비", "2": "비나 눈", "3": "눈", "4": "소나기"}


def clothing(temp: float | None) -> str | None:
    if temp is None:
        return None
    if temp <= -5:
        return "두꺼운 패딩에 목도리·장갑까지 챙겨 주세요."
    if temp <= 4:
        return "패딩이나 두꺼운 외투가 필요해요."
    if temp <= 11:
        return "코트나 점퍼를 입혀 주세요."
    if temp <= 16:
        return "가벼운 외투를 챙겨 주세요."
    if temp <= 22:
        return "긴팔이면 충분해요."
    return "반팔로 시원하게 입혀 주세요."


def rain_advice(summary: dict) -> str | None:
    if summary["pty"]:
        kinds = "·".join(dict.fromkeys(PTY_NAMES[p] for p in summary["pty"] if p in PTY_NAMES))
        if kinds:
            return f"낮에 {kinds} 예보가 있어요. 우산을 챙겨 주세요."
    if summary["pop_max"] >= 60:
        return f"낮 강수확률이 {int(summary['pop_max'])}%예요. 우산을 챙겨 주세요."
    return None


WARNING_KINDS = ("한파", "폭염", "대설", "강풍", "호우", "태풍", "황사", "풍랑", "건조")
WARNING_ADVICE = {
    "한파": "어르신과 아이는 이른 아침 외출을 줄이고 보온에 신경 써 주세요.",
    "폭염": "한낮 외출을 피하고 물을 자주 마시게 해 주세요.",
    "대설": "길이 미끄러워요. 등하굣길과 어르신 외출을 조심해 주세요.",
    "강풍": "바람이 강해요. 간판·나뭇가지 아래를 피해 다니세요.",
    "호우": "비가 많이 와요. 하천·지하 공간을 피해 주세요.",
    "태풍": "외출을 자제하고 학교·기관 안내를 확인해 주세요.",
    "황사": "마스크를 쓰고 실외활동을 줄여 주세요.",
    "건조": "불씨 관리에 주의하고 실내 습도를 챙겨 주세요.",
    "풍랑": "바닷가 나들이와 배편 이용을 조심해 주세요.",
}
# 가족 건강에 직접 닿지 않는 특보는 '위험'이 아니라 '참고'로 알린다(겨울 서울에 잦은 건조주의보 등)
MILD_WARNINGS = ("건조", "풍랑")


def _area_groups(areas: str) -> list[tuple[str, list[str]]]:
    """'서울, 경기도(가평, 양평), 부산' → [('서울', []), ('경기도', ['가평','양평']), ('부산', [])]"""
    groups, depth, buf = [], 0, ""
    for ch in areas + ",":
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth = max(depth - 1, 0)
        if ch == "," and depth == 0:
            part = buf.strip()
            buf = ""
            if not part:
                continue
            head, _, rest = part.partition("(")
            items = [i.strip(" )") for i in rest.replace("(", ",").split(",") if i.strip(" )")] if rest else []
            groups.append((head.strip(), items))
        else:
            buf += ch
    return groups


def area_hit(areas: str, spec: str | dict) -> bool:
    """우리 동네가 특보 지역에 드는지.

    spec 이 글자면 예전처럼 그 글자가 들어 있는지만 본다(테스트 가족 '서울').
    dict 면 {'headers': 시도 묶음 이름들, 'zones': 우리 특보 구역 이름들}: 묶음 이름만 있으면 시도 전체,
    괄호가 있으면 그 안에 우리 구역('가평', '부산동부' 등)이 있을 때만 해당한다.
    """
    if isinstance(spec, str):
        return bool(spec) and spec in areas
    headers, zones = spec.get("headers", []), spec.get("zones", [])
    for head, items in _area_groups(areas):
        if head not in headers and not items:  # '서울동남권'처럼 묶음 이름에 구역을 붙여 쓴 경우
            h = next((h for h in headers if head.startswith(h) and head != h), None)
            if h:
                head, items = h, [head]
        if head in headers:
            if not items or any(i.startswith(z) for i in items for z in zones):
                return True
    return False


def parse_warnings(status_text: str, area: str | dict) -> list[dict]:
    """특보현황 문구('o 한파주의보 : 서울, 경기도(…)')에서 우리 지역에 걸린 특보를 찾는다."""
    found = []
    for line in (status_text or "").splitlines():
        line = line.strip().lstrip("o○•-").strip()
        if ":" not in line:
            continue
        name, areas = line.split(":", 1)
        name = name.strip()
        kind = next((k for k in WARNING_KINDS if k in name), None)
        if kind and area and area_hit(areas, area):
            found.append({"name": name, "kind": kind, "advice": WARNING_ADVICE.get(kind, "기상 정보를 확인해 주세요.")})
    return found
