"""식약처 의약품 제품 허가정보 전체에서 한글·영어 제품명 표(data/drug_names.json)를 만든다(실제 키 필요).

    python -m scripts.build_drug_names

허가가 취소·취하된 품목은 뺀다. 영어 이름으로 물어도 국내 제품명을 찾는 데 쓴다(판정에는 쓰지 않음).
100건씩 수백 번 부르므로 몇 분 걸린다. 끝나면 data/drug_names.json 을 보내 주면 저장소에 넣는다.
"""
from __future__ import annotations

import json
import sys
import time

from ourhome import config
from ourhome.client import DataUnavailable, _http_get
from ourhome.sources.datagokr import _json_items, _key

OUT = config.DATA_DIR / "drug_names.json"
ROWS = 100


def _page(page: int) -> tuple[list[dict], int]:
    params = {**_key(), "type": "json", "numOfRows": ROWS, "pageNo": page}
    for attempt in range(3):
        try:
            text = _http_get(config.DRUG_PERMIT, params)
            items = _json_items(text, "식약처 허가정보")
            total = int(((json.loads(text).get("body") or {}).get("totalCount")) or 0)
            return items, total
        except (DataUnavailable, ValueError) as e:
            if attempt == 2:
                raise
            print(f"    {page}쪽 다시 시도({e})")
            time.sleep(2)
    return [], 0


def main() -> None:
    t0 = time.monotonic()
    first, total = _page(1)
    pages = (total + ROWS - 1) // ROWS
    print(f"허가 품목 {total}건, {pages}쪽 받는 중…")
    rows, failed = list(first), []
    for p in range(2, pages + 1):
        try:
            rows += _page(p)[0]
        except DataUnavailable as e:
            failed.append(p)
            print(f"  {p}쪽 실패: {e}")
        if p % 50 == 0:
            print(f"  {p}/{pages}쪽 ({len(rows)}건)")
    keep, seen = [], set()
    for r in rows:
        cancel = r.get("CANCEL_NAME") or ""
        ko, en = (r.get("ITEM_NAME") or "").strip(), (r.get("ITEM_ENG_NAME") or "").strip()
        if not ko or (cancel and cancel != "정상") or ko in seen:
            continue
        seen.add(ko)
        keep.append([ko, en, 1 if r.get("SPCLTY_PBLC") == "일반의약품" else 0])
    keep.sort()
    OUT.write_text(json.dumps({"_source": f"식약처 의약품 제품 허가정보 {config.today_kst()} (정상 품목만)",
                               "items": keep}, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    with_en = sum(1 for k in keep if k[1])
    print(f"\n받은 {len(rows)}건 중 정상 품목 {len(keep)}개(영어 이름 있는 것 {with_en}개) → {OUT}")
    if failed:
        print(f"못 받은 쪽: {failed} (다시 돌리면 됩니다)")
        sys.exit(1)
    print(f"({time.monotonic() - t0:.0f}초)")


if __name__ == "__main__":
    main()
