"""도구 4개를 실제 공공데이터로 넓게 불러 보고, 사용자에게 오류처럼 보일 답이 없는지 점검한다(실제 키 필요).

    python -m scripts.check_tools            # 전부(공기·날씨 → 지원 → 약 → 급식)
    python -m scripts.check_tools air        # 하나만: air / welfare / welfare_codes / medicine / meal

- air: 전국 256개 시·군·구마다 공기·날씨 도구를 실제로 부른다(측정소 거리, 값 없음, 예보 없음).
- welfare: 시·군·구마다 지자체 복지 목록이 나오는지(이름이 바뀐 곳 포함), 시·도마다 한 곳은 지원 찾기 도구 전체.
- medicine: 자주 사는 일반약 이름(여러 가지 쓰는 법)으로 약 확인 도구를 부른다.
  같은 약을 한글·영어·섞어서 물었을 때 성분 중복·DUR·약사 메모 결과가 같은지도 비교한다.
- meal: 교육청·학교 종류(초·중·고·특수·각종학교 등)마다 몇 곳씩 급식 도구를 부른다.

같은 날 다시 돌리면 받아 둔 응답(cache/)을 다시 써서 API 호출이 거의 늘지 않는다.
결과는 tool_check_report.json 에 남는다(키는 들어가지 않음).
"""
from __future__ import annotations

import collections
import json
import random
import re
import sys
import time
from collections.abc import Callable

from ourhome import config, regions, tools
from ourhome.client import DataClient, DataUnavailable
from ourhome.sources import neis

REPORT = config.ROOT / "tool_check_report.json"

# 사용자에게 보이면 안 되는 글자(프로그램 값이 그대로 새어 나온 것)
BAD_TEXT = re.compile(r"None|nan\b|\{|\}|\[\]|\(\)|Traceback|<br|&lt;|&gt;|\bnull\b|undefined")

# 자주 사는 일반약(약국 상비약 위주). 정식 이름이 아니라 사람들이 부르는 이름도 섞었다.
OTC_NAMES = [
    "타이레놀", "타이레놀정500밀리그람", "어린이타이레놀", "어린이 타이레놀 현탁액", "판콜에이", "판콜에이내복액", "판콜",
    "판피린", "판피린티정", "게보린", "펜잘", "펜잘큐", "그날엔", "탁센", "이지엔6", "이지엔6 애니", "애드빌", "부루펜",
    "부루펜시럽", "챔프시럽", "콜대원", "콜대원키즈", "화이투벤", "테라플루", "지르텍", "액티피드", "코대원",
    "베아제", "훼스탈", "훼스탈플러스", "겔포스", "겔포스엠", "개비스콘", "까스활명수", "속청", "닥터베아제",
    "둘코락스", "스멕타", "로페린", "정로환", "멜리안", "후시딘", "마데카솔", "에스로반", "버물리", "물파스",
    "아로나민", "아로나민골드", "비맥스", "인사돌", "이가탄", "우루사", "케토톱", "파스",
    "아스피린", "아스피린프로텍트", "낙센", "이부프로펜", "아세트아미노펜", "없는약이름", "tylenol",
    "Tylenol 500", "Advil", "Zyrtec", "Gaviscon", "Dulcolax", "Theraflu", "ibuprofen", "Claritin", "Allegra",
]

# 약을 드시는 가족(테스트 가족 3의 할머니와 같은 조건): 처방진통제 + 혈압약
RX_MEMBER = {"name": "할머니", "age": 78, "medicines": [{"name": "울트라셋이알서방정", "times": ["아침", "저녁"]}]}
KID = {"name": "딸", "age": 9}


def _call(fn: Callable[..., dict], **kw) -> tuple[str, dict | str]:
    """도구 한 번. ok(문제 없음)·partial(일부 자료 못 받음)·asked(사용자에게 되물음)·crash(멈춤)."""
    try:
        out = fn(**kw)
    except ValueError as e:  # 되묻기·안내(ToolError 로 그대로 모델에게 감)
        return "asked", str(e)
    except Exception as e:  # noqa: BLE001  # 점검이 멈추지 않게, 멈춘 경우를 모은다
        return "crash", f"{type(e).__name__}: {e}"
    return ("partial" if out.get("errors") else "ok"), out


def _texts(out: dict) -> list[str]:
    got = [i.get("text", "") for i in out.get("items", [])] + list(out.get("errors", []))
    got += [str(out[k]) for k in ("note", "notice") if out.get(k)]
    return got


def _bad_text(out: dict) -> list[str]:
    return [t for t in _texts(out) if BAD_TEXT.search(t)]


class Book:
    """점검 결과 장부."""

    def __init__(self, name: str):
        self.name = name
        self.counts: collections.Counter = collections.Counter()
        self.problems: dict[str, list] = collections.defaultdict(list)
        self.samples: list = []

    def note(self, label: str, how: str, out, extra: str = "") -> None:
        self.counts[how] += 1
        if how == "crash":
            self.problems["멈춤(예상 못 한 오류)"].append(f"{label} → {out}")
            return
        if how == "asked":
            self.problems["되물음/안내"].append(f"{label} → {out}")
            return
        for t in _bad_text(out):
            self.problems["이상한 글자가 보임"].append(f"{label} → {t}")
        for e in out.get("errors", []):
            self.problems[f"안내·오류 문구: {re.sub(r'[(].*|^[^:]{1,6}: ', '', e)[:40]}"].append(f"{label} → {e}")
        if extra:
            self.problems[extra].append(label)
        if len(self.samples) < 5:
            self.samples.append({"input": label, "items": [i.get("text") for i in out.get("items", [])][:6],
                                 "errors": out.get("errors", [])})

    def dump(self) -> dict:
        print(f"\n[{self.name}] " + ", ".join(f"{k} {v}" for k, v in self.counts.items()))
        for k, v in self.problems.items():
            print(f"  [{len(v)}건] {k}")
            for line in v[:4]:
                print(f"      - {str(line)[:160]}")
        return {"counts": dict(self.counts), "problems": dict(self.problems), "samples": self.samples}


def _client() -> DataClient:
    return tools.CLIENT_FACTORY(config.today_kst())  # 테스트에서 가짜 응답으로 바꿀 수 있게


def _region_text(r: dict) -> str:
    return f"{r['ctpv']} {r['sgg']}"


# --- 공기·날씨 ----------------------------------------------------------------
def check_air() -> dict:
    book = Book("공기·날씨")
    members = [{"name": "엄마", "age": 40}, {"name": "아들", "age": 8, "conditions": ["천식"]}]
    for i, r in enumerate(regions.table(), 1):
        label = _region_text(r)
        how, out = _call(tools.check_air_weather, members=members, region=label)
        extra = ""
        if how in ("ok", "partial"):
            topics = {it["topic"] for it in out["items"]}
            if "대기질" not in topics:
                extra = "미세먼지 안내가 없음"
            elif "옷차림" not in topics:
                extra = "옷차림(기온) 안내가 없음"
        book.note(label, how, out, extra)
        if i % 32 == 0:
            print(f"  공기·날씨 {i}/256")
    _station_distance(book)
    return book.dump()


def _station_distance(book: Book) -> None:
    """시군구청에서 가장 가까운 측정소가 너무 먼 곳(섬 등)."""
    client = _client()
    from ourhome.sources import datagokr
    cache: dict[str, list] = {}
    for r in regions.table():
        reg = regions.complete({"ctpv": r["ctpv"], "sgg": r["sgg"]})
        found = []
        for addr in reg.get("air_addr") or []:
            if addr not in cache:
                try:
                    cache[addr] = datagokr.air_stations(client, addr)
                except DataUnavailable:
                    cache[addr] = []
            found += cache[addr]
        near = regions.nearest_stations(found, reg["lat"], reg["lon"])
        if near and near[0]["km"] > 20:
            book.problems["가장 가까운 측정소가 20km 넘게 멂"].append(
                f"{_region_text(r)} → {near[0]['station']} {near[0]['km']}km")


# --- 지원 찾기 ----------------------------------------------------------------
def check_welfare() -> dict:
    from ourhome.sources import datagokr
    book = Book("지원 찾기")
    client = _client()
    for i, r in enumerate(regions.table(), 1):
        label = _region_text(r)
        reg = regions.complete({"ctpv": r["ctpv"], "sgg": r["sgg"]})
        rows, used = [], None
        try:
            for ctpv, sgg in reg["welfare_names"]:
                rows = datagokr.welfare_local(client, ctpv, sgg, None, None, None)
                if rows:
                    used = f"{ctpv} {sgg}"
                    break
        except DataUnavailable as e:
            book.problems["지자체 목록 호출 실패"].append(f"{label} → {e}")
            continue
        if not rows:
            book.problems["지자체 지원이 0건(이름 확인 필요)"].append(f"{label} (찾은 이름: {reg['welfare_names']})")
        elif used != f"{reg['welfare_names'][0][0]} {reg['welfare_names'][0][1]}":
            book.counts["옛 이름으로 찾음"] += 1
            book.problems["옛 이름·다른 이름으로만 나옴(정상, 확인용)"].append(f"{label} → {used}")
        if i % 32 == 0:
            print(f"  지원 목록 {i}/256")
    # 시·도마다 첫 시군구 하나는 도구 전체를 실제로(가족 3명)
    fam = [{"name": "엄마", "age": 40}, KID, {"name": "할머니", "age": 78}]
    done = set()
    for r in regions.table():
        if r["ctpv"] in done:
            continue
        done.add(r["ctpv"])
        label = _region_text(r)
        how, out = _call(tools.find_family_support, members=fam, region=label)
        extra = "지원이 하나도 안 나옴" if how in ("ok", "partial") and not out["items"] else ""
        book.note(label, how, out, extra)
    return book.dump()


# --- 약 확인 ------------------------------------------------------------------
def check_medicine() -> dict:
    book = Book("약 확인")
    for name in OTC_NAMES:
        for who, members in (("할머니", [RX_MEMBER]), ("딸 9세", [KID]), ("가족 정보 없이", None)):
            label = f"{name} ({who})"
            how, out = _call(tools.check_medicine, otc_name=name, members=members)
            extra = ""
            if how in ("ok", "partial"):
                topics = [it["topic"] for it in out["items"]]
                if any("찾을 수 없는 약" in it["text"] for it in out["items"]):
                    extra = "약을 못 찾음"
                elif "사려는 약" not in topics and "약 설명" not in " ".join(topics):
                    extra = "약 설명 없이 끝남"
            book.note(label, how, out, extra)
        print(f"  약 {name}")
    _same_answer_any_language(book)
    return book.dump()


# 같은 약을 한글·영어·섞어서 물어도 성분 중복·DUR·약사 메모 결과가 같아야 한다(허가 제품명 그대로 사용)
SAME_OTC = ["타이레놀정500밀리그람(아세트아미노펜)", "판콜에이내복액", "지르텍정(세티리진염산염)",
            "애드빌정(이부프로펜)", "이지엔6애니연질캡슐(이부프로펜)", "부루펜정200밀리그램(이부프로펜)"]
SAME_RX = ["울트라셋이알서방정", "노바스크정5밀리그람(암로디핀베실산염)", "리피토정10밀리그램(아토르바스타틴칼슘삼수화물)",
           "다이아벡스정500밀리그램(메트포르민염산염)", "플라빅스정75밀리그램(클로피도그렐황산염)"]


def _signature(out: dict) -> list[str]:
    """비교용: 이름 바꾸기 안내를 뺀 (주제, 단계) 목록과 약사 메모의 확인 결과 개수."""
    sig = sorted(f"{it['level']}:{it['topic']}" for it in out["items"] if it["topic"] != "약 이름")
    memo = out.get("pharmacist_memo") or ""
    return sig + [f"메모 확인 결과 {memo.count(' / ') + 1 if '확인 결과:' in memo else 0}개"]


def _same_answer_any_language(book: Book) -> None:
    en_of = {ko: en for ko, en, *_ in json.loads((config.DATA_DIR / "drug_names.json").read_text(encoding="utf-8"))["items"]}
    styles = {"한글": lambda ko: ko, "영어": lambda ko: en_of[ko],
              "섞어서": lambda ko: f"{ko} ({en_of[ko]})", "영어+한글": lambda ko: f"{en_of[ko]} {ko}"}
    for otc in [o for o in SAME_OTC if en_of.get(o)]:
        for rx in [r for r in SAME_RX if en_of.get(r)]:
            base = None
            for style, f in styles.items():
                for rx_style in dict.fromkeys(("한글", style)):
                    member = {"name": "할머니", "age": 78, "medicines": [{"name": styles[rx_style](rx), "times": ["아침"]}]}
                    label = f"{f(otc)} + 처방 {styles[rx_style](rx)}"
                    how, out = _call(tools.check_medicine, otc_name=f(otc), members=[member])
                    if how not in ("ok", "partial"):
                        book.note(label, how, out)
                        continue
                    sig = _signature(out)
                    if base is None:
                        base = sig
                    extra = "" if sig == base else f"한글로 물었을 때와 결과가 다름: {sig} ≠ {base}"
                    book.counts[f"말하는 방식 비교({style})"] += 1
                    book.note(label, how, out, extra)
        print(f"  한글·영어 비교 {otc}")


# --- 급식 ---------------------------------------------------------------------
def check_meal(per_kind: int = 2) -> dict:
    book = Book("급식")
    client = _client()
    rnd = random.Random(20261202)
    picked = []
    for atpt in ("B10", "C10", "D10", "E10", "F10", "G10", "H10", "I10", "J10", "K10",
                 "M10", "N10", "P10", "Q10", "R10", "S10", "T10"):
        try:
            rows = [r for r in neis.schools_in_office(client, atpt) if r.get("SD_SCHUL_CODE")]
        except DataUnavailable as e:
            book.problems["학교 목록 못 받음"].append(f"{atpt} → {e}")
            continue
        by_kind = collections.defaultdict(list)
        for r in rows:
            by_kind[r.get("SCHUL_KND_SC_NM") or "?"].append(r)
        for kind, rs in by_kind.items():
            picked += [(kind, r) for r in rnd.sample(rs, min(per_kind, len(rs)))]
    print(f"  급식 점검 학교 {len(picked)}곳")
    for kind, r in picked:
        addr = " ".join((r.get("ORG_RDNMA") or "").split()[:2]) or r.get("LCTN_SC_NM", "")
        name = r["SCHUL_NM"]
        member = {**KID, "school": {"name": name}, "allergies": ["땅콩", "우유"]}
        label = f"[{kind}] {name} ({addr})"
        how, out = _call(tools.check_school_meal, members=[member], region=addr)
        extra = ""
        if how in ("ok", "partial"):
            texts = " ".join(_texts(out))
            if name not in texts:
                extra = "결과에 학교 이름이 없음"
        book.counts[f"종류 {kind}"] += 1
        book.note(label, how, out, extra)
    return book.dump()


# --- 복지 코드 조합 ------------------------------------------------------------
# 사람들이 가구 상황을 적는 여러 말(대상 코드로 바뀌는지 함께 본다)
HOUSEHOLD_WORDS = ["장애인", "장애아동", "발달장애", "한부모", "한부모가정", "조손가정", "다자녀", "기초수급",
                   "차상위계층", "저소득층", "다문화가정", "북한이탈주민", "국가유공자", "보훈", "임신"]


def check_welfare_codes() -> dict:
    """생애주기 7개 × 대상 7개(없음 포함) 조합을 실제 API 가 모두 받는지, 그리고 가구 상황 말·나이별로
    지원 찾기 도구 전체가 멈추지 않는지 본다."""
    from ourhome.rules import welfare
    from ourhome.sources import datagokr
    book = Book("복지 코드 조합")
    client = _client()
    reg = regions.complete({"address": "서울 종로구"})
    for life_name, life in welfare.LIFE_CODES.items():
        for target_name, target in [("대상 없음", None), *welfare.TARGET_CODES.items()]:
            label = f"{life_name}×{target_name}"
            for what, fn in (("중앙", lambda: datagokr.welfare_central(client, life, target, None)),
                             ("지자체", lambda: datagokr.welfare_local(client, reg["ctpv"], reg["sgg"], life, target, None))):
                try:
                    rows = fn()
                    book.counts[f"{what} 호출 정상"] += 1
                    book.counts[f"{what} {'결과 있음' if rows else '0건(조건에 맞는 서비스 없음)'}"] += 1
                except DataUnavailable as e:
                    book.problems[f"{what} 호출 실패"].append(f"{label} → {e}")
        print(f"  복지 코드 {life_name}")
    for word in HOUSEHOLD_WORDS:
        for age in (0, 4, 9, 15, 24, 40, 70, 95):
            label = f"{age}세 {word}"
            how, out = _call(tools.find_family_support, members=[{"name": "엄마" if age >= 19 else "딸", "age": age,
                                                                 "household": [word]}], region="서울 종로구")
            book.note(label, how, out)
        print(f"  가구 상황 {word}")
    return book.dump()


CHECKS = {"air": check_air, "welfare": check_welfare, "welfare_codes": check_welfare_codes,
          "medicine": check_medicine, "meal": check_meal}


def main() -> None:
    want = sys.argv[1:] or list(CHECKS)
    unknown = [w for w in want if w not in CHECKS]
    if unknown:
        print(f"모르는 점검: {unknown}. 고를 수 있는 것: {', '.join(CHECKS)}")
        sys.exit(2)
    t0 = time.monotonic()
    try:
        old = json.loads(REPORT.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        old = {}
    report = {**old, "date": config.today_kst()}
    for w in want:
        print(f"\n== {w} 점검 중…")
        report[w] = CHECKS[w]()
    REPORT.write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"\n자세한 목록: {REPORT.name} ({time.monotonic() - t0:.0f}초)")


if __name__ == "__main__":
    main()
