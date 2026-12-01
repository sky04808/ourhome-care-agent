"""식약처 DUR 품목 목록에서 '영어 성분 → 한글 성분' 표(data/dur_ingredients.json)를 만든다(실제 키 필요).

    python -m scripts.build_dur_ingredients

허가정보는 성분을 영어로만 준다('Pseudoephedrine Hydrochloride'). 노인주의·연령금기·효능군 중복은
한글 성분명으로 찾아야 해서, DUR 목록에 함께 실린 영어·한글 성분 이름을 짝지어 둔다(판정에는 쓰지 않음).
목록 전체를 100건씩 받으므로 몇 분 걸린다. 끝나면 data/dur_ingredients.json 을 보내 주면 저장소에 넣는다.
"""
from __future__ import annotations

import json
import sys
import time

from ourhome import config
from ourhome.client import DataUnavailable, _http_get
from ourhome.rules import medicine
from ourhome.sources.datagokr import DUR_OPS, _json_items, _key

OUT = config.DATA_DIR / "dur_ingredients.json"
ROWS = 100
KINDS = ("노인주의", "특정연령대금기", "효능군중복")  # 병용금기는 목록이 매우 커서 빼고, 성분 이름은 위 셋으로 충분


def _page(kind: str, page: int) -> tuple[list[dict], int]:
    url = f"{config.DUR_BASE}/{DUR_OPS[kind]}"
    params = {**_key(), "type": "json", "numOfRows": ROWS, "pageNo": page}
    for attempt in range(3):
        try:
            text = _http_get(url, params)
            items = _json_items(text, f"식약처 DUR({kind})")
            total = int(((json.loads(text).get("body") or {}).get("totalCount")) or 0)
            return items, total
        except (DataUnavailable, ValueError) as e:
            if attempt == 2:
                raise
            print(f"    {kind} {page}쪽 다시 시도({e})")
            time.sleep(2)
    return [], 0


def pairs_from(rows: list[dict]) -> dict[str, str]:
    """DUR 행들 → {영어 성분 원문: 한글 성분}. 'A/B' 처럼 여러 성분이 묶인 행은 개수가 같을 때만 짝짓는다."""
    out: dict[str, str] = {}
    for r in rows:
        en = medicine.split_ingredients(r.get("INGR_ENG_NAME") or "")
        ko = medicine.split_ingredients(r.get("INGR_NAME") or r.get("INGR_KOR_NAME") or "")
        if en and len(en) == len(ko):
            for e, k in zip(en, ko):
                if e.isascii() and not k.isascii():
                    out.setdefault(e.strip(), k.strip())
    return out


def main() -> None:
    t0 = time.monotonic()
    found: dict[str, str] = {}
    failed: list[str] = []
    for kind in KINDS:
        first, total = _page(kind, 1)
        pages = (total + ROWS - 1) // ROWS
        print(f"{kind}: {total}건, {pages}쪽 받는 중…")
        rows = list(first)
        for p in range(2, pages + 1):
            try:
                rows += _page(kind, p)[0]
            except DataUnavailable as e:
                failed.append(f"{kind} {p}쪽")
                print(f"  {kind} {p}쪽 실패: {e}")
            if p % 50 == 0:
                print(f"  {p}/{pages}쪽")
        got = pairs_from(rows)
        print(f"  성분 짝 {len(got)}개")
        for e, k in got.items():
            found.setdefault(e, k)
    by_base: dict[str, str] = {}
    for e, k in sorted(found.items()):
        by_base.setdefault(medicine.base_name(e), medicine.base_name(k))
    OUT.write_text(json.dumps({"_source": f"식약처 DUR 품목정보({', '.join(KINDS)}) {config.today_kst()}",
                               "map": dict(sorted(by_base.items()))}, ensure_ascii=False, indent=0), encoding="utf-8")
    print(f"\n영어 → 한글 성분 {len(by_base)}개 → {OUT}")
    if failed:
        print(f"못 받은 쪽: {failed} (다시 돌리면 됩니다)")
        sys.exit(1)
    print(f"({time.monotonic() - t0:.0f}초)")


if __name__ == "__main__":
    main()
