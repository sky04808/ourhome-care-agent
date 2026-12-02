"""배포한 MCP 서버를 밖에서 불러 보고, 도구 4개가 제대로 답하는지와 걸린 시간을 본다.

    python -m scripts.ping_server https://내-서버-주소/mcp
    python -m scripts.ping_server https://내-서버-주소/mcp --family 3 --date 2026-12-08

- /health: 키가 들어 있는지(값은 안 보여 줌), 저장본 날짜
- 도구 목록, 도구마다 항목 수·오류·걸린 시간
오류에 '응답 없음'이나 '접속' 이 보이면 서버가 있는 곳에서 공공 API 에 닿지 못하는 것이다(해외 서버 차단 등).
"""
from __future__ import annotations

import argparse
import asyncio
import json
import time
import urllib.request

from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

SLOW_SECONDS = 20  # 빌더가 도구 응답을 오래 기다려 주지 않을 수 있어서 넘으면 표시


def health_url(mcp_url: str) -> str:
    base = mcp_url.rstrip("/")
    return (base[: -len("/mcp")] if base.endswith("/mcp") else base) + "/health"


def get_health(mcp_url: str) -> dict:
    with urllib.request.urlopen(health_url(mcp_url), timeout=15) as r:
        return json.loads(r.read().decode("utf-8"))


def calls(family: int, date: str | None) -> list[tuple[str, dict]]:
    base = {"family_id": family, **({"as_of": date} if date else {})}
    out = [("check_school_meal", base), ("check_air_weather", base), ("check_medicine", base),
           ("find_family_support", base)]
    if family == 3:
        out.append(("check_medicine", {**base, "otc_name": "판콜에이", "member_name": "할머니"}))
    return out


def summarize(result) -> dict:
    # mcp 2.x 는 structured_content, 예전 버전은 structuredContent
    data = getattr(result, "structured_content", None) or getattr(result, "structuredContent", None)
    if not data:
        text = "".join(getattr(c, "text", "") for c in getattr(result, "content", []) or [])
        try:
            data = json.loads(text)
        except ValueError:
            return {"raw": text[:200]}
    if isinstance(data, dict) and "result" in data and isinstance(data["result"], dict):
        data = data["result"]
    return data


async def run(url: str, family: int, date: str | None) -> int:
    problems = 0
    async with streamable_http_client(url) as streams:
        read, write = streams[0], streams[1]
        async with ClientSession(read, write) as session:
            await session.initialize()
            tools = await session.list_tools()
            print("도구:", ", ".join(t.name for t in tools.tools))
            for name, args in calls(family, date):
                t0 = time.monotonic()
                try:
                    res = await session.call_tool(name, args)
                except Exception as e:  # 연결·시간 초과
                    print(f"[ERR] {name} {args}: {type(e).__name__}: {e}")
                    problems += 1
                    continue
                except asyncio.CancelledError:  # 서버나 중간 프록시가 연결을 끊음(응답 시간 제한 등)
                    print(f"[ERR] {name} {args}: 연결이 끊겼어요({time.monotonic() - t0:.0f}초). "
                          "서버 로그와 응답 시간 제한을 확인해 주세요.")
                    return problems + 1
                sec = time.monotonic() - t0
                data = summarize(res)
                items, errors = data.get("items", []), data.get("errors", [])
                failed = bool(getattr(res, "is_error", None) or getattr(res, "isError", None))
                flag = "ERR" if failed else ("?? " if errors or sec > SLOW_SECONDS else "OK ")
                problems += flag != "OK "
                print(f"[{flag}] {name} {json.dumps(args, ensure_ascii=False)}: 항목 {len(items)}개, "
                      f"{sec:.1f}초 · {data.get('data_basis', '')}")
                if failed:
                    print(f"      도구 오류: {data.get('raw', data)}")
                for e in errors:
                    print(f"      오류: {e}")
                for w in data.get("waiting", []):
                    print(f"      늦음: {w}")
                if sec > SLOW_SECONDS:
                    print(f"      {SLOW_SECONDS}초가 넘었어요. 빌더의 도구 대기 시간을 확인해 주세요.")
    return problems


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("url", nargs="?", default="http://127.0.0.1:8000/mcp")
    p.add_argument("--family", type=int, default=3)
    p.add_argument("--date", default=None, help="기준일(없으면 서버의 오늘)")
    a = p.parse_args()
    try:
        h = get_health(a.url)
        print("health:", json.dumps(h, ensure_ascii=False))
        if not (h.get("neis_key_set") and h.get("data_go_kr_key_set")):
            print("주의: 서버 환경변수에 API 키가 비어 있어요(NEIS_API_KEY, DATA_GO_KR_API_KEY).")
    except Exception as e:
        print(f"health 확인 실패: {type(e).__name__}: {e}")
    problems = asyncio.run(run(a.url, a.family, a.date))
    print("\n모두 정상이에요." if not problems else f"\n확인이 필요한 항목 {problems}개.")


if __name__ == "__main__":
    main()
