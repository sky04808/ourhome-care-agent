"""공공데이터 호출 층.

- 기준일 저장본(snapshots/<날짜>/)이 있으면 그 원본 응답을 그대로 재생한다.
  → 심사위원이 언제 실행해도 같은 판정이 나온다.
- 저장본이 없으면 실시간으로 부르고, 같은 날 같은 요청은 cache/<날짜>/ 에 저장해 다시 쓴다.
- record 모드에서는 실시간 응답을 snapshots/<날짜>/ 에 저장한다(기준일 아침에 실행).

판정 로직은 이 층이 돌려주는 '원본 텍스트'만 보므로, 재생과 실시간의 처리 과정이 같다.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import logging
import os
import re
import tempfile
import threading
import time
import urllib.parse
from pathlib import Path
from typing import Callable

import requests

from . import config

log = logging.getLogger(__name__)

SECRET_PARAMS = {"serviceKey", "KEY"}
# 복지 API는 8초 안에 답하지 않는 경우가 있었다(2026-12-01 종로구 ReadTimeout)
HTTP_TIMEOUT = 15
# 복지 API는 새벽에 20초 넘게 걸린 적도 많았다(2026-12-02 전국 점검: 시군구 256곳 중 38곳 15초 초과)
# 배포 서버에서는 강남구 지자체 목록 하나가 30초를 넘겨 매번 실패했다(2026-12-03). 가족 지원 찾기는
# 상한(tools.TOOL_BUDGET) 안에 먼저 답하고 이 호출은 뒤에서 계속 기다리므로, 길게 기다려 캐시에 남게 한다.
SLOW_TIMEOUT = 60


def _timeout(url: str) -> int:
    return SLOW_TIMEOUT if "welfare" in url.lower() else HTTP_TIMEOUT


class DataUnavailable(Exception):
    """기관 API가 응답하지 않거나 저장본에 해당 응답이 없을 때."""

    def __init__(self, source: str, reason: str):
        super().__init__(f"{source}: {reason}")
        self.source = source
        self.reason = reason


def request_key(url: str, params: dict) -> str:
    """키 값은 빼고 주소와 조건만으로 요청을 구분한다(저장본에 키가 들어가지 않게)."""
    clean = {k: str(v) for k, v in params.items() if k not in SECRET_PARAMS}
    raw = url + "?" + json.dumps(clean, sort_keys=True, ensure_ascii=False)
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:20]


# 기준일 저장본에 없는 조회라도 날짜와 상관없는 자료(약 정보, 학교·급식 기록, 복지 목록, 공휴일, 측정소 목록)는
# 실시간으로 받아 답한다. 심사위원이 시나리오에 없는 약을 물어도 '저장본에 없어요'로 끝나지 않게.
# 미세먼지·예보·특보처럼 그날 아침 값이어야 하는 것은 실시간으로 대신하지 않는다(다른 날 값이 섞이므로).
DATELESS_SOURCES = {"mfds", "neis", "welfare", "kasi"}
DATELESS_URL_PARTS = ("MsrstnInfoInqireSvc",)
# 기관이 늦을 때 최근 며칠 안의 같은 조회로 대신 답해도 되는 자료(복지 목록·상세는 자주 바뀌지 않음)
RECENT_COPY_SOURCES = {"welfare"}
RECENT_COPY_DAYS = 7

def clean_rows(items) -> list[dict]:
    """기관 응답의 항목을 '글자 값만 있는 dict 목록'으로 맞춘다.

    빈 값(None), 숫자, 예상 밖의 목록·dict 가 섞여 와도 판정 코드가 멈추지 않게 한다.
    (값이 비면 빈 글자로, 숫자는 글자로. 안쪽에 목록·dict 가 오면 그 칸은 비운다)
    """
    out = []
    for row in items or []:
        if not isinstance(row, dict):
            continue
        out.append({str(k): ("" if v is None or isinstance(v, (dict, list)) else str(v).strip())
                    for k, v in row.items()})
    return out


Fetcher = Callable[[str, dict], str]
# 응답이 기관 오류(키 오류, 필수값 누락 등)이면 DataUnavailable 을 내는 함수
Checker = Callable[[str], object]


_ERR_TAG = re.compile(r"<(?:errMsg|returnAuthMsg|returnReasonCode)>\s*([^<]+?)\s*</")


def _api_error_code(body: str) -> str:
    """공공데이터포털 오류 응답(XML)에서 오류 이름만 뽑는다. 예: LIMITED_NUMBER_OF_SERVICE_REQUESTS_EXCEEDS_ERROR"""
    found = [m for m in _ERR_TAG.findall(body or "") if m.upper() != "SERVICE ERROR"]
    return next((m for m in found if "_" in m), found[0] if found else "")


def _http_get(url: str, params: dict) -> str:
    last_err: Exception | None = None
    for attempt in range(2):
        try:
            r = requests.get(url, params=params, timeout=_timeout(url))
            r.raise_for_status()
            r.encoding = r.encoding or "utf-8"
            return r.text
        except requests.RequestException as e:  # 한 번만 다시 시도
            last_err = e
            limited = getattr(getattr(e, "response", None), "status_code", None) == 429
            time.sleep(1.5 if limited else 0.5 * (attempt + 1))  # 초당 한도면 조금 쉬었다가
    resp = getattr(last_err, "response", None)
    if resp is not None:
        body = " ".join((resp.text or "").split())
        for k in SECRET_PARAMS:  # 응답에 키가 되돌아오는 경우를 대비해 가린다(URL 인코딩된 모양까지)
            if params.get(k):
                raw = str(params[k])
                for shown in {raw, urllib.parse.quote(raw, safe=""), urllib.parse.quote_plus(raw)}:
                    body = body.replace(shown, "***")
        code = _api_error_code(body)
        if resp.status_code == 429 or "LIMITED_NUMBER" in code:
            # 공공데이터포털 이용 한도. 사용자 안내 문장에 XML 이 그대로 나가지 않게 짧게 쓴다.
            when = "1초당" if "PER_SECOND" in code else "하루"
            detail = f"기관 API {when} 이용 한도 초과, HTTP {resp.status_code}" + (f" {code}" if code else "")
        else:
            # 기관 오류 본문(HTML·XML)은 사용자 답에 넣지 않고 서버 로그에만 남긴다
            log.warning("기관 오류 응답 %s HTTP %s: %s", url.split("/")[-1], resp.status_code, body[:300])
            detail = f"HTTP {resp.status_code}" + (f" {code}" if code else "")
    else:
        detail = type(last_err).__name__
    raise DataUnavailable(url.split("/")[-1], f"응답 없음 ({detail})")


_SHARED_CACHE_FALLBACK: dict[str, Path] = {}


def cache_status() -> dict:
    """/health 용: 오늘 캐시가 어디에 몇 개 있는지(배포 서버에서 캐시가 쌓이는지 확인)."""
    base = _SHARED_CACHE_FALLBACK.get("dir") or config.CACHE_DIR
    today = base / config.today_kst()
    try:
        files = sum(1 for _ in today.rglob("*.json")) if today.exists() else 0
    except OSError:
        files = -1
    return {"cache_dir": "임시 폴더" if "dir" in _SHARED_CACHE_FALLBACK else "앱 폴더", "cached_today": files}


def _write_json(target: Path, record: dict) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    # 동시에 여러 요청이 같은 파일을 쓰더라도 반쯤 쓴 파일을 읽지 않도록 임시 파일에 쓴 뒤 바꿔 끼운다
    tmp = target.with_name(f"{target.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    tmp.write_text(json.dumps(record, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, target)


class DataClient:
    def __init__(self, as_of: str, mode: str | None = None, fetcher: Fetcher | None = None,
                 snapshot_root: Path | None = None, cache_root: Path | None = None,
                 live_fallback: bool = True):
        self.as_of = as_of
        self.mode = (mode or config.snapshot_mode()).lower()
        self.fetcher = fetcher or _http_get
        self.snapshot_dir = (snapshot_root or config.SNAPSHOT_DIR) / as_of
        # 앞선 요청이 앱 폴더에 쓰지 못해 임시 폴더로 옮겼다면, 새 요청도 그 폴더에서 찾고 쓴다
        base = cache_root or _SHARED_CACHE_FALLBACK.get("dir") or config.CACHE_DIR
        self.cache_dir = base / config.today_kst()
        self._cache_root_given = cache_root is not None
        self._memo: dict[str, str] = {}
        self.live_fallback = live_fallback
        # True 면 저장본·캐시·이미 받은 응답만 쓰고 새로 부르지 않는다(도구 응답 시간 상한, tools._prefetch)
        self.no_new_calls = False
        self.stale_days: dict[str, int] = {}  # 최근 저장본으로 대신 답한 자료와 며칠 전 것인지

    @property
    def replaying(self) -> bool:
        return self.mode == "auto" and self.snapshot_dir.is_dir()

    def source_note(self) -> str:
        if self.replaying:
            return f"{self.as_of} 오전 {config.MORNING_HOUR}시 공공데이터 기준(저장본)"
        return f"{self.as_of} 실시간 공공데이터 기준"

    def get(self, source: str, url: str, params: dict, check: Checker | None = None,
            hourly: bool = False) -> str:
        """check 로 오류로 판정된 응답은 캐시·저장본에 남기지 않는다.
        (키를 고친 뒤에도 그날 내내 예전 오류가 다시 나오는 일을 막는다)

        hourly=True(미세먼지 실시간처럼 한 시간마다 바뀌는 값)면 당일 캐시를 시각별로 따로 둔다.
        기준일 저장본(record·재생)은 그대로라 재실행 결과는 바뀌지 않는다.
        """
        key = f"{source}/{request_key(url, params)}"
        cache_key = key
        if hourly and not self.replaying and self.mode != "record":
            cache_key = f"{key}@{config.now_kst_hour():02d}"
        if cache_key in self._memo:
            return self._memo[cache_key]
        text = self._get_uncached(source, key, url, params, check, cache_key)
        self._memo[cache_key] = text
        return text


    def _recent_copy(self, source: str, key: str) -> str | None:
        """복지 목록은 하루이틀 사이 거의 바뀌지 않는다. 기관이 늦거나 실패하면 최근 7일 안에 받아 둔 같은 조회를 쓰고,
        어느 날 자료인지 stale_days 에 남긴다(답에 '며칠 전 자료'라고 알린다). 그 밖의 자료(날씨·급식 등)는 쓰지 않는다."""
        if source not in RECENT_COPY_SOURCES:
            return None
        today = dt.date.fromisoformat(config.today_kst())
        base = self.cache_dir.parent
        for back in range(1, RECENT_COPY_DAYS + 1):
            day = (today - dt.timedelta(days=back)).isoformat()
            f = base / day / f"{key}.json"
            try:
                body = json.loads(f.read_text(encoding="utf-8"))["body"]
            except (OSError, ValueError, KeyError):
                continue
            self.stale_days[source] = max(self.stale_days.get(source, 0), back)
            return body
        return None

    def _get_uncached(self, source: str, key: str, url: str, params: dict, check: Checker | None,
                      cache_key: str | None = None) -> str:
        snap = self.snapshot_dir / f"{key}.json"
        if self.replaying:
            if snap.exists():
                return json.loads(snap.read_text(encoding="utf-8"))["body"]
            dateless = source in DATELESS_SOURCES or any(p in url for p in DATELESS_URL_PARTS)
            if not (self.live_fallback and dateless):
                raise DataUnavailable(source, "기준일 저장본에 이 조회가 없어요")

        cached = self.cache_dir / f"{cache_key or key}.json"
        if self.mode != "record" and cached.exists():
            try:
                return json.loads(cached.read_text(encoding="utf-8"))["body"]
            except (ValueError, KeyError, OSError):
                pass  # 깨진 캐시 파일은 무시하고 새로 받는다

        if self.no_new_calls:
            recent = self._recent_copy(source, key)
            if recent is not None:
                return recent
            raise DataUnavailable(source, "기관 응답이 늦어 이번 답에서는 뺐어요")
        try:
            body = self.fetcher(url, params)
        except DataUnavailable:
            recent = self._recent_copy(source, key)
            if recent is not None:
                return recent
            raise
        if check is not None:
            check(body)  # 오류 응답이면 여기서 DataUnavailable 이 나고, 아무것도 저장하지 않는다
        record = {
            "source": source,
            "url": url,
            "params": {k: v for k, v in params.items() if k not in SECRET_PARAMS},
            "fetched_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
            "body": body,
        }
        if self.mode == "record":
            _write_json(snap, record)  # 기준일 저장본은 꼭 남아야 하므로 실패하면 그대로 알린다
            return body
        try:
            _write_json(cached, record)
        except OSError as e:
            # 배포 서버에서 앱 폴더가 읽기 전용이면 임시 폴더로 옮긴다. 거기도 안 되면 캐시 없이 답한다.
            # (당일 캐시는 호출을 아끼는 용도일 뿐이라, 못 써도 답은 그대로 나가야 한다)
            fallback = Path(tempfile.gettempdir()) / "ourhome-cache" / self.cache_dir.name
            if self.cache_dir != fallback:
                log.warning("캐시 폴더에 쓸 수 없어 임시 폴더로 옮겨요: %s (%s)", self.cache_dir, e)
                self.cache_dir = fallback
                if not self._cache_root_given:  # 이후 모든 요청이 같은 곳을 보게(2026-12-03: 요청마다 따로 옮겨 캐시를 못 찾음)
                    _SHARED_CACHE_FALLBACK["dir"] = fallback.parent
                try:
                    _write_json(fallback / cached.relative_to(cached.parents[1]), record)
                except OSError as e2:
                    log.warning("임시 폴더에도 캐시를 쓸 수 없어 캐시 없이 답해요: %s", e2)
        return body
