"""가족 프로필.

심사용 테스트 가족은 읽기 전용 원본이다. 대화 중 수정(예: '아들 알레르기에 우유 추가')은
에이전트가 수정된 members 를 도구에 넘기는 방식으로 그 대화에만 적용된다.
그래서 여러 사람이 동시에 써도 서로의 결과가 바뀌지 않는다.
"""
from __future__ import annotations

import copy
import json
from functools import lru_cache

from . import config, regions


@lru_cache(maxsize=1)
def _fixtures() -> dict:
    data = json.loads((config.DATA_DIR / "test_families.json").read_text(encoding="utf-8"))
    return {k: v for k, v in data.items() if not k.startswith("_")}


def test_family(family_id: int | str) -> dict:
    fam = _fixtures().get(str(family_id))
    if fam is None:
        raise ValueError(f"테스트 가족 {family_id}번은 없어요. 1~4번 중에서 골라 주세요.")
    return copy.deepcopy(fam)


def resolve(family_id: int | None = None, members: list[dict] | None = None,
            region: dict | None = None, household: list[str] | None = None) -> dict:
    """도구 입력을 하나의 가족 정보로 합친다. 직접 넘긴 값이 테스트 가족 원본보다 우선한다."""
    fam = test_family(family_id) if family_id else {"name": "우리 가족", "members": [], "household": []}
    if members:
        fam["members"] = copy.deepcopy(members)
    if region:
        old = fam.get("region", {})
        moved = any(region.get(k) and region.get(k) != old.get(k) for k in ("ctpv", "sgg", "address"))
        # 다른 동네를 말하면 테스트 가족의 측정소·격자 값을 버리고 새로 찾는다
        fam["region"] = dict(region) if moved else {**old, **region}
    if fam.get("region"):
        fam["region"] = regions.complete(fam["region"])
    if household is not None:
        fam["household"] = list(household)
    if not fam.get("members"):
        raise ValueError("가족 구성원 정보가 없어요. 테스트 가족 번호나 구성원 정보를 알려 주세요.")
    return fam


def find_member(fam: dict, name: str | None) -> list[dict]:
    if not name:
        return fam["members"]
    hit = [m for m in fam["members"] if m.get("name") == name]
    if not hit:
        raise ValueError(f"'{name}'이라는 가족 구성원이 없어요.")
    return hit
