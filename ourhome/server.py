"""우리집 돌봄 MCP 서버. 도구 5개(조회 4개 + 아침 알림 설정)를 Streamable HTTP(/mcp)로 내보낸다.

실행: python -m ourhome.server            (기본 0.0.0.0:8000/mcp)
     python -m ourhome.server --stdio    (로컬 테스트용)
"""
from __future__ import annotations

import argparse
import logging
import os
from typing import Annotated, Any

from pydantic import WithJsonSchema

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations

from . import briefing, config, regions, snapsync, tools

log = logging.getLogger("ourhome")

INSTRUCTIONS = (
    "우리집 돌봄 MCP. 가족 프로필(테스트 가족 1~4 또는 구성원 정보)을 받아 급식 알레르기, 공기·날씨, "
    "일반약 병용, 가족 지원 후보를 공공데이터와 규칙으로 판정한다. 결과의 level(위험/할 일/참고)과 "
    "text, source 는 바꾸지 말고 그대로 전달한다. 기준일(as_of)을 받은 대화에서는 모든 도구에 같은 as_of 를 넘긴다."
)

# 모델이 조금 다른 모양(구성원 한 명을 목록 없이, 지역을 글자로)으로 넘겨도 입력 검사에서 막히지 않게 넓게 받고,
# 모양 맞추기는 families.resolve 가 한다. (막히면 영어 검사 오류가 모델에게 가서 사용자에게 되묻기 어렵다)
# 도구 설명(JSON Schema)에는 속성을 직접 적어 둔다($ref 없이 펼쳐서). 속성 없는 object 로만 두었더니
# 빌더 Playground 에서 구성원·지역이 빈 값으로 도착했다(2026-12-05: '구성원1·구성원2 나이를 알려 주세요').
_LIST_OR_TEXT = {"anyOf": [{"type": "array", "items": {"type": "string"}}, {"type": "string"}]}
MEMBER_SCHEMA = {
    "type": "object",
    "description": "가족 구성원 한 명",
    "properties": {
        "name": {"type": "string", "description": "호칭: 아빠·엄마·딸·아들·할머니 등"},
        "age": {"type": "integer", "description": "만 나이. 예) 9"},
        "allergies": {**_LIST_OR_TEXT, "description": "알레르기. 예) ['땅콩']"},
        "conditions": {**_LIST_OR_TEXT, "description": "질환. 예) ['천식']"},
        "school": {"type": "object", "properties": {"name": {"type": "string"}},
                   "description": "다니는 학교. 예) {name:'해운대초등학교'}"},
        "medicines": {"type": "array", "description": "복용 중인 처방약",
                      "items": {"type": "object", "properties": {
                          "name": {"type": "string", "description": "약 이름"},
                          "times": {"type": "array", "items": {"type": "string"},
                                    "description": "복용 시간. 예) ['아침','저녁']"}}}},
        "household": {**_LIST_OR_TEXT, "description": "가구 상황. 예) ['한부모','장애인']"},
    },
    "required": ["name"],
    "additionalProperties": True,
}
REGION_SCHEMA = {
    "type": "object",
    "description": "사는 곳. 전국 어디든 시·도와 시·군·구 이름만 있으면 된다",
    "properties": {
        "ctpv": {"type": "string", "description": "시·도. 예) 부산광역시"},
        "sgg": {"type": "string", "description": "시·군·구. 예) 해운대구"},
        "address": {"type": "string", "description": "또는 주소 한 줄. 예) 부산 해운대구"},
    },
    "additionalProperties": True,
}
Members = Annotated[list[dict[str, Any]] | dict[str, Any] | str | None, WithJsonSchema(
    {"type": "array", "items": MEMBER_SCHEMA, "description": "가족 구성원 목록(테스트 가족이 아니면 꼭 넘긴다)"})]
Region = Annotated[dict[str, Any] | str | None, WithJsonSchema(REGION_SCHEMA)]


def _plain(v):
    """입력 속 보이지 않는 글자(BOM·폭 없는 공백)를 빼고 한글을 NFC로 합친다. 목록·사전 안쪽까지."""
    if isinstance(v, str):
        return regions._plain(v)
    if isinstance(v, list):
        return [_plain(x) for x in v]
    if isinstance(v, dict):
        return {_plain(k) if isinstance(k, str) else k: _plain(x) for k, x in v.items()}
    return v


def _shape(v):
    if isinstance(v, dict):
        return {k: _shape(x) for k, x in v.items()}
    if isinstance(v, list):
        return [_shape(x) for x in v[:3]]
    return type(v).__name__


def _run(fn, *args):
    """도구가 낸 안내 문구(ValueError, 예: '어느 시·도인지 알려 주세요')를 모델이 그대로 읽게 한다.

    그냥 두면 MCP SDK 가 'Error executing tool …'으로 가려 버려 모델이 사용자에게 되물을 수 없다.
    """
    args = tuple(_plain(a) for a in args)
    # 진단용: 구성원·지역이 어떤 모양(키 이름)으로 왔는지만 로그에 남긴다(값은 남기지 않음)
    log.info("도구 %s 입력 모양: %s", getattr(fn, "__name__", fn), [_shape(a) for a in args])
    try:
        return fn(*args)
    except ValueError as e:
        raise ToolError(str(e)) from e
    except Exception as e:  # 마지막 안전망: 모델이 추측으로 채우지 않고 사용자에게 그대로 알리게
        log.exception("도구 %s 처리 중 예상 못 한 오류", getattr(fn, "__name__", fn))
        # 오류 종류 이름만 덧붙인다(내용·경로는 빼서 키나 내부 정보가 나가지 않게). 배포 서버 진단용
        raise ToolError(f"지금 공공데이터 응답을 처리하지 못했어요. 잠시 뒤 다시 물어봐 주세요. (오류 종류: {type(e).__name__})") from e


server = MCPServer(name="ourhome-care", title="우리집 돌봄 MCP", instructions=INSTRUCTIONS, version="0.1.0")

MEMBERS_DOC = (
    "members: 구성원 목록(선택). 각 항목 예: {name:'아들', age:9, school:{name:'해운대초등학교'}, "
    "allergies:['땅콩'], conditions:['천식'], medicines:[{name:'울트라셋이알서방정', times:['아침','저녁']}], "
    "household:['장애인']}. 테스트 가족을 고칠 때는 family_id 와 함께 고친 사람만 넘긴다(말하지 않은 학교·약·다른 가족은 원본에서 채움, 원본은 바뀌지 않음)."
)


REGION_DOC = "region: 사는 곳. {ctpv:'부산광역시', sgg:'해운대구'} 또는 {address:'부산 해운대구'}."


def _with_input_doc(fn):
    """도구 설명에 members·region 모양을 붙인다. 없으면 모델이 relation·나이 같은 다른 키로 넘겨
    서버가 구성원·지역을 못 읽었다(2026-12-05 빌더 Playground)."""
    fn.__doc__ = (fn.__doc__ or "").rstrip() + "\n" + MEMBERS_DOC + "\n" + REGION_DOC
    return fn


# 빌더 도구 목록의 "요청 권한/외부 반영"에 보이는 표시: 조회 도구 네 개는 공공 API를 읽기만 하고 아무것도 바꾸지 않는다(set_morning_briefing 만 알림 설정을 저장).
READ_ONLY = ToolAnnotations(read_only_hint=True, destructive_hint=False,
                            idempotent_hint=True, open_world_hint=True)


@server.tool(name="check_school_meal", title="급식 알레르기 확인", annotations=READ_ONLY)
@_with_input_doc
def check_school_meal(as_of: str | None = None, family_id: int | str | None = None,
                      members: Members = None, member_name: str | None = None,
                      pasted_menu: str | None = None, region: Region = None) -> dict:
    """학교 급식(NEIS) 알레르기 번호를 아이 알레르기와 대조하고 학사일정·공휴일을 확인한다.
    유치원·어린이집은 pasted_menu(보호자가 붙여넣은 식단 글)를 재료 사전과 대조한다.
    as_of: 기준일 'YYYY-MM-DD' 또는 '내일'·'모레'·'어제'(없으면 오늘, 한국 날짜). family_id: 테스트 가족 1~4. member_name: 한 사람만 볼 때.
    학교는 이름만 넘기면 전국 NEIS 학교 목록에서 찾는다. 같은 이름이 여러 곳이면 region 으로 좁힌다."""
    return _run(tools.check_school_meal, as_of, family_id, members, member_name, pasted_menu, region)


@server.tool(name="check_air_weather", title="질환별 공기·날씨 안내", annotations=READ_ONLY)
@_with_input_doc
def check_air_weather(as_of: str | None = None, family_id: int | str | None = None,
                      members: Members = None,
                      region: Region = None) -> dict:
    """에어코리아 측정값, 기상청 단기예보·특보로 마스크·옷차림·우산·특보 안내를 만든다.
    천식·아토피 등이 있는 구성원은 한 단계 엄격한 기준을 적용한다.
    region: 전국 어디든 {ctpv:'부산광역시', sgg:'해운대구'} 또는 {address:'부산 해운대구'}만 넘기면
    격자·측정소·특보 구역은 서버가 공식 표로 찾는다."""
    return _run(tools.check_air_weather, as_of, family_id, members, region)


@server.tool(name="check_medicine", title="일반약 병용 확인", annotations=READ_ONLY)
@_with_input_doc
def check_medicine(otc_name: str | None = None, member_name: str | None = None,
                   family_id: int | str | None = None, members: Members = None,
                   as_of: str | None = None) -> dict:
    """otc_name(사려는 일반약)을 구성원의 처방약과 비교해 같은 주성분 중복, DUR 병용금기·노인주의·
    연령금기·효능군 중복을 확인하고 약사에게 보여줄 메모를 만든다.
    otc_name 없이 부르면 오늘 드실 약 시간표와 약 이름 확인만 한다. 진단·용량 판단은 하지 않는다."""
    return _run(tools.check_medicine, otc_name, member_name, family_id, members, as_of)


@server.tool(name="find_family_support", title="가족 지원 찾기", annotations=READ_ONLY)
@_with_input_doc
def find_family_support(as_of: str | None = None, family_id: int | str | None = None,
                        members: Members = None,
                        region: Region = None, member_name: str | None = None) -> dict:
    """구성원마다 나이·가구상황·지역 조건에 맞는 중앙부처·지자체 복지서비스 후보를 찾는다.
    지자체 서비스의 최종수정일이 기준일 7일 안이면 new=true(새 지원)로 표시한다.
    소득 등 세부 선정기준은 판정하지 않는다. region: {ctpv:'경기도', sgg:'수원시'}처럼 시도·시군구 이름."""
    return _run(tools.find_family_support, as_of, family_id, members, region, member_name)


@server.tool(name="set_morning_briefing", title="아침 알림 설정",
             annotations=ToolAnnotations(read_only_hint=False, destructive_hint=False,
                                         idempotent_hint=True, open_world_hint=False))
def set_morning_briefing(time: str | None = None, question: str | None = None,
                         enabled: bool | None = None) -> dict:
    """매일 아침 브리핑 알림의 시각과 질문을 저장한다. 그 시각이 되면 서버가 배포된 에이전트에게
    question 을 보내 받은 답을 알림 화면(/briefing)에 띄운다.
    time: '7시', '6시 반', '06:30'. question: 테스트 가족 번호가 담긴 브리핑 질문(예: '테스트 가족 3, 오늘 우리 집 챙길 거 뭐야?').
    알림 화면은 공개 화면이라 지금은 테스트 가족 1~4 질문만 저장한다(다른 질문은 오류로 알려 준다).
    enabled: false 면 알림을 끈다. 아무 값 없이 부르면 지금 설정과 마지막으로 만든 알림(latest_briefing)을 돌려준다."""
    try:
        return briefing.set_schedule(time, question, enabled)
    except ValueError as e:
        raise ToolError(str(e)) from e


@server.custom_route("/briefing", methods=["GET"], include_in_schema=False)
async def briefing_page(request):
    """휴대폰 알림 화면: 정해진 시각에 받은 브리핑을 알림 카드로 보여 준다."""
    import anyio
    from starlette.responses import HTMLResponse
    return HTMLResponse(await anyio.to_thread.run_sync(briefing.page_html))


@server.custom_route("/briefing.json", methods=["GET"], include_in_schema=False)
async def briefing_json(request):
    import anyio
    from starlette.responses import JSONResponse
    return JSONResponse(await anyio.to_thread.run_sync(briefing.view_data))


@server.custom_route("/briefing/run", methods=["POST"], include_in_schema=False)
async def briefing_run(request):
    """지금 바로 브리핑 만들기(시연 준비용). OURHOME_BRIEF_TOKEN 이 맞아야 한다."""
    import anyio
    import hmac
    from starlette.responses import JSONResponse
    token = os.environ.get("OURHOME_BRIEF_TOKEN", "")
    given = request.headers.get("x-brief-token", "")
    if not token or not hmac.compare_digest(token.encode("utf-8"), given.encode("utf-8")):
        return JSONResponse({"ok": False, "error": "권한이 없어요"}, status_code=403)
    entry = await anyio.to_thread.run_sync(briefing.run_now)
    return JSONResponse({k: v for k, v in entry.items() if k != "text"} | {"page": "/briefing"})


@server.custom_route("/health", methods=["GET"], include_in_schema=False)
async def health(request):
    """배포 확인용. 키 값은 내보내지 않고 들어 있는지만 알려 준다."""
    from starlette.responses import JSONResponse

    from .client import cache_status as client_cache_status
    snaps = sorted(d.name for d in config.SNAPSHOT_DIR.iterdir() if d.is_dir()) if config.SNAPSHOT_DIR.exists() else []
    return JSONResponse({"ok": True, "today_kst": config.today_kst(), "snapshot_mode": config.snapshot_mode(),
                         "snapshots": snaps, "neis_key_set": bool(config.neis_key()),
                         "data_go_kr_key_set": bool(config.data_go_kr_key()), **client_cache_status(),
                         "briefing": briefing.status()})


def port() -> int:
    """클라우드 서비스가 PORT 를 정해 주면 그 값을, 아니면 OURHOME_PORT(기본 8000)를 쓴다."""
    return int(os.environ.get("PORT") or os.environ.get("OURHOME_PORT") or 8000)


# 서버가 켜질 때와 날짜가 바뀔 때 테스트 가족 1~4의 오늘 조회를 미리 받아 당일 캐시에 담아 둔다.
# 복지 API 는 서버에서 한 번에 15~60초 걸릴 때가 있어, 심사위원의 첫 질문에도 빠짐없이 바로 답하게 한다.
# (12/8 처럼 as_of 를 넘기는 질문은 기준일 저장본으로 답하므로 이것과 상관없다) OURHOME_WARMUP=0 이면 끔.
WARMUP_CALLS = [(tools.check_school_meal, {}), (tools.check_air_weather, {}), (tools.check_medicine, {}),
                (tools.find_family_support, {})]
WARMUP_EXTRA = [(tools.check_medicine, {"family_id": 3, "otc_name": n, "member_name": "할머니"})
                for n in ("판콜에이", "타이레놀", "게보린", "부루펜", "판피린", "베아제", "지르텍")]


def warm_up_once() -> int:
    """테스트 가족 1~4 조회를 한 번 돌린다. 실패는 무시하고(로그만) 몇 개를 돌렸는지 돌려준다."""
    done = 0
    jobs = [(fn, {"family_id": f, **kw}) for f in (1, 2, 3, 4) for fn, kw in WARMUP_CALLS] + WARMUP_EXTRA
    for fn, kw in jobs:
        try:
            fn(**kw)
            done += 1
        except Exception as e:  # noqa: BLE001  # 미리 받기는 답에 영향을 주지 않는다
            log.info("미리 받기 %s %s 건너뜀: %s", getattr(fn, "__name__", fn), kw, type(e).__name__)
    return done


def _warm_up_loop() -> None:
    import time
    last = None
    time.sleep(5)  # 서버가 먼저 뜨게
    while True:
        today = config.today_kst()
        if today != last:
            n = warm_up_once()
            log.info("미리 받기 %s: %d건", today, n)
            last = today
            time.sleep(120)  # 늦게 끝나는 복지 호출이 캐시에 담기도록 한 번 더
            warm_up_once()
        time.sleep(600)


def start_warm_up() -> None:
    if os.environ.get("OURHOME_WARMUP", "1") == "0":
        return
    import threading
    threading.Thread(target=_warm_up_loop, name="warmup", daemon=True).start()


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--stdio", action="store_true", help="표준입출력으로 실행(로컬 테스트)")
    args = p.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    if args.stdio:
        server.run("stdio")
        return
    snapsync.start()
    start_warm_up()
    briefing.start()
    server.run("streamable-http",
               host=os.environ.get("OURHOME_HOST", "0.0.0.0"),
               port=port(),
               stateless_http=True)


if __name__ == "__main__":
    main()
