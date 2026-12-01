"""자동 대입 점검: 이상한 입력 조합과 망가진 API 응답을 넣어 도구가 멈추거나 이상한 문장을 내지 않는지 본다.

정해진 seed 를 써서 매번 같은 조합을 넣는다(실패하면 다시 재현할 수 있게).
"""
from __future__ import annotations

import json
import random
import re
import tempfile
import unittest
from pathlib import Path

from ourhome import config, families, tools
from ourhome.client import DataClient
from tests.fake_api import fake_fetch

SCHOOL = {"atpt": "B10", "code": "7000001", "name": "테스트초등학교"}
POOLS = {
    "name": ["아들", "딸", "할머니", "엄마", "아빠", "", None, " 아들 ", 123],
    "age": [None, 0, 5, "9세", "78", 9, 19, 65, 120, "열살", -1, 3.7, True, ""],
    "allergies": [None, "땅콩", ["땅콩", "우유"], "땅콩, 우유", ["키위"], ["견과류"], [], "", ["땅콩 알레르기"], [None], [1]],
    "conditions": [None, "천식", ["소아천식"], ["고혈압", "당뇨"], "", []],
    "school": [None, SCHOOL, {"name": "해운대초등학교"}, "해님어린이집", {}, "", {"type": "daycare"}, {"name": "없는학교"}],
    "medicines": [None, "노바스크정5밀리그램", ["없는약정"], [{"name": "노바스크정5밀리그램", "times": "아침"}],
                  [{"times": ["아침"]}], {"name": "울트라셋이알서방정"}, [], [""]],
    "household": [None, "장애인", ["한부모"], [], "다자녀, 저소득"],
}
REGIONS = [None, {"address": "부산 해운대구"}, {"ctpv": "서울특별시", "sgg": "강남구"}, "부산 해운대구 우동",
           {"address": "없는시"}, {"sgg": "중구"}, {}, {"ctpv": "부산"}, {"ctpv": "서울특별시", "sgg": "강남구", "station": "강남구"}]
DATES = [None, "2026-12-08", "2026-12-8", "20261225", "2026-13-01", "내일", ""]
OTC = [None, "판콜에이", "판콜에이내복액", "  ", "없는약", ""]
FIDS = [None, 1, 2, 3, 4, 5, "3", 0]
# 사용자에게 보여 줄 문장에 나오면 안 되는 모양
BAD = re.compile(r"None|\?세|\(\s*\)|  |\.\.|‘’|: ,|, ,|이\(가\)|을\(를\)|은\(는\)|nan|[{}]|\[\]")
TOOLS = [tools.check_school_meal, tools.check_air_weather, tools.check_medicine, tools.find_family_support]


def _member(r: random.Random) -> dict:
    return {k: r.choice(v) for k, v in POOLS.items() if r.random() < 0.7}


def _mutate(o, r: random.Random):
    if isinstance(o, dict):
        return {k: _mutate(v, r) for k, v in o.items() if r.random() > 0.05}
    if isinstance(o, list):
        lst = [_mutate(x, r) for x in o if r.random() > 0.05]
        return lst[0] if lst and r.random() < 0.05 else lst
    if r.random() < 0.12:
        return r.choice([None, "", "-", "통신장애", "999", 0, -1, [], {}])
    return o


class FuzzTests(unittest.TestCase):
    def setUp(self):
        self._orig, self._today = tools.CLIENT_FACTORY, config.today_kst
        config.today_kst = lambda: "2026-12-08"

    def tearDown(self):
        tools.CLIENT_FACTORY, config.today_kst = self._orig, self._today

    def _use(self, fetch):
        tmp = Path(tempfile.mkdtemp())
        tools.CLIENT_FACTORY = lambda d: DataClient(d, mode="live", fetcher=fetch,
                                                    snapshot_root=tmp / "s", cache_root=tmp / "c")

    def _check_texts(self, res, where):
        texts = [i[f] for i in res["items"] for f in ("text", "who", "topic", "source")]
        texts += res["errors"] + [res.get("note") or "", res.get("pharmacist_memo") or ""]
        for t in texts:
            self.assertIsInstance(t, str, where)
            self.assertIsNone(BAD.search(t), f"{where}: {t}")

    def test_odd_inputs(self):
        self._use(fake_fetch)
        r = random.Random(7)
        for _ in range(1500):
            fn = r.choice(TOOLS)
            kw = {"as_of": r.choice(DATES)}
            if r.random() < 0.6:
                kw["family_id"] = r.choice(FIDS)
            if r.random() < 0.6:
                kw["members"] = [_member(r) for _ in range(r.randint(0, 3))]
            if fn is not tools.check_medicine and r.random() < 0.6:
                kw["region"] = r.choice(REGIONS)
            if fn is not tools.check_air_weather and r.random() < 0.5:
                kw["member_name"] = r.choice(POOLS["name"])
            if fn is tools.check_medicine:
                kw["otc_name"] = r.choice(OTC)
            where = f"{fn.__name__} {json.dumps(kw, ensure_ascii=False, default=str)}"
            try:
                res = fn(**kw)
            except ValueError as e:  # 사용자에게 되묻는 한국어 안내는 정상
                self.assertRegex(str(e), "[가-힣]", where)
                self.assertIsNone(BAD.search(str(e)), where)
                continue
            self._check_texts(res, where)

    def test_broken_api_responses(self):
        fam3 = families.test_family(3)["members"]
        calls = [
            (tools.check_school_meal, {"as_of": "2026-12-08", "family_id": 3}),
            (tools.check_school_meal, {"as_of": "2026-12-08", "region": {"address": "부산 해운대구"},
                                       "members": [{"name": "아들", "age": 9, "school": {"name": "해운대초등학교"},
                                                    "allergies": ["땅콩"]}]}),
            (tools.check_air_weather, {"as_of": "2026-12-08", "family_id": 3}),
            (tools.check_air_weather, {"as_of": "2026-12-08", "members": [{"name": "딸", "age": 7, "conditions": ["천식"]}],
                                       "region": {"address": "부산 해운대구"}}),
            (tools.check_medicine, {"as_of": "2026-12-08", "family_id": 3}),
            (tools.check_medicine, {"as_of": "2026-12-08", "members": fam3, "member_name": "할머니",
                                    "otc_name": "판콜에이"}),
            (tools.find_family_support, {"as_of": "2026-12-08", "family_id": 4}),
            (tools.check_school_meal, {"as_of": "2026-12-25", "family_id": 3}),
        ]
        for seed in range(400):
            r = random.Random(seed)

            def fetch(url, params, r=r):
                body = fake_fetch(url, params)
                try:
                    return json.dumps(_mutate(json.loads(body), r), ensure_ascii=False)
                except ValueError:
                    return body
            for fn, kw in calls:
                self._use(fetch)
                self._check_texts(fn(**kw), f"seed {seed} {fn.__name__}")


if __name__ == "__main__":
    unittest.main()
