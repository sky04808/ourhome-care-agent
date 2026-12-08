"""아침 알림: 정해진 시각(기본 07:00 KST)에 배포된 에이전트에게 브리핑 질문을 대신 보내고,
받은 답을 휴대폰 알림 화면(/briefing)에 띄운다.

빌더 에이전트는 누가 물어봐야만 답하므로, 이 서버가 '알람 시계' 역할을 한다.
판정과 문장은 모두 배포된 에이전트 엔드포인트가 만든 그대로다(여기서 지어내지 않는다).

환경변수(Cloudtype 시크릿):
- OURHOME_AGENT_URL: 배포된 에이전트 호출 주소(…/agent/v1/run). 없으면 알림을 만들지 않는다.
- OURHOME_AGENT_KEY: 그 호출에 쓰는 x-api-key. 값은 로그·화면에 내보내지 않는다.
- OURHOME_BRIEF_TOKEN: /briefing/run(지금 바로 만들기)에 필요한 비밀 값. 없으면 그 주소는 꺼진다.
- OURHOME_PUBLIC_URL: 이 서버의 공개 주소(https://…cloudtype.app). 있으면 도구 결과에 알림 화면 전체 주소(page_url)를 준다.
- OURHOME_BRIEF_DAILY_RESET=1: 날짜가 바뀌면 누가 바꿔 놓았든 기본 설정(07:00, 테스트 가족 3)으로 되돌린다(심사 기간용).
- OURHOME_BRIEF_OPEN=1: 테스트 가족 질문이 아닌 질문도 저장한다. 알림 설정은 서버에 하나뿐이고 /briefing 은
  공개 화면이라, 켜면 누구나 바꾼 질문의 답이 공개된다. 여러 사용자용 알림(사용자별 저장·로그인)은 실서비스 과제.
"""
from __future__ import annotations

import datetime as dt
import html
import json
import logging
import os
import re
import tempfile
import threading
import time
import urllib.request
from pathlib import Path

from . import config

log = logging.getLogger("ourhome.briefing")

DEFAULT_TIME = "07:00"
DEFAULT_QUESTION = "테스트 가족 3, 오늘 우리 집 챙길 거 뭐야?"
KEEP = 7  # 알림 화면에 남기는 지난 브리핑 수
MAX_RUNS_PER_DAY = 6  # 시각을 계속 바꿔 호출을 늘리는 것을 막는다
CATCH_UP_SECONDS = 3600  # 그 시각에 서버가 꺼져 있었으면 1시간 안에는 늦게라도 보낸다
_FAMILY_Q = re.compile(r"테스트\s*가족\s*([1-4])")
_lock = threading.Lock()


# --- 설정·기록 파일 ---------------------------------------------------------
def _state_path() -> Path:
    for base in (config.CACHE_DIR, Path(tempfile.gettempdir()) / "ourhome-cache"):
        try:
            base.mkdir(parents=True, exist_ok=True)
            probe = base / ".briefing-write-test"
            probe.write_text("ok", encoding="utf-8")
            probe.unlink()
            return base / "briefing.json"
        except OSError:
            continue
    return Path(tempfile.gettempdir()) / "briefing.json"


def load() -> dict:
    try:
        data = json.loads(_state_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = {}
    data.setdefault("time", DEFAULT_TIME)
    data.setdefault("question", DEFAULT_QUESTION)
    data.setdefault("enabled", True)
    data.setdefault("history", [])
    return data


def _save(data: dict) -> None:
    p = _state_path()
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(p)


def parse_time(text: str) -> str:
    """'7시', '6시 반', '오전 6:30', '06:30', '7' → 'HH:MM'. 알 수 없으면 ValueError."""
    t = (text or "").strip().replace(" ", "")
    pm = t.startswith(("오후", "저녁", "밤")) or t.lower().startswith("pm")
    t = re.sub(r"^(오전|오후|아침|저녁|밤|am|pm)", "", t, flags=re.I)
    m = re.fullmatch(r"(\d{1,2})(?::|시)?(?:(\d{1,2})분?|(반))?(?:시)?", t)
    if not m:
        raise ValueError("알림 시각은 '7시', '6시 반', '06:30'처럼 알려 주세요.")
    h = int(m.group(1))
    minute = 30 if m.group(3) else int(m.group(2) or 0)
    if pm and h < 12:
        h += 12
    if not (0 <= h <= 23 and 0 <= minute <= 59):
        raise ValueError("알림 시각은 0시부터 23시 59분 사이로 알려 주세요.")
    return f"{h:02d}:{minute:02d}"


def check_question(question: str) -> str:
    """알림 질문은 테스트 가족 브리핑 문장으로만 저장한다(공개 화면에 다른 사람의 가족 정보·임의 문장이 뜨지 않게)."""
    q = " ".join((question or "").split())[:300]
    if os.environ.get("OURHOME_BRIEF_OPEN") == "1":
        return q
    m = _FAMILY_Q.search(q)
    if not m:
        raise ValueError("지금은 심사용 데모라 테스트 가족 1~4의 아침 알림만 설정할 수 있어요. "
                         "예) 테스트 가족 3, 오늘 우리 집 챙길 거 뭐야?")
    return f"테스트 가족 {m.group(1)}, 오늘 우리 집 챙길 거 뭐야?"


def set_schedule(time_text: str | None = None, question: str | None = None, enabled: bool | None = None) -> dict:
    """알림 시각·질문을 저장한다(MCP 도구 set_morning_briefing 이 부른다)."""
    with _lock:
        data = load()
        if question and question.strip():
            data["question"] = check_question(question)
        if time_text:
            data["time"] = parse_time(time_text)
            now = dt.datetime.now(config.KST)
            if now.strftime("%H:%M") >= data["time"]:  # 이미 지난 시각으로 바꾸면 오늘은 보내지 않고 내일부터
                data["last_run"] = f"{now.date()} {data['time']}"
        if enabled is not None:
            data["enabled"] = bool(enabled)
        _save(data)
    return status(data)


def status(data: dict | None = None) -> dict:
    data = data or load()
    nxt = next_run(data["time"]) if data["enabled"] else None
    return {
        "enabled": data["enabled"], "time": data["time"], "question": data["question"],
        "next_run_kst": nxt.strftime("%Y-%m-%d %H:%M") if nxt else None,
        "agent_connected": bool(os.environ.get("OURHOME_AGENT_URL") and os.environ.get("OURHOME_AGENT_KEY")),
        "page": "/briefing",
        # 심사위원이 알림 화면을 열어 볼 수 있게 전체 주소도 준다(OURHOME_PUBLIC_URL = 서버 공개 주소)
        **({"page_url": os.environ["OURHOME_PUBLIC_URL"].rstrip("/") + "/briefing"}
           if os.environ.get("OURHOME_PUBLIC_URL") else {}),
        # 채팅에서 "오늘 아침 알림 보여줘"라고 하면 마지막으로 만든 알림을 그대로 보여 준다(플랫폼 밖으로 보내지 않음)
        "latest_briefing": latest(data),
    }


def latest(data: dict) -> dict | None:
    for e in data.get("history") or []:
        if e.get("ok") and e.get("text"):
            return {"at": e["at"], "question": e["question"], "text": e["text"]}
        return {"at": e.get("at"), "question": e.get("question"), "error": e.get("error")}
    return None


def next_run(hhmm: str, now: dt.datetime | None = None) -> dt.datetime:
    now = now or dt.datetime.now(config.KST)
    h, m = (int(x) for x in hhmm.split(":"))
    run = now.replace(hour=h, minute=m, second=0, microsecond=0)
    return run if run > now else run + dt.timedelta(days=1)


# --- 에이전트 호출 ---------------------------------------------------------
def _request_body(question: str) -> bytes:
    """빌더 배포 엔드포인트 요청 본문. 모양이 다르면 OURHOME_AGENT_BODY 로 바꾼다({question} 자리에 질문)."""
    tpl = os.environ.get("OURHOME_AGENT_BODY")
    if tpl:
        return tpl.replace("{question}", json.dumps(question, ensure_ascii=False)[1:-1]).encode("utf-8")
    # 세션을 실행마다 새로 둔다: 앞 대화가 브리핑에 섞이지 않게(재실행 일관성)
    body = {"input_value": question, "input_type": "chat", "output_type": "chat",
            "session_id": f"morning-briefing-{dt.datetime.now(config.KST):%Y%m%d-%H%M%S}"}
    return json.dumps(body, ensure_ascii=False).encode("utf-8")


def extract_text(payload) -> str:
    """응답에서 답 글을 꺼낸다. 문서상 위치는 outputs[0].outputs[0].results.message.text."""
    try:
        return payload["outputs"][0]["outputs"][0]["results"]["message"]["text"]
    except (KeyError, IndexError, TypeError):
        pass
    for path in (("message", "text"), ("result",), ("text",), ("output",)):
        cur = payload
        try:
            for k in path:
                cur = cur[k]
            if isinstance(cur, str):
                return cur
        except (KeyError, TypeError):
            continue
    raise ValueError("에이전트 응답에서 답 글을 찾지 못했어요")


def call_agent(question: str, timeout: float = 180) -> str:
    url, key = os.environ.get("OURHOME_AGENT_URL"), os.environ.get("OURHOME_AGENT_KEY")
    if not (url and key):
        raise RuntimeError("에이전트 호출 주소나 키가 설정되지 않았어요")
    req = urllib.request.Request(url, data=_request_body(question), method="POST",
                                 headers={"Content-Type": "application/json", "x-api-key": key})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        text = extract_text(json.loads(r.read().decode("utf-8")))
    if not isinstance(text, str) or not text.strip():
        raise ValueError("에이전트 응답에 답 글이 없어요")
    return text


def run_now(caller=call_agent) -> dict:
    """브리핑 한 번 만들어 기록에 더한다. 실패도 기록해 화면에 정직하게 보여 준다."""
    data = load()
    started = dt.datetime.now(config.KST)
    entry = {"at": started.strftime("%Y-%m-%d %H:%M"), "question": data["question"]}
    try:
        entry["text"] = caller(data["question"])
        entry["ok"] = True
    except Exception as e:  # noqa: BLE001
        entry["ok"] = False
        entry["error"] = f"브리핑을 받지 못했어요({type(e).__name__}). 잠시 뒤 다시 시도해요."
        log.warning("아침 알림 호출 실패: %s", type(e).__name__)
    entry["seconds"] = round((dt.datetime.now(config.KST) - started).total_seconds(), 1)
    with _lock:
        data = load()
        data["history"] = ([entry] + data["history"])[:KEEP]
        _save(data)
    return entry


def due(data: dict, now: dt.datetime) -> str | None:
    """지금 보내야 하면 그 열쇠('YYYY-MM-DD HH:MM'), 아니면 None. 1시간 안에 놓친 알림은 보충한다."""
    if not data.get("enabled"):
        return None
    h, m = (int(x) for x in data["time"].split(":"))
    late = (now - now.replace(hour=h, minute=m, second=0, microsecond=0)).total_seconds()
    key = f"{now.date()} {data['time']}"
    runs = (data.get("runs") or {}).get(str(now.date()), 0)
    if 0 <= late < CATCH_UP_SECONDS and data.get("last_run") != key and runs < MAX_RUNS_PER_DAY:
        return key
    return None


def tick(now: dt.datetime | None = None, last_day: dt.date | None = None, caller=None,
         retry_wait: float = 300) -> dt.date:
    """타이머 한 바퀴. 보낼 차례면 먼저 기록해 두고(재시작해도 두 번 보내지 않게) 브리핑을 만든다."""
    now = now or dt.datetime.now(config.KST)
    if os.environ.get("OURHOME_BRIEF_DAILY_RESET") == "1" and last_day not in (None, now.date()):
        with _lock:  # 심사 기간: 누가 바꿔 놓아도 날이 바뀌면 기본값으로
            data = load()
            data.update(time=DEFAULT_TIME, question=DEFAULT_QUESTION, enabled=True)
            _save(data)
    with _lock:
        data = load()
        key = due(data, now)
        if key:
            data["last_run"] = key
            data["runs"] = {str(now.date()): (data.get("runs") or {}).get(str(now.date()), 0) + 1}
            _save(data)
    if key:
        caller = caller or call_agent
        if not run_now(caller)["ok"]:  # 한 번 실패하면 5분 뒤 한 번 더
            time.sleep(retry_wait)
            run_now(caller)
    return now.date()


def _loop() -> None:
    last_day = None
    while True:
        try:
            last_day = tick(last_day=last_day)
        except Exception:  # noqa: BLE001  # 타이머가 죽으면 그 뒤 알림이 모두 사라진다
            log.exception("아침 알림 타이머 오류")
        time.sleep(20)


def start() -> None:
    if os.environ.get("OURHOME_BRIEFING", "1") == "0" or source_url():  # 화면만 보여 주는 서버는 직접 부르지 않는다
        return
    threading.Thread(target=_loop, name="briefing", daemon=True).start()


# --- 알림 화면 ---------------------------------------------------------------
def _md_to_html(text: str) -> str:
    """에이전트 답(마크다운 일부)을 안전하게 보여 준다: 굵게, 목록, 인용, 줄바꿈만."""
    out, in_list = [], False
    for raw in text.splitlines():
        line = html.escape(raw)
        line = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", line)
        stripped = line.lstrip()
        if stripped.startswith(("- ", "* ")):
            if not in_list:
                out.append("<ul>")
                in_list = True
            depth = "sub" if len(line) - len(stripped) >= 2 else ""
            out.append(f'<li class="{depth}">{stripped[2:]}</li>')
            continue
        if in_list:
            out.append("</ul>")
            in_list = False
        if stripped.startswith("&gt;"):
            out.append(f"<blockquote>{stripped[4:].strip()}</blockquote>")
        elif stripped:
            out.append(f"<p>{stripped}</p>")
    if in_list:
        out.append("</ul>")
    return "\n".join(out)


PAGE = """<!doctype html><html lang="ko"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>우리집 돌봄 비서 알림</title>
<style>
:root{{--bg:#f4f1ea;--card:#fffdf8;--ink:#1f2a2e;--muted:#6b7478;--accent:#1d6f5f;--warn:#b3261e;--line:#e4ddd0}}
@media (prefers-color-scheme:dark){{:root{{--bg:#15191b;--card:#1f2528;--ink:#eef1ef;--muted:#9aa4a7;--accent:#5fc3ad;--warn:#ff8a80;--line:#30383b}}}}
*{{box-sizing:border-box}}body{{margin:0;background:var(--bg);color:var(--ink);font:16px/1.55 -apple-system,"Apple SD Gothic Neo","Noto Sans KR",sans-serif}}
main{{max-width:480px;margin:0 auto;padding:16px}}
header{{display:flex;justify-content:space-between;align-items:baseline;margin:8px 0 16px}}
h1{{font-size:18px;margin:0}}.muted{{color:var(--muted);font-size:13px}}
.card{{background:var(--card);border:1px solid var(--line);border-radius:16px;padding:16px;margin-bottom:12px;box-shadow:0 1px 2px rgba(0,0,0,.04)}}
.top{{display:flex;gap:10px;align-items:center;margin-bottom:8px}}.bell{{width:34px;height:34px;border-radius:10px;background:var(--accent);color:#fff;display:grid;place-items:center;font-size:18px}}
.err{{color:var(--warn)}}ul{{padding-left:18px;margin:6px 0}}li.sub{{margin-left:16px;list-style:circle}}p{{margin:6px 0}}
blockquote{{margin:6px 0;padding:6px 10px;border-left:3px solid var(--accent);color:var(--muted)}}
details summary{{cursor:pointer;color:var(--muted);font-size:14px}}
</style></head><body><main>
<header><h1>🔔 우리집 돌봄 비서</h1><span class="muted">{status}</span></header>
{cards}
<p class="muted">알림 내용은 배포된 '우리집 돌봄 비서' 에이전트가 정해진 시각에 받은 답 그대로예요.</p>
</main></body></html>"""


def source_url() -> str:
    """알림을 다른 서버(플랫폼 안 MCP 서버)가 만들 때, 이 서버는 그 결과를 읽어 화면만 보여 준다."""
    return os.environ.get("OURHOME_BRIEF_SOURCE_URL", "").strip().rstrip("/")


def fetch_remote(timeout: float = 15) -> dict:
    """원본 서버의 /briefing.json 을 키를 붙여 읽는다(플랫폼은 키 없는 접속을 막음)."""
    req = urllib.request.Request(source_url() + "/briefing.json",
                                 headers={"x-api-key": os.environ.get("OURHOME_BRIEF_SOURCE_KEY", ""),
                                          "User-Agent": "ourhome-briefing-viewer"})
    with urllib.request.urlopen(req, timeout=timeout) as r:  # noqa: S310  # 운영자가 정한 고정 주소
        data = json.loads(r.read().decode("utf-8"))
    if not isinstance(data, dict) or not isinstance(data.get("history"), list):
        raise ValueError("알림 기록 형식이 달라요")
    return data


def view_data() -> dict:
    """화면에 쓸 설정·기록. 원본 서버가 있으면 그쪽, 없으면 이 서버 것."""
    if source_url():
        try:
            return fetch_remote()
        except Exception as e:  # noqa: BLE001
            log.warning("알림 원본 읽기 실패: %s", type(e).__name__)
            return {"enabled": True, "time": "07:00", "question": "", "next_run_kst": None,
                    "history": [], "source_error": True}
    data = load()
    return {**status(data), "history": data["history"]}


def page_html(view: dict | None = None) -> str:
    st = data = view or view_data()
    head = f"매일 {st['time']} 알림" if st["enabled"] else "알림 꺼짐"
    cards = []
    for i, e in enumerate(data["history"]):
        body = _md_to_html(e["text"]) if e.get("ok") else f'<p class="err">{html.escape(e.get("error", ""))}</p>'
        card = (f'<div class="card"><div class="top"><div class="bell">☀️</div><div><b>{html.escape(e["at"])} 오늘의 브리핑</b>'
                f'<div class="muted">{html.escape(e["question"])}</div></div></div>{body}</div>')
        cards.append(card if i == 0 else f"<details><summary>{html.escape(e['at'])} 지난 알림</summary>{card}</details>")
    if not cards and st.get("source_error"):
        cards.append('<div class="card"><p class="err">지금 알림 기록을 불러오지 못했어요. 잠시 뒤 새로고침해 주세요.</p></div>')
    if not cards:
        nxt = f" 다음 알림: {st['next_run_kst']}" if st["next_run_kst"] else ""
        cards.append(f'<div class="card"><p>아직 받은 알림이 없어요.{html.escape(nxt)}</p></div>')
    return PAGE.format(status=html.escape(head), cards="\n".join(cards))
