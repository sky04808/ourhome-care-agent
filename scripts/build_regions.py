"""기상청 격자 엑셀(동네예보 격자_위경도)에서 전국 시군구 표(data/regions.json)를 만든다.

사용: python -m scripts.build_regions <격자_위경도.xlsx>
엑셀은 기상청 단기예보 API 활용가이드 첨부 파일(2026-09-30 갱신본으로 만듦).
3단계(읍면동)가 빈 행이 시군구 단위다. 좌표는 시군구청 위치다.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

OUT = Path(__file__).resolve().parent.parent / "data" / "regions.json"


def build(xlsx: str) -> list[dict]:
    import openpyxl  # 표를 다시 만들 때만 필요하다

    ws = openpyxl.load_workbook(xlsx, read_only=True).active
    rows = list(ws.iter_rows(values_only=True))
    head = [str(h).strip() for h in rows[0]]
    col = {name: head.index(name) for name in ("구분", "행정구역코드", "1단계", "2단계", "3단계", "격자 X", "격자 Y")}
    lon_i = next(i for i, h in enumerate(head) if h.startswith("경도(초/100)"))
    lat_i = next(i for i, h in enumerate(head) if h.startswith("위도(초/100)"))
    out = []
    for r in rows[1:]:
        if r[col["구분"]] != "kor" or (r[col["3단계"]] or "").strip() or not (r[col["2단계"]] or "").strip():
            continue
        if r[col["1단계"]] == "이어도":
            continue
        out.append({
            "ctpv": r[col["1단계"]].strip(), "sgg": r[col["2단계"]].strip(), "code": str(r[col["행정구역코드"]]),
            "nx": int(r[col["격자 X"]]), "ny": int(r[col["격자 Y"]]),
            "lat": round(float(r[lat_i]), 5), "lon": round(float(r[lon_i]), 5),
        })
    return out


if __name__ == "__main__":
    regions = build(sys.argv[1])
    OUT.write_text("[\n" + ",\n".join(json.dumps(r, ensure_ascii=False) for r in regions) + "\n]\n", encoding="utf-8")
    print(f"{len(regions)}개 시군구 → {OUT}")
