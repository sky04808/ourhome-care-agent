"""설정값. API 키는 환경변수에서만 읽는다(코드·저장소에 절대 적지 않음)."""
from __future__ import annotations

import datetime as dt
import os
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data"
SNAPSHOT_DIR = ROOT / "snapshots"
# 서버에 따라 앱 폴더에 쓰지 못할 수 있어서 바꿀 수 있게 둔다(못 쓰면 client 가 임시 폴더로 옮김)
CACHE_DIR = Path(os.environ.get("OURHOME_CACHE_DIR") or ROOT / "cache")

# 한국은 서머타임이 없어 UTC+9 고정으로 충분하다. (윈도우는 시간대 DB가 없어 ZoneInfo 를 쓰지 않음)
KST = dt.timezone(dt.timedelta(hours=9), "KST")

# 심사용 기준일. 이날 오전 7시 공공데이터 응답을 snapshots/ 에 저장해 재생한다.
JUDGING_BASE_DATE = "2026-12-09"
# 기준일 데이터에서 '아침' 값으로 쓰는 시각
MORNING_HOUR = 7


def load_dotenv(path: Path = ROOT / ".env") -> None:
    """의존성 없이 .env 를 읽는다. 이미 설정된 환경변수는 덮어쓰지 않는다."""
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8-sig").splitlines():  # 메모장 BOM 허용
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        os.environ.setdefault(k.strip(), v.strip())


load_dotenv()


def now_kst_hour() -> int:
    return dt.datetime.now(KST).hour


# 기상청 단기예보 05시 발표는 05:10 쯤부터 받을 수 있다. 그 전(새벽)에는 '현재 이후의 base_time' 오류가 난다.
KMA_0500_READY = (5, 10)


def kma_base(date_iso: str, now: dt.datetime | None = None) -> tuple[str, str]:
    """단기예보 발표 기준(base_date, base_time). 평소에는 그날 05시 발표(아침 7시 기준과 같음).
    미래 날짜는 오늘 기준 최신 발표를 쓴다.

    오늘 새벽 05:10 전에는 아직 05시 발표가 없으므로 전날 23시 발표를 쓴다(그날 예보가 들어 있음).
    """
    now = now or dt.datetime.now(KST)
    # 내일·모레를 물으면 아직 그날 발표가 없으므로 지금 받을 수 있는 가장 최신 발표(그 안에 내일·모레 예보가 있음)를 쓴다
    if date_iso > now.date().isoformat():
        date_iso = now.date().isoformat()
    if date_iso == now.date().isoformat() and (now.hour, now.minute) < KMA_0500_READY:
        prev = dt.date.fromisoformat(date_iso) - dt.timedelta(days=1)
        return prev.strftime("%Y%m%d"), "2300"
    return ymd(date_iso), "0500"


def neis_key() -> str:
    return os.environ.get("NEIS_API_KEY", "")


def data_go_kr_key() -> str:
    return os.environ.get("DATA_GO_KR_API_KEY", "")


def snapshot_mode() -> str:
    return os.environ.get("OURHOME_SNAPSHOT_MODE", "auto").lower()


def today_kst() -> str:
    return dt.datetime.now(KST).date().isoformat()


RELATIVE_DAYS = {"오늘": 0, "today": 0, "내일": 1, "tomorrow": 1, "모레": 2, "내일모레": 2, "어제": -1, "yesterday": -1}


def parse_date(value: str | None) -> str:
    """'2026-12-08', '20261208', '2026.12.08', '2026-12-08T07:00:00', '12월 8일', '내일' → 'YYYY-MM-DD'(한국 날짜).

    비어 있으면 오늘. '내일'처럼 말한 날짜는 서버가 한국 시간으로 계산한다(모델이 UTC 날짜로 하루 어긋나지 않게).
    """
    if not value or not str(value).strip():
        return today_kst()
    v = str(value).strip()
    today = dt.date.fromisoformat(today_kst())
    rel = re.sub(r"\s+", "", v).lower()
    if rel in RELATIVE_DAYS:
        return (today + dt.timedelta(days=RELATIVE_DAYS[rel])).isoformat()
    hint = f"날짜를 알 수 없어요: {value}. 2026-12-08 처럼 연-월-일로 알려 주세요."
    # '2026-12-8', '2026. 1. 5.'처럼 월·일이 한 자리여도 받고, 뒤에 시각이 붙어도 날짜만 쓴다
    parts = re.findall(r"\d+", v)
    if len(parts) >= 3 and len(parts[0]) == 4 and all(1 <= len(p) <= 2 for p in parts[1:3]):
        y, mo, da = (int(p) for p in parts[:3])
    elif len(parts) == 2 and all(1 <= len(p) <= 2 for p in parts) and re.search(r"월|/|\.|-", v):
        y, mo, da = today.year, int(parts[0]), int(parts[1])  # '12월 8일': 올해
    else:
        digits = "".join(parts)
        if len(digits) not in (8, 12, 14) or len(parts) > 2:
            raise ValueError(hint)
        y, mo, da = int(digits[:4]), int(digits[4:6]), int(digits[6:8])
    try:
        d = dt.date(y, mo, da)
    except ValueError as e:  # 13월, 45일 같은 없는 날짜
        raise ValueError(hint) from e
    return d.isoformat()


def ymd(date_iso: str) -> str:
    return date_iso.replace("-", "")


# --- 기관 API 주소 ---------------------------------------------------------
# 확인 필요(TODO-VERIFY): 아래 경로와 버전은 각 기관 기술문서로 한 번 더 확인한다.
NEIS_BASE = "https://open.neis.go.kr/hub"
AIRKOREA_REALTIME = "https://apis.data.go.kr/B552584/ArpltnInforInqireSvc/getMsrstnAcctoRltmMesureDnsty"
AIRKOREA_STATIONS = "https://apis.data.go.kr/B552584/MsrstnInfoInqireSvc/getMsrstnList"
AIRKOREA_FORECAST = "https://apis.data.go.kr/B552584/ArpltnInforInqireSvc/getMinuDustFrcstDspth"
KMA_VILAGE_FCST = "https://apis.data.go.kr/1360000/VilageFcstInfoService_2.0/getVilageFcst"
KMA_WARNING_STATUS = "https://apis.data.go.kr/1360000/WthrWrnInfoService/getPwnStatus"
DUR_BASE = "https://apis.data.go.kr/1471000/DURPrdlstInfoService03"
EASY_DRUG = "https://apis.data.go.kr/1471000/DrbEasyDrugInfoService/getDrbEasyDrugList"
# 2026-12-01 실제 호출: 06 은 HTTP 400. 공공데이터포털 안내 기준 현재 버전은 08
DRUG_PERMIT = "https://apis.data.go.kr/1471000/DrugPrdtPrmsnInfoService08/getDrugPrdtPrmsnInq08"
WELFARE_CENTRAL_LIST = "https://apis.data.go.kr/B554287/NationalWelfareInformationsV001/NationalWelfarelistV001"
WELFARE_CENTRAL_DETAIL = "https://apis.data.go.kr/B554287/NationalWelfareInformationsV001/NationalWelfaredetailedV001"
WELFARE_LOCAL_LIST = "https://apis.data.go.kr/B554287/LocalGovernmentWelfareInformations/LcgvWelfarelist"
WELFARE_LOCAL_DETAIL = "https://apis.data.go.kr/B554287/LocalGovernmentWelfareInformations/LcgvWelfaredetailed"
HOLIDAY = "https://apis.data.go.kr/B090041/openapi/service/SpcdeInfoService/getRestDeInfo"
