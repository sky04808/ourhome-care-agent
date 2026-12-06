"""아침 알림: 정해진 시각(기본 07:00 KST)에 배포된 에이전트에게 브리핑 질문을 대신 보내고,
받은 답을 휴대폰 알림 화면(/briefing)에 띄운다.

빌더 에이전트는 누가 물어봐야만 답하므로, 이 서버가 '알람 시계' 역할을 한다.
판정과 문장은 모두 배포된 에이전트 엔드포인트가 만든 그대로다(여기서 지어내지 않는다).

환경변수(Cloudtype 시크릿):
- OURHOME_AGENT_URL: 배포된 에이전트 호출 주소(…/agent/v1/run). 없으면 알림을 만들지 않는다.
- OURHOME_AGENT_KEY: 그 호출에 쓰는 x-api-key. 값은 로그·화면에 내보내지 않는다.
- OURHOME_BRIEF_TOKEN: /briefing/run(지금 바로 만들기)에 필요한 비밀 값. 없으면 그 주소는 꺼진다.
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
    pm = t.startswith("오후") or t.lower().startswith("pm")
    t = re.sub(r"^(오전|오후|아침|저녁|am|pm)", "", t, flags=re.I)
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


def set_schedule(time_text: str | None = None, question: str | None = None, enabled: bool | None = None) -> dict:
    """알림 시각·질문을 저장한다(MCP 도구 set_morning_briefing 이 부른다)."""
    with _lock:
        data = load()
        if time_text:
            data["time"] = parse_time(time_text)
        if question and question.strip():
            data["question"] = question.strip()[:300]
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
    }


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
    # 세션을 날짜마다 새로 둔다: 어제 대화가 오늘 브리핑에 섞이지 않게(재실행 일관성)
    body = {"input_value": question, "input_type": "chat", "output_type": "chat",
            "session_id": f"morning-briefing-{config.today_kst()}"}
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
        return extract_text(json.loads(r.read().decode("utf-8")))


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


def _loop() -> None:
    last_key = None
    while True:
        data = load()
        now = dt.datetime.now(config.KST)
        key = f"{now.date()} {data['time']}"
        if data["enabled"] and now.strftime("%H:%M") == data["time"] and key != last_key:
            last_key = key
            entry = run_now()
            if not entry["ok"]:  # 한 번 실패하면 5분 뒤 한 번 더
                time.sleep(300)
                run_now()
        time.sleep(20)


def start() -> None:
    if os.environ.get("OURHOME_BRIEFING", "1") == "0":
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


def page_html() -> str:
    data = load()
    st = status(data)
    head = f"매일 {st['time']} 알림" if st["enabled"] else "알림 꺼짐"
    cards = []
    for i, e in enumerate(data["history"]):
        body = _md_to_html(e["text"]) if e.get("ok") else f'<p class="err">{html.escape(e.get("error", ""))}</p>'
        card = (f'<div class="card"><div class="top"><div class="bell">☀️</div><div><b>{html.escape(e["at"])} 오늘의 브리핑</b>'
                f'<div class="muted">{html.escape(e["question"])}</div></div></div>{body}</div>')
        cards.append(card if i == 0 else f"<details><summary>{html.escape(e['at'])} 지난 알림</summary>{card}</details>")
    if not cards:
        nxt = f" 다음 알림: {st['next_run_kst']}" if st["next_run_kst"] else ""
        cards.append(f'<div class="card"><p>아직 받은 알림이 없어요.{html.escape(nxt)}</p></div>')
    return PAGE.format(status=html.escape(head), cards="\n".join(cards))
