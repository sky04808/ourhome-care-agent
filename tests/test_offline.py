"""인터넷·API 키 없이 도는 테스트. 판정 규칙과 저장본 재생, 기획서 시나리오 흐름을 확인한다.

실행: python -m pytest -q
"""
from __future__ import annotations

import copy
import json
import tempfile
import unittest
from pathlib import Path

from ourhome import families, regions, tools
from ourhome.client import DataClient, DataUnavailable
from ourhome.rules import air_weather as aw
from ourhome.rules import allergy, medicine, welfare
from ourhome.sources import datagokr, neis
from scripts import check_apis, find_school
from tests.fake_api import fake_fetch

SCHOOL = {"atpt": "B10", "code": "7000001", "name": "테스트초등학교"}


def family3_with_school() -> list[dict]:
    fam = families.test_family(3)
    for m in fam["members"]:
        if m.get("school"):
            m["school"] = dict(SCHOOL)
    return fam["members"]


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self._orig = tools.CLIENT_FACTORY
        tools.CLIENT_FACTORY = lambda d: DataClient(d, mode="live", fetcher=fake_fetch,
                                                    snapshot_root=self.tmp / "snap", cache_root=self.tmp / "cache")
        # 기준일 당일 아침에 실행하는 상황으로 맞춘다(특보는 당일·저장본에서만 본다)
        self._today = tools.config.today_kst
        tools.config.today_kst = lambda: "2026-12-08"
        # 가짜 '오늘'이라 측정 시각은 지금 시각이 아니라 기준 시각(7시)으로 고정한다
        self._hour = tools._morning_hour
        tools._morning_hour = lambda client: tools.config.MORNING_HOUR

    def tearDown(self):
        tools.CLIENT_FACTORY = self._orig
        tools.config.today_kst = self._today
        tools._morning_hour = self._hour

    @staticmethod
    def texts(result, topic=None, level=None):
        return [i["text"] for i in result["items"]
                if (topic is None or i["topic"] == topic) and (level is None or i["level"] == level)]


class RuleTests(unittest.TestCase):
    def test_neis_dish_parsing(self):
        d = allergy.parse_neis_dishes("현미밥 <br/>땅콩멸치볶음 (4.5.13.)<br/>우유 (2.)")
        self.assertEqual(d[1], {"name": "땅콩멸치볶음", "codes": [4, 5, 13]})
        self.assertEqual(allergy.NEIS_ALLERGENS[4], "땅콩")
        self.assertEqual(allergy.NEIS_ALLERGENS[5], "대두")
        self.assertEqual(allergy.NEIS_ALLERGENS[6], "밀")

    def test_school_hits_only_matching_codes(self):
        d = allergy.parse_neis_dishes("땅콩멸치볶음 (4.5.13.)<br/>우유 (2.)")
        hits = allergy.school_meal_hits(d, ["땅콩"])
        self.assertEqual(hits, [{"dish": "땅콩멸치볶음", "allergens": ["땅콩(4번)"]}])

    def test_pasted_menu_scenario7(self):
        hits, clear = allergy.pasted_menu_hits("쌀밥, 소고기미역국, 달걀말이, 깍두기, 요구르트", ["달걀"])
        self.assertEqual(hits, [{"dish": "달걀말이", "allergens": ["난류"]}])
        self.assertEqual(clear, ["쌀밥", "소고기미역국", "깍두기", "요구르트"])

    def test_milk_is_not_wheat(self):
        hits, _ = allergy.pasted_menu_hits("딸기밀크", ["밀"])
        self.assertEqual(hits, [])

    def test_air_sensitive_is_one_step_stricter(self):
        self.assertEqual(aw.air_advice(1, False)[0], "참고")
        level, grade, _ = aw.air_advice(1, True)
        self.assertEqual((level, aw.GRADES[grade]), ("할 일", "나쁨"))

    def test_morning_pick_ignores_later_hours(self):
        rows = [{"dataTime": "2026-12-08 08:00"}, {"dataTime": "2026-12-08 06:00"}]
        self.assertEqual(aw.pick_morning(rows, "2026-12-08", 7)["dataTime"], "2026-12-08 06:00")

    def test_warning_parsing(self):
        w = aw.parse_warnings("o 한파주의보 : 서울, 경기도\no 건조주의보 : 강원도", "서울")
        self.assertEqual([x["kind"] for x in w], ["한파"])

    def test_ingredient_overlap(self):
        a = medicine.split_ingredients("[M040702]아세트아미노펜|[M1]클로르페니라민말레산염")
        b = medicine.split_ingredients("[M040702]아세트아미노펜|[M2]트라마돌염산염")
        self.assertEqual(medicine.overlapping(a, b), ["아세트아미노펜"])

    def test_english_ingredients_from_permit_v08(self):
        rows = [{"ITEM_NAME": "울트라셋이알서방정", "ITEM_INGR_NAME": "Acetaminophen, Acetaminophen, Tramadol Hydrochloride"}]
        self.assertEqual(medicine.ingredients_of(rows), ["Acetaminophen", "Tramadol Hydrochloride"])
        self.assertEqual(medicine.overlapping(["Acetaminophen", "Chlorpheniramine Maleate"],
                                              ["Acetaminophen", "Tramadol Hydrochloride"]), ["Acetaminophen"])
        self.assertEqual(medicine.base_name("Anhydrous Caffeine"), "caffeine")
        self.assertEqual(medicine.base_name("트라마돌염산염"), "트라마돌")

    def test_korean_display_names(self):
        self.assertEqual(medicine.display_name("Acetaminophen"), "아세트아미노펜")
        self.assertEqual(medicine.display_name("Chlorpheniramine Maleate"), "클로르페니라민")
        self.assertEqual(medicine.display_name("Atorvastatin Calcium Hydrate"), "아토르바스타틴")
        self.assertEqual(medicine.display_name("Somethingnew"), "Somethingnew")
        self.assertEqual(medicine.base_name("아토르바스타틴칼슘수화물"), "아토르바스타틴")
        self.assertEqual(medicine.topic_particle("클로르페니라민"), "클로르페니라민은")
        self.assertEqual(medicine.topic_particle("코데인"), "코데인은")
        self.assertEqual(medicine.topic_particle("카페"), "카페는")

    def test_korean_particles(self):
        from ourhome.korean import josa
        self.assertEqual(josa("땅콩(4번)", "이/가"), "이")
        self.assertEqual(josa("우유(2번)", "이/가"), "가")
        self.assertEqual(josa("천식", "이/가"), "이")
        self.assertEqual(josa("판콜에이", "과/와"), "와")
        self.assertEqual(josa("울트라셋이알서방정", "은/는"), "은")
        self.assertEqual(josa("Tylenol", "을/를"), "을(를)")

    def test_welfare_target_filter(self):
        disabled_only = {"servId": "A", "trgterIndvdlArray": "장애인,저소득"}
        income_only = {"servId": "B", "trgterIndvdlArray": "저소득"}
        open_all = {"servId": "C", "trgterIndvdlNmArray": ""}
        grandma, fam3 = {"name": "할머니", "age": 78}, {"household": []}
        kid, fam4 = {"name": "아이", "age": 10, "household": ["발달장애"]}, {"household": ["장애인"]}
        self.assertFalse(welfare.fits_target(disabled_only, grandma, fam3))
        self.assertTrue(welfare.fits_target(income_only, grandma, fam3))
        self.assertTrue(welfare.fits_target(open_all, grandma, fam3))
        self.assertTrue(welfare.fits_target(disabled_only, kid, fam4))

    def test_drug_name_variants(self):
        self.assertEqual(medicine.normalize_drug_name("노바스크정5밀리그람(암로디핀베실산염)"),
                         medicine.normalize_drug_name("노바스크정 5밀리그램"))
        self.assertEqual(medicine.search_variants("노바스크정5밀리그램"),
                         ["노바스크정5밀리그램", "노바스크정5밀리그람", "노바스크정"])

    def test_welfare_name_and_family_rules(self):
        dad, mom, son = {"name": "아빠", "age": 43}, {"name": "엄마", "age": 41}, {"name": "아들", "age": 9}
        fam = {"household": []}
        women = {"servNm": "여성취(창)업지원사업"}
        dads = {"servNm": "강남구 아빠 육아휴직장려금 지원사업"}
        pregnant = {"servNm": "철분제,엽산제 구매(임산부 및 영유아관리)"}
        self.assertFalse(welfare.fits(women, dad, fam))
        self.assertTrue(welfare.fits(women, mom, fam))
        self.assertTrue(welfare.fits(dads, dad, fam))
        self.assertFalse(welfare.fits(dads, son, fam))
        self.assertFalse(welfare.fits(pregnant, mom, fam))
        fam4 = {"household": ["장애인"]}
        pension = {"servNm": "장애인연금", "servDgst": "중증장애인에게 연금", "trgterIndvdlArray": "장애인,저소득"}
        family_care = {"servNm": "발달장애인 부모상담 지원", "servDgst": "부모의 심리 안정", "trgterIndvdlArray": "장애인"}
        self.assertFalse(welfare.fits(pension, mom, fam4))
        self.assertTrue(welfare.fits(family_care, mom, fam4))
        self.assertTrue(welfare.fits(pension, {"name": "아이", "age": 10, "household": ["발달장애"]}, fam4))
        self.assertIsNone(welfare.target_code(mom, fam4))

    def test_welfare_rank_income_last(self):
        rows = [{"servId": "A", "servNm": "생계급여", "inqNum": "900", "trgterIndvdlArray": "저소득"},
                {"servId": "B", "servNm": "기초연금", "inqNum": "100", "trgterIndvdlArray": ""}]
        self.assertEqual([r["servId"] for r in welfare.rank(rows)], ["B", "A"])

    def test_welfare_status_and_age_words(self):
        # 2026-12-01 실제 브리핑에서 맞지 않던 후보들
        fam = {"household": []}
        son9, son24 = {"name": "아들", "age": 9}, {"name": "큰아들", "age": 24}
        mom38, mom45, kid5 = {"name": "엄마", "age": 38}, {"name": "엄마", "age": 45}, {"name": "둘째", "age": 5}
        self.assertFalse(welfare.fits({"servNm": "입양아동 지원"}, son9, fam))
        self.assertTrue(welfare.fits({"servNm": "입양아동 지원"}, son9, {"household": ["입양"]}))
        self.assertFalse(welfare.fits({"servNm": "자립준비청년 자립수당 지급"}, son24, fam))
        self.assertFalse(welfare.fits({"servNm": "강남구 신혼부부 청년 전월세 대출이자 지원사업"}, mom38, fam))
        self.assertFalse(welfare.fits({"servNm": "고령자 취업 및 일자리사업 지원"}, mom45, fam))
        self.assertFalse(welfare.fits({"servNm": "가정양육수당 지원사업"}, son9, fam))
        self.assertFalse(welfare.fits({"servNm": "아동수당 지급"}, son9, fam))
        self.assertTrue(welfare.fits({"servNm": "아동수당 지급"}, {"name": "딸", "age": 7}, fam))
        self.assertFalse(welfare.fits({"servNm": "부모급여 지원"}, kid5, fam))
        self.assertTrue(welfare.fits({"servNm": "영유아보육료 지원"}, kid5, fam))
        self.assertTrue(welfare.fits({"servNm": "청년월세 지원"}, son24, fam))
        carer = {"servNm": "치매노인 가족 휴가제"}
        self.assertFalse(welfare.fits(carer, mom45, {"household": [], "members": [mom45]}))
        self.assertTrue(welfare.fits(carer, mom45, {"household": [], "members": [
            mom45, {"name": "할머니", "age": 80, "conditions": ["치매"]}]}))
        # 두 번째 실제 결과 검토(2026-12-01)
        self.assertFalse(welfare.fits({"servNm": "아가와 엄마를 위한 무료 공익보험(우체국 엄마보험)"}, son9, fam))
        self.assertFalse(welfare.fits({"servNm": "첫만남이용권"}, kid5, fam))
        grandma = {"name": "할머니", "age": 78, "conditions": ["고혈압", "당뇨", "무릎 관절통"]}
        self.assertFalse(welfare.fits({"servNm": "직장인 든든한 점심밥"}, grandma, fam))
        bp = {"servNm": "고혈압·당뇨병 등록관리사업"}
        self.assertFalse(welfare.fits(bp, mom45, fam))
        self.assertTrue(welfare.fits(bp, grandma, fam))
        self.assertTrue(welfare.fits({"servNm": "치매조기검진"}, grandma, fam))
        self.assertTrue(welfare.fits({"servNm": "암검진사업"}, mom45, fam))

    def test_welfare_rank_specific_before_broad(self):
        rows = [{"servId": "A", "servNm": "긴급돌봄 지원사업", "inqNum": "900",
                 "lifeArray": "영유아,아동,청소년,청년,중장년,노년"},
                {"servId": "B", "servNm": "기초연금", "inqNum": "100", "lifeArray": "노년"},
                {"servId": "C", "servNm": "주거안정 월세대출 보증", "inqNum": "950", "lifeArray": "청년",
                 "servDgst": "저소득 계층의 주거안정을 위해 월세대출을 보증합니다."}]
        self.assertEqual([r["servId"] for r in welfare.rank(rows)], ["B", "A", "C"])

    def test_welfare_new_window(self):
        self.assertTrue(welfare.is_new("20261201", "2026-12-08"))
        self.assertTrue(welfare.is_new("20261208", "2026-12-08"))
        self.assertFalse(welfare.is_new("20261130", "2026-12-08"))
        self.assertFalse(welfare.is_new("20261209", "2026-12-08"))
        self.assertEqual(welfare.life_stage(24), "청년")
        self.assertEqual(welfare.life_stage(5), "영유아")


class SnapshotTests(unittest.TestCase):
    def test_record_then_replay_without_network(self):
        tmp = Path(tempfile.mkdtemp())
        rec = DataClient("2026-12-08", mode="record", fetcher=fake_fetch, snapshot_root=tmp, cache_root=tmp / "c")
        body = rec.get("kma", "https://x/getVilageFcst", {"serviceKey": "SECRET", "nx": 61})
        saved = list((tmp / "2026-12-08").rglob("*.json"))
        self.assertEqual(len(saved), 1)
        self.assertNotIn("SECRET", saved[0].read_text(encoding="utf-8"))  # 키는 저장하지 않음

        def no_network(url, params):
            raise AssertionError("재생 중에는 인터넷을 쓰면 안 됨")
        rep = DataClient("2026-12-08", mode="auto", fetcher=no_network, snapshot_root=tmp, cache_root=tmp / "c")
        self.assertTrue(rep.replaying)
        self.assertEqual(rep.get("kma", "https://x/getVilageFcst", {"serviceKey": "OTHER", "nx": 61}), body)
        with self.assertRaises(DataUnavailable):
            rep.get("kma", "https://x/getVilageFcst", {"nx": 99})


    def test_air_realtime_refreshes_every_hour(self):
        """미세먼지 실시간은 시각이 바뀌면 다시 받고, 같은 시각 안에서는 다시 쓴다. 저장본은 그대로."""
        from ourhome import config
        tmp = Path(tempfile.mkdtemp())
        calls = []

        def fetch(url, params):
            calls.append(url)
            return fake_fetch(url, params)
        orig = config.now_kst_hour
        try:
            for hour in (9, 9, 14):
                config.now_kst_hour = lambda h=hour: h
                c = DataClient("2026-12-08", mode="live", fetcher=fetch, snapshot_root=tmp / "s", cache_root=tmp / "c")
                datagokr.air_realtime(c, "강남구")
                datagokr.kma_warning_status(c)  # 특보도 하루 중 새로 발표되므로 시각별로
            self.assertEqual(sum("Mesure" in u for u in calls), 2)   # 9시 1번 + 14시 1번
            self.assertEqual(sum("Pwn" in u for u in calls), 2)
            # 기준일 저장(record)은 시각 없이 저장해 재생 키가 바뀌지 않는다
            rec = DataClient("2026-12-08", mode="record", fetcher=fetch, snapshot_root=tmp / "s", cache_root=tmp / "c")
            datagokr.air_realtime(rec, "강남구")
            rep = DataClient("2026-12-08", mode="auto", fetcher=lambda u, p: 1 / 0,
                             snapshot_root=tmp / "s", cache_root=tmp / "c")
            self.assertTrue(datagokr.air_realtime(rep, "강남구"))
        finally:
            config.now_kst_hour = orig

    def test_error_response_is_not_cached(self):
        """키를 고친 뒤 같은 날 다시 실행하면 예전 오류가 아니라 새 응답을 받아야 한다."""
        tmp = Path(tempfile.mkdtemp())
        bad = json.dumps({"RESULT": {"CODE": "ERROR-290", "MESSAGE": "인증키가 유효하지 않습니다."}}, ensure_ascii=False)
        params = {"ATPT_OFCDC_SC_CODE": "B10", "SD_SCHUL_CODE": "7000001", "MLSV_YMD": "20261208"}

        def make(fetch):
            return DataClient("2026-12-08", mode="live", fetcher=fetch, snapshot_root=tmp / "s", cache_root=tmp / "c")
        with self.assertRaises(DataUnavailable) as ctx:
            neis._call(make(lambda u, p: bad), "mealServiceDietInfo", params)
        self.assertIn("ERROR-290", ctx.exception.reason)
        self.assertEqual(list((tmp / "c").rglob("*.json")), [])
        rows = neis._call(make(fake_fetch), "mealServiceDietInfo", params)
        self.assertEqual(len(rows), 1)
        self.assertEqual(len(list((tmp / "c").rglob("*.json"))), 1)

    def test_welfare_key_error_is_not_empty_result(self):
        text = ("<OpenAPI_ServiceResponse><cmmMsgHeader><errMsg>SERVICE ERROR</errMsg>"
                "<returnAuthMsg>SERVICE_KEY_IS_NOT_REGISTERED_ERROR</returnAuthMsg>"
                "<returnReasonCode>30</returnReasonCode></cmmMsgHeader></OpenAPI_ServiceResponse>")
        with self.assertRaises(DataUnavailable) as ctx:
            datagokr._xml_items(text, "중앙부처복지서비스", "servList")
        self.assertIn("SERVICE_KEY_IS_NOT_REGISTERED_ERROR", ctx.exception.reason)


    def test_welfare_no_data_is_empty_not_error(self):
        text = "<response><header><resultCode>30</resultCode><resultMessage>NO DATA FOUND</resultMessage></header></response>"
        self.assertEqual(datagokr._xml_items(text, "지자체복지서비스", "servList"), [])

    def test_http_error_keeps_body_out_of_answer(self):
        import requests
        from ourhome import client as client_mod

        class Resp:
            status_code = 400
            text = "<error>bad request serviceKey=SECRET123 SECRET%2B1</error>"

        def boom(*a, **k):
            raise requests.HTTPError(response=Resp())
        orig_get, orig_sleep = client_mod.requests.get, client_mod.time.sleep
        client_mod.requests.get, client_mod.time.sleep = boom, lambda s: None
        try:
            with self.assertRaises(DataUnavailable) as ctx:
                with self.assertLogs("ourhome.client", "WARNING") as logs:
                    client_mod._http_get("https://x/getDrugPrdtPrmsnInq08", {"serviceKey": "SECRET+1"})
        finally:
            client_mod.requests.get, client_mod.time.sleep = orig_get, orig_sleep
        self.assertIn("HTTP 400", ctx.exception.reason)
        self.assertNotIn("<error>", ctx.exception.reason)  # 기관 오류 본문은 답에 넣지 않는다
        self.assertIn("bad request", logs.output[0])  # 서버 로그에는 남긴다
        self.assertNotIn("SECRET%2B1", logs.output[0])  # URL 인코딩된 키도 가린다

    def test_quota_error_is_short_and_readable(self):
        """공공데이터포털 이용 한도(429)는 XML 대신 짧은 이유로 안내한다."""
        import requests
        from ourhome import client as client_mod

        for code, when in [("LIMITED_NUMBER_OF_SERVICE_REQUESTS_EXCEEDS_ERROR", "하루"),
                           ("LIMITED_NUMBER_OF_SERVICE_REQUESTS_PER_SECOND_EXCEEDS_ERROR", "1초당")]:
            class Resp:
                status_code = 429
                text = ('<?xml version="1.0" encoding="UTF-8"?><OpenAPI_ServiceResponse><cmmMsgHeader>'
                        f'<errMsg>SERVICE ERROR</errMsg><returnAuthMsg>{code}</returnAuthMsg>'
                        '<returnReasonCode>22</returnReasonCode></cmmMsgHeader></OpenAPI_ServiceResponse>')

            def boom(*a, _r=Resp, **k):
                raise requests.HTTPError(response=_r())
            orig_get, orig_sleep = client_mod.requests.get, client_mod.time.sleep
            client_mod.requests.get, client_mod.time.sleep = boom, lambda s: None
            try:
                with self.assertRaises(DataUnavailable) as ctx:
                    client_mod._http_get("https://x/NationalWelfarelistV001", {"serviceKey": "K"})
            finally:
                client_mod.requests.get, client_mod.time.sleep = orig_get, orig_sleep
            reason = ctx.exception.reason
            self.assertIn(f"{when} 이용 한도 초과", reason)
            self.assertIn(code, reason)
            self.assertNotIn("<", reason)


class ReadOnlyCacheTests(unittest.TestCase):
    """배포 서버에서 앱 폴더에 쓸 수 없어도 도구는 답해야 한다(2026-12-03 Cloudtype 첫 배포)."""

    def test_cache_write_failure_still_answers(self):
        import tempfile as tf
        from pathlib import Path
        from ourhome import client as client_mod

        root = Path(tf.mkdtemp())
        real = client_mod._write_json
        tmp_root = Path(tf.gettempdir()) / "ourhome-cache"

        def only_tmp(target, record):
            if tmp_root not in target.parents:
                raise PermissionError(13, "Read-only file system")
            real(target, record)
        client_mod._write_json = only_tmp
        try:
            c = client_mod.DataClient("2026-12-03", mode="live", fetcher=lambda u, p: "BODY",
                                      snapshot_root=root / "snap", cache_root=root / "cache")
            self.assertEqual(c.get("neis", "https://x/a", {"q": 1}), "BODY")
            self.assertEqual(c.cache_dir.parent, tmp_root)

            def nowhere(target, record):
                raise PermissionError(13, "Read-only file system")
            client_mod._write_json = nowhere
            c2 = client_mod.DataClient("2026-12-03", mode="live", fetcher=lambda u, p: "BODY2",
                                       snapshot_root=root / "snap", cache_root=root / "cache2")
            self.assertEqual(c2.get("neis", "https://x/b", {"q": 2}), "BODY2")
        finally:
            client_mod._write_json = real

    def test_fallback_cache_is_found_by_next_request(self):
        """한 요청이 임시 폴더로 옮겨 저장하면, 다음 요청도 그 저장분을 찾아 다시 부르지 않는다."""
        import tempfile as tf
        from pathlib import Path
        from ourhome import client as client_mod, config as cfg

        real, old_dir = client_mod._write_json, cfg.CACHE_DIR
        tmp_root = Path(tf.gettempdir()) / "ourhome-cache"
        cfg.CACHE_DIR = Path(tf.mkdtemp()) / "readonly"

        def only_tmp(target, record):
            if tmp_root not in target.parents:
                raise PermissionError(13, "Read-only file system")
            real(target, record)
        client_mod._write_json = only_tmp
        calls = []
        uniq = __import__("uuid").uuid4().hex  # 임시 폴더는 테스트끼리 같이 쓰므로 매번 다른 요청으로

        def fetch(u, p):
            calls.append(u)
            return "BODY"
        try:
            for _ in range(2):
                c = client_mod.DataClient("2026-12-03", mode="live", fetcher=fetch, snapshot_root=Path(tf.mkdtemp()))
                self.assertEqual(c.get("neis", "https://x/shared", {"q": uniq}), "BODY")
            self.assertEqual(len(calls), 1)
            self.assertEqual(client_mod.cache_status()["cache_dir"], "임시 폴더")
        finally:
            client_mod._write_json, cfg.CACHE_DIR = real, old_dir
            client_mod._SHARED_CACHE_FALLBACK.clear()


class FindSchoolTests(unittest.TestCase):
    def client(self):
        tmp = Path(tempfile.mkdtemp())
        return DataClient("2026-12-08", mode="live", fetcher=fake_fetch, snapshot_root=tmp / "s", cache_root=tmp / "c")

    def test_peanut_school_in_gu(self):
        found, st = find_school.search(self.client(), "B10", "2026-12-08", 4, gu="강남구")
        self.assertEqual([f["code"] for f in found], ["7000001"])
        self.assertEqual(found[0]["dishes"], ["땅콩멸치볶음"])
        self.assertEqual(st["schools"], 1)

    def test_any_lunch_and_special_school(self):
        found, _ = find_school.search(self.client(), "B10", "2026-12-08", 0, gu="마포구")
        self.assertEqual([f["code"] for f in found], ["7000002"])
        found, _ = find_school.search(self.client(), "B10", "2026-12-08", 0, kind="특수학교", gu="종로구")
        self.assertEqual([f["code"] for f in found], ["7000003"])

    def test_no_menu_yet(self):
        found, st = find_school.search(self.client(), "B10", "2026-12-09", 4)
        self.assertEqual(found, [])
        self.assertEqual(st["with_lunch"], 0)


class CheckApisTests(unittest.TestCase):
    def test_all_checks_pass_on_fake_responses(self):
        tmp = Path(tempfile.mkdtemp())
        client = DataClient("2026-12-08", mode="live", fetcher=fake_fetch, snapshot_root=tmp / "s", cache_root=tmp / "c")
        lines, report = check_apis.run_checks(client, "2026-12-08")
        self.assertEqual(len(lines), len(check_apis.CHECKS))
        self.assertFalse([ln for ln in lines if ln.startswith("[ERR]")], lines)
        self.assertIn("Acetaminophen", report[f"식약처 허가정보({check_apis.OTC})"]["sample"]["ITEM_INGR_NAME"])

    def test_missing_field_is_flagged(self):
        tmp = Path(tempfile.mkdtemp())
        client = DataClient("2026-12-08", mode="live", fetcher=fake_fetch, snapshot_root=tmp / "s", cache_root=tmp / "c")
        checks = [("특일", lambda c, d: datagokr.holidays(c, 2026, 12), ["locdate", "없는항목"], None)]
        lines, report = check_apis.run_checks(client, "2026-12-08", checks)
        self.assertTrue(lines[0].startswith("[?? ]"))
        self.assertEqual(report["특일"]["missing"], ["없는항목"])


class ScenarioTests(Base):
    """기획서 5장 테스트 시나리오의 판정 부분."""

    def test_s1_family3_briefing_parts(self):
        meal = tools.check_school_meal("2026-12-08", 3, family3_with_school())
        risky = self.texts(meal, "급식 알레르기", "위험")
        self.assertEqual(len(risky), 2)  # 땅콩멸치볶음(땅콩) + 우유(우유)
        self.assertIn("땅콩멸치볶음", risky[0])
        self.assertIn("땅콩(4번)", risky[0])
        self.assertIn("우유(2번)", risky[1])

        air = tools.check_air_weather("2026-12-08", 3)
        sib = [i for i in air["items"] if i["who"] == "딸"]
        self.assertEqual(sib[0]["grade"], "나쁨")  # 보통(07시 값) → 천식 기준 나쁨
        self.assertTrue(any(i["topic"] == "기상특보" and "한파" in i["text"] for i in air["items"]))
        self.assertEqual(air["items"][0]["level"], "위험")  # 위험이 맨 위

        meds = tools.check_medicine(family_id=3)
        sched = self.texts(meds, "오늘 드실 약")
        self.assertEqual(len(sched), 1)
        self.assertTrue(sched[0].startswith("아침:"))

    def test_s2_otc_acetaminophen_overlap(self):
        r = tools.check_medicine("판콜에이", "할머니", 3, as_of="2026-12-08")
        top = r["items"][0]
        self.assertEqual((top["level"], top["topic"]), ("위험", "성분 중복"))
        self.assertIn("아세트아미노펜", top["text"])
        self.assertIn("울트라셋이알서방정", top["text"])
        self.assertTrue(any(i["topic"] == "노인주의" for i in r["items"]))
        self.assertIn("약사님께", r["pharmacist_memo"])

    def test_s2_effect_group_by_different_ingredients(self):
        """성분 기준 효능군 중복: 다른 성분끼리 같은 효능군이면 알린다(효능군 값은 시험용 가짜)."""
        def fetch(url, params):
            if "getEfcyDplctInfoList03" in url and params.get("itemName") in ("클로르페니라민", "트라마돌"):
                return json.dumps({"header": {"resultCode": "00"}, "body": {"items": [
                    {"ITEM_NAME": f"시험정({params['itemName']})", "INGR_NAME": params["itemName"], "EFFECT_NAME": "시험효능군"}],
                    "totalCount": 1}}, ensure_ascii=False)
            return fake_fetch(url, params)
        # 호출마다 새 캐시: 어떤 이름으로 DUR 를 불렀는지 매번 기록하려고
        tools.CLIENT_FACTORY = lambda d: DataClient(d, mode="live", fetcher=fetch, snapshot_root=self.tmp / "snap2",
                                                    cache_root=Path(tempfile.mkdtemp()))
        r = tools.check_medicine("판콜에이", "할머니", 3, as_of="2026-12-08")
        eff = self.texts(r, topic="효능군 중복")
        self.assertEqual(len(eff), 1)
        self.assertIn("울트라셋이알서방정", eff[0])
        self.assertIn("클로르페니라민·트라마돌", eff[0])

    def test_s3_family1_no_allergy_or_medicine_warning(self):
        members = families.test_family(1)["members"]
        members[0]["school"] = dict(SCHOOL)
        meal = tools.check_school_meal("2026-12-08", 1, members)
        self.assertEqual(self.texts(meal, level="위험"), [])
        sup = tools.find_family_support("2026-12-08", 1)
        members = {m for i in sup["items"] for m in i["members"]}
        self.assertTrue({"딸", "아들"} <= members)
        self.assertTrue(any("청년월세" in t for t in self.texts(sup)))
        # 10살 딸에게 아동수당(만 9세 미만)은 후보로 두지 않는다
        self.assertFalse(any("아동수당" in i["text"] and "딸" in i["members"] for i in sup["items"]))
        # 네 식구 모두에게 나오는 서비스는 '가족' 한 줄로 합친다
        both = [i for i in sup["items"] if i["who"] == "가족"]
        self.assertTrue(both and all(len(i["members"]) == 4 for i in both))
        self.assertEqual(len({(i["topic"], i["text"]) for i in sup["items"]}), len(sup["items"]))

    def test_s4_new_support_on_top(self):
        r = tools.find_family_support("2026-12-08", 4, member_name="딸")
        first = r["items"][0]
        self.assertTrue(first["new"])
        self.assertIn("[새 지원]", first["text"])
        self.assertFalse(any("오래된 지원" in t and "[새 지원]" in t for t in self.texts(r)))

    def test_tomorrow_air_uses_forecast(self):
        # 내일은 측정값이 없으므로 에어코리아 대기질 예보로 보고, 천식 딸은 한 단계 엄격하게
        r = tools.check_air_weather("2026-12-09", 3)
        air = [i for i in r["items"] if i["topic"].startswith("대기질")]
        self.assertTrue(air and all("대기질 예보" in i["source"] for i in air))
        self.assertTrue(any(i["who"] == "가족" and "보통" in i["text"] for i in air))
        self.assertTrue(any(i["who"] == "딸" and "나쁨 기준" in i["text"] for i in air))
        self.assertFalse(any("측정값" in e for e in r["errors"]))

    def test_support_output_is_compact(self):
        # 빌더 에이전트의 도구 결과 글자 수 상한에 걸리지 않게 내부 필드는 빼고, 새 지원은 사람마다 몇 개만 보여 준다
        r = tools.find_family_support("2026-12-08", 4, member_name="딸")
        for it in r["items"]:
            self.assertFalse({"serv_id", "last_modified", "period", "link"} & set(it))
        orig = tools.NEW_PER_MEMBER
        tools.NEW_PER_MEMBER = 0
        try:
            r = tools.find_family_support("2026-12-08", 4, member_name="딸")
        finally:
            tools.NEW_PER_MEMBER = orig
        self.assertFalse(any(i.get("new") for i in r["items"]))
        self.assertIn("딸", r.get("more_new", ""))

    def test_s6_honest_errors(self):
        members = copy.deepcopy(family3_with_school())
        grandma = next(m for m in members if m["name"] == "할머니")
        grandma["medicines"].append({"name": "없는약정", "times": ["아침"]})
        r = tools.check_medicine(member_name="할머니", family_id=3, members=members)
        self.assertTrue(any("‘없는약정’은 허가 제품 이름으로 찾지 못했어요" in t for t in self.texts(r, level="할 일")))
        # 가족 데이터의 '밀리그램' 표기와 허가정보의 '밀리그람' 표기가 달라도 찾아야 한다
        self.assertFalse(any("노바스크" in t and "찾을 수 없는" in t for t in self.texts(r)))
        self.assertFalse(any("아스피린" in t and "찾을 수 없는" in t for t in self.texts(r)))

        xmas = tools.check_school_meal("2026-12-25", 3, family3_with_school(), member_name="아들")
        self.assertIn("기독탄신일 공휴일이라 급식이 없어요.", self.texts(xmas, "급식"))

        march = tools.check_school_meal("2027-03-02", 3, family3_with_school(), member_name="아들")
        self.assertTrue(any("학교가 아직 이날 식단을 올리지 않았어요. 알레르기 확인을 하지 못했으니" in t for t in self.texts(march, "급식")))

    def test_s7_daycare_pasted_menu(self):
        r = tools.check_school_meal(family_id=2, member_name="아들",
                                    pasted_menu="쌀밥, 소고기미역국, 달걀말이, 깍두기, 요구르트")
        risky = self.texts(r, level="위험")
        self.assertEqual(len(risky), 1)
        self.assertIn("달걀말이", risky[0])

    def test_same_input_same_output(self):
        a = tools.check_medicine("판콜에이", "할머니", 3, as_of="2026-12-08")
        b = tools.check_medicine("판콜에이", "할머니", 3, as_of="2026-12-08")
        self.assertEqual(json.dumps(a, ensure_ascii=False), json.dumps(b, ensure_ascii=False))

    def test_test_family_is_read_only(self):
        members = families.test_family(3)["members"]
        members[0]["allergies"].append("우유")
        self.assertEqual(families.test_family(3)["members"][0]["allergies"], ["땅콩", "우유"])


class RecentCopyTests(unittest.TestCase):
    def test_slow_welfare_uses_recent_copy_and_says_so(self):
        """복지 기관이 실패하면 최근 7일 안에 받아 둔 같은 조회로 답하고 며칠 전 것인지 알린다."""
        import datetime as _dt
        from ourhome import client as client_mod, config as cfg
        root = Path(tempfile.mkdtemp())
        today = cfg.today_kst()
        yday = (_dt.date.fromisoformat(today) - _dt.timedelta(days=2)).isoformat()
        c0 = DataClient(yday, mode="live", fetcher=lambda u, p: "OLD", cache_root=root, snapshot_root=root / "s")
        c0.cache_dir = root / yday
        self.assertEqual(c0.get("welfare", "https://x/w", {"a": 1}), "OLD")

        def down(u, p):
            raise DataUnavailable("welfare", "응답 없음 (ReadTimeout)")
        c = DataClient(today, mode="live", fetcher=down, cache_root=root, snapshot_root=root / "s")
        self.assertEqual(c.get("welfare", "https://x/w", {"a": 1}), "OLD")
        self.assertEqual(c.stale_days, {"welfare": 2})
        with self.assertRaises(DataUnavailable):  # 날씨·급식 같은 자료는 옛 것을 쓰지 않는다
            c.get("kma", "https://x/w", {"a": 1})
        self.assertIsNotNone(client_mod.RECENT_COPY_DAYS)


class WarmUpTests(Base):
    def test_warm_up_runs_all_test_families_without_crashing(self):
        from ourhome import server as srv
        n = srv.warm_up_once()
        self.assertEqual(n, len(srv.WARMUP_CALLS) * 4 + len(srv.WARMUP_EXTRA))

    def test_warm_up_can_be_turned_off(self):
        import os
        import threading
        from ourhome import server as srv
        before = {t.name for t in threading.enumerate()}
        os.environ["OURHOME_WARMUP"] = "0"
        try:
            srv.start_warm_up()
        finally:
            del os.environ["OURHOME_WARMUP"]
        self.assertNotIn("warmup", {t.name for t in threading.enumerate()} - before)


class ToolAnnotationTests(unittest.TestCase):
    def test_all_tools_are_marked_read_only(self):
        import asyncio
        from ourhome import server as srv
        tools = asyncio.run(srv.server.list_tools())
        self.assertEqual(len(tools), 5)
        for t in tools:
            # 공공 API 4개는 읽기만 하고, 아침 알림 설정만 서버에 시각을 저장한다(지우거나 되돌릴 수 없는 일은 없음)
            self.assertEqual(t.annotations.read_only_hint, t.name != "set_morning_briefing", t.name)
            self.assertFalse(t.annotations.destructive_hint, t.name)


if __name__ == "__main__":
    unittest.main()


class NationwideTests(Base):
    """서울 테스트 가족 밖, 전국 어느 시군구에서도 도구가 돌아가는지."""

    def test_region_table_covers_country(self):
        rows = regions.table()
        self.assertGreater(len(rows), 250)
        self.assertEqual(len({r["ctpv"] for r in rows}), 16)
        # 테스트 가족 격자는 표와 같다(기상청 격자 엑셀 2610)
        for fid in (1, 2, 3, 4):
            reg = families.test_family(fid)["region"]
            row = regions.find(reg["ctpv"], reg["sgg"])
            self.assertEqual((row["nx"], row["ny"]), (reg["nx"], reg["ny"]))

    def test_find_by_various_spellings(self):
        for ctpv, sgg, want in [(None, "부산 해운대구", ("부산광역시", "해운대구")),
                                ("부산", "해운대구", ("부산광역시", "해운대구")),
                                (None, "광주시", ("경기도", "광주시")),
                                ("광주광역시", "북구", ("전남광주통합특별시", "북구")),
                                ("경기도", "수원시 장안구", ("경기도", "수원시장안구")),
                                ("세종시", None, ("세종특별자치시", "세종특별자치시")),
                                ("강원도", "강릉시", ("강원특별자치도", "강릉시"))]:
            row = regions.find(ctpv, sgg)
            self.assertEqual((row["ctpv"], row["sgg"]), want, (ctpv, sgg))
        with self.assertRaisesRegex(regions.RegionError, "어느 시·도"):
            regions.find(None, "중구")
        with self.assertRaises(regions.RegionError):
            regions.find("부산", "없는구")

    def test_welfare_names_try_old_names(self):
        self.assertEqual(regions.welfare_names(regions.find("광주", "북구")),
                         [("전남광주통합특별시", "북구"), ("광주광역시", "북구")])
        self.assertEqual(regions.welfare_names(regions.find("경기", "수원시장안구"))[0], ("경기도", "수원시"))

    def test_warning_area_by_zone(self):
        text = ("o 한파주의보 : 서울, 경기도(가평, 양평)\n"
                "o 건조주의보 : 강원도(강릉평지, 고성평지), 부산(부산동부)\no 강풍주의보 : 경상남도(통영, 거제)")
        hit = lambda addr: [w["name"] for w in aw.parse_warnings(text, regions.warn_spec(regions.find(None, addr)))]
        self.assertEqual(hit("경기 가평군"), ["한파주의보"])
        self.assertEqual(hit("경기 수원시"), [])
        self.assertEqual(hit("강원 고성군"), ["건조주의보"])
        self.assertEqual(hit("경남 고성군"), [])  # 같은 '고성'이라도 다른 도
        self.assertEqual(hit("부산 해운대구"), ["건조주의보"])
        self.assertEqual(hit("서울 마포구"), ["한파주의보"])
        self.assertEqual(aw.parse_warnings(text, "서울")[0]["name"], "한파주의보")  # 예전 글자 방식

    def test_test_family_region_unchanged(self):
        self.assertEqual(families.resolve(3)["region"], families.test_family(3)["region"])
        moved = families.resolve(3, region={"address": "부산 해운대구"})["region"]
        self.assertEqual((moved["ctpv"], moved["nx"], moved["ny"]), ("부산광역시", 99, 75))
        self.assertNotIn("station", moved)

    def test_air_weather_busan_picks_nearest_working_station(self):
        r = tools.check_air_weather("2026-12-08", 3, region={"ctpv": "부산", "sgg": "해운대구"})
        srcs = {i["source"] for i in r["items"] if i["topic"] == "대기질"}
        # 가장 가까운 '점검중'은 값이 없어 건너뛰고, 도로변보다 도시대기 측정소를 먼저 쓴다
        self.assertEqual(srcs, {"에어코리아 좌동 측정소 2026-12-08 07:00"})
        self.assertTrue(self.texts(r, "옷차림"))
        self.assertEqual(r["errors"], [])

    def test_school_by_name_nationwide(self):
        members = [{"name": "아들", "age": 9, "school": {"name": "해운대초등학교"}, "allergies": ["땅콩"]}]
        r = tools.check_school_meal("2026-12-08", members=members, region={"address": "부산 해운대구"})
        self.assertTrue(self.texts(r, "급식 알레르기", "위험"))
        # 같은 이름이 부산·서울에 있으면 사는 지역으로 고른다
        members[0]["school"] = {"name": "중앙초등학교"}
        r = tools.check_school_meal("2026-12-08", members=members, region={"address": "부산 중구"})
        self.assertTrue(self.texts(r, "급식 알레르기", "위험"))
        # 지역을 모르면 지어내지 않고 되묻는다
        r = tools.check_school_meal("2026-12-08", members=members)
        self.assertTrue(any("여러 곳" in e for e in r["errors"]))


class LooseInputTests(Base):
    """모델이 넘기는 값 모양이 조금 달라도 판정이 같고, 안내 문구가 그대로 전달되는지."""

    def test_string_allergy_is_not_split_into_letters(self):
        # '땅콩'을 목록 대신 글자로 넘겨도 '땅'·'콩'으로 쪼개 대두 등을 잘못 경고하지 않는다
        as_text = [{"name": "아들", "age": 9, "school": dict(SCHOOL), "allergies": "땅콩"}]
        as_list = [{"name": "아들", "age": 9, "school": dict(SCHOOL), "allergies": ["땅콩"]}]
        a = tools.check_school_meal("2026-12-08", members=as_text)
        b = tools.check_school_meal("2026-12-08", members=as_list)
        self.assertEqual(a["items"], b["items"])
        self.assertEqual([i["allergens"] for i in a["items"] if i["level"] == "위험"], [["땅콩(4번)"]])

    def test_other_key_names_and_json_strings(self):
        # 2026-12-05 Playground: 모델이 relation·나이·city 같은 다른 키, 또는 JSON 글자로 넘김
        fam = families.resolve(members=[{"relation": "아들", "나이": "9세", "allergy": "땅콩", "학교": "해운대초등학교"},
                                        {"호칭": "할머니", "age_years": 75}],
                               region={"city": "부산광역시", "district": "해운대구"})
        self.assertEqual([m["name"] for m in fam["members"]], ["아들", "할머니"])
        self.assertEqual([m.get("age") for m in fam["members"]], [9, 75])
        self.assertEqual(fam["members"][0]["allergies"], ["땅콩"])
        self.assertEqual(fam["members"][0]["school"], {"name": "해운대초등학교"})
        self.assertEqual((fam["region"]["ctpv"], fam["region"]["sgg"]), ("부산광역시", "해운대구"))
        fam = families.resolve(members='[{"name": "딸", "age": 7}]', region='{"주소": "부산 해운대구"}')
        self.assertEqual(fam["members"][0]["name"], "딸")
        self.assertEqual(fam["region"]["sgg"], "해운대구")
        fam = families.resolve(members=['{"name": "딸", "age": 7}'], region={"where": "부산 해운대구"})
        self.assertEqual(fam["members"][0]["age"], 7)
        self.assertEqual(fam["region"]["sgg"], "해운대구")

    def test_loose_shapes(self):
        fam = families.resolve(members=["엄마", {"age": "9세", "conditions": "천식, 아토피", "school": "해운대초등학교",
                                                 "medicines": "타이레놀"}], household="장애인")
        kid = fam["members"][1]
        self.assertEqual(fam["members"][0], {"name": "엄마"})
        self.assertEqual((kid["name"], kid["age"], kid["conditions"]), ("구성원2", 9, ["천식", "아토피"]))
        self.assertEqual(kid["school"], {"name": "해운대초등학교"})
        self.assertEqual(kid["medicines"], [{"name": "타이레놀", "times": []}])
        self.assertEqual(fam["household"], ["장애인"])
        with self.assertRaisesRegex(ValueError, "숫자로"):
            families.resolve(members=[{"name": "아이", "age": "열살"}])
        with self.assertRaisesRegex(ValueError, "연-월-일"):
            tools.check_school_meal("2026-13-45", 3)

    def test_medicine_question_without_family(self):
        r = tools.check_medicine(otc_name="판콜에이")
        self.assertEqual(r["errors"], [])
        self.assertTrue(any("효능" in t for t in self.texts(r)))

    def test_server_passes_guidance_to_model(self):
        from mcp.server.mcpserver.exceptions import ToolError
        from ourhome import server
        with self.assertRaisesRegex(ToolError, "어느 시·도"):
            server._run(tools.check_air_weather, "2026-12-08", 1, None, {"sgg": "중구"})


class KmaBaseTests(unittest.TestCase):
    def test_early_morning_uses_previous_2300(self):
        from ourhome import config
        kst = config.KST
        import datetime as dt
        early = dt.datetime(2026, 12, 2, 2, 20, tzinfo=kst)
        self.assertEqual(config.kma_base("2026-12-02", early), ("20261201", "2300"))
        self.assertEqual(config.kma_base("2026-12-02", early.replace(hour=5, minute=10)), ("20261202", "0500"))
        # 지난 날짜는 그날 05시 발표 그대로
        self.assertEqual(config.kma_base("2026-12-01", early), ("20261201", "0500"))
        # 내일·모레는 아직 그날 발표가 없으므로 지금 받을 수 있는 최신 발표(그 안에 내일 예보가 있음)
        self.assertEqual(config.kma_base("2026-12-03", early), ("20261201", "2300"))
        self.assertEqual(config.kma_base("2026-12-03", early.replace(hour=9)), ("20261202", "0500"))

    def test_forecast_grade_picks_region_latest_and_worse(self):
        from ourhome.rules import air_weather as aw
        rows = [
            {"informCode": "PM10", "informData": "2026-12-06", "dataTime": "2026-12-04 17시 발표",
             "informGrade": "서울 : 나쁨,경기북부 : 나쁨,경기남부 : 보통"},
            {"informCode": "PM10", "informData": "2026-12-06", "dataTime": "2026-12-05 05시 발표",
             "informGrade": "서울 : 보통,경기북부 : 좋음,경기남부 : 보통"},
            {"informCode": "PM25", "informData": "2026-12-06", "dataTime": "2026-12-05 05시 발표",
             "informGrade": "서울 : 좋음,경기북부 : 나쁨,경기남부 : 좋음"},
            {"informCode": "PM25", "informData": "2026-12-05", "dataTime": "2026-12-05 05시 발표",
             "informGrade": "서울 : 매우나쁨"},
        ]
        g = aw.forecast_grade(rows, "2026-12-06", "서울특별시")
        self.assertEqual((aw.GRADES[g["grade"]], g["by"]), ("보통", "미세먼지"))  # 최신 발표(05시) 기준
        g = aw.forecast_grade(rows, "2026-12-06", "경기도")
        self.assertEqual((aw.GRADES[g["grade"]], g["by"]), ("나쁨", "초미세먼지"))  # 경기 남·북 중 나쁜 쪽
        self.assertIsNone(aw.forecast_grade(rows, "2026-12-07", "서울특별시"))


class ServerTests(unittest.TestCase):
    def test_port_prefers_platform_port(self):
        import os
        from ourhome import server
        old = {k: os.environ.get(k) for k in ("PORT", "OURHOME_PORT")}
        try:
            os.environ.pop("PORT", None)
            os.environ["OURHOME_PORT"] = "8000"
            self.assertEqual(server.port(), 8000)
            os.environ["PORT"] = "3000"
            self.assertEqual(server.port(), 3000)
        finally:
            for k, v in old.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v

    def test_ping_health_url(self):
        from scripts import ping_server
        self.assertEqual(ping_server.health_url("https://a.example/mcp"), "https://a.example/health")
        self.assertEqual(ping_server.health_url("https://a.example/mcp/"), "https://a.example/health")


class AuditFixTests(Base):
    """2026-12-02 코드 점검에서 찾은 문제들."""

    def test_allergy_with_suffix_still_matches(self):
        # '땅콩 알레르기'로 넘겨도 땅콩으로 본다(전에는 '표시 메뉴가 없어요'라고 잘못 안심시킴)
        m = [{"name": "아들", "age": 9, "school": SCHOOL, "allergies": ["땅콩 알레르기"]}]
        r = tools.check_school_meal(as_of="2026-12-08", members=m)
        self.assertTrue(any("땅콩멸치볶음" in t for t in self.texts(r, level="위험")))

    def test_unknown_allergy_is_not_reported_as_safe(self):
        m = [{"name": "아들", "age": 9, "school": SCHOOL, "allergies": ["키위"]}]
        r = tools.check_school_meal(as_of="2026-12-08", members=m)
        self.assertFalse(any("표시 메뉴가 없어요" in t for t in self.texts(r)))
        self.assertTrue(any("확인할 수 없어요" in t for t in self.texts(r, level="할 일")))
        r = tools.check_school_meal(as_of="2026-12-08", members=[{"name": "아들", "allergies": ["키위"]}],
                                    pasted_menu="키위샐러드, 밥")
        self.assertFalse(any("해당 없음" in t for t in self.texts(r)))

    def test_allergy_groups(self):
        self.assertEqual(allergy.split_known(["견과류", "달걀"])[0], ["땅콩", "호두", "잣", "난류"])

    def test_pasted_menu_without_allergy_explains(self):
        r = tools.check_school_meal(as_of="2026-12-08", members=[{"name": "아들", "age": 5}], pasted_menu="계란찜")
        self.assertIn("알레르기 정보", r["note"])

    def test_member_without_age_does_not_crash(self):
        m = [{"name": "할머니", "age": None}, {"name": "딸", "age": 7}]
        r = tools.check_air_weather(as_of="2026-12-08", members=m, region={"ctpv": "서울특별시", "sgg": "강남구",
                                                                         "station": "강남구"})
        warn = [i for i in r["items"] if i["topic"] == "기상특보"]
        self.assertEqual(warn[0]["affects"], ["딸"])
        r = tools.find_family_support(as_of="2026-12-08", members=[{"name": "엄마"}],
                                      region={"ctpv": "서울특별시", "sgg": "강남구"})
        self.assertIn("엄마의 나이를 알려 주시면", r["errors"][0])

    def test_blank_drug_name_is_not_matched(self):
        self.assertIsNone(medicine.best_match([{"ITEM_NAME": "타이레놀정"}], "  "))

    def test_loose_shapes(self):
        fam = families.resolve(None, {"name": "엄마", "age": 30}, "부산 해운대구")
        self.assertEqual([m["name"] for m in fam["members"]], ["엄마"])
        self.assertEqual(fam["region"]["sgg"], "해운대구")
        self.assertEqual(families.find_member(families.resolve(3), "할머니 ")[0]["age"], 78)
        self.assertEqual(tools.config.parse_date("2026-12-8"), "2026-12-08")

    def test_midnight_air_value(self):
        rows = [{"dataTime": "2026-12-01 23:00"}, {"dataTime": "2026-12-01 24:00"}]
        self.assertEqual(aw.pick_morning(rows, "2026-12-02", 1)["dataTime"], "2026-12-01 24:00")
        self.assertIsNone(aw.pick_morning(rows, "2026-12-01", 7))


class AuditFixTests2(Base):
    """2026-12-02 2차 점검."""

    def test_region_variants(self):
        cases = {"서울 강남구 역삼동": "강남구", "부산 해운대구 우동 123": "해운대구", "포항 북구": "포항시북구",
                 "인천 남구": "미추홀구", "인천 동구": "제물포구", "세종시": "세종특별자치시",
                 "구미 옥계동": "구미시", "경북 구미 옥계동": "구미시", "가평 청평면": "가평군", "수원 영통동": "수원시영통구"}
        for addr, sgg in cases.items():
            self.assertEqual(regions.find(None, addr)["sgg"], sgg, addr)
        with self.assertRaises(regions.RegionError) as e:
            regions.find(None, "인천 중구")
        self.assertIn("제물포구·영종구", str(e.exception))
        self.assertEqual(regions.complete({"ctpv": "부산광역시", "address": "부산 해운대구"})["sgg"], "해운대구")

    def test_daycare_by_name_and_condition_words(self):
        r = tools.check_school_meal(as_of="2026-12-08", members=[{"name": "아들", "school": "해님어린이집"}])
        self.assertTrue(any("붙여넣어" in t for t in self.texts(r)))
        self.assertTrue(aw.is_sensitive({"conditions": ["소아천식"]}))

    def test_medicine_asks_who_when_several_take_medicine(self):
        m = families.test_family(3)["members"]
        m[3]["medicines"] = ["노바스크정5밀리그램"]
        with self.assertRaises(ValueError) as e:
            tools.check_medicine(otc_name="판콜에이", members=m, as_of="2026-12-08")
        self.assertIn("누가 드실 약", str(e.exception))

    def test_replay_falls_back_only_for_dateless_data(self):
        snap = self.tmp / "snap" / "2026-12-08"
        snap.mkdir(parents=True)
        c = DataClient("2026-12-08", mode="auto", fetcher=fake_fetch, snapshot_root=self.tmp / "snap",
                       cache_root=self.tmp / "cache")
        self.assertTrue(datagokr.drug_permit(c, "판콜에이"))  # 약 정보는 실시간으로 대신
        with self.assertRaises(DataUnavailable):
            datagokr.air_realtime(c, "강남구")  # 그날 아침 값은 대신하지 않음
        strict = DataClient("2026-12-08", mode="auto", fetcher=fake_fetch, snapshot_root=self.tmp / "snap",
                            cache_root=self.tmp / "cache", live_fallback=False)
        with self.assertRaises(DataUnavailable):
            datagokr.drug_permit(strict, "판콜에이")


class AuditFixTests3(Base):
    """2026-12-02 3차 점검(입력 조합·망가진 응답 자동 대입)."""

    def test_odd_member_values(self):
        fam = families.resolve(None, [{"name": "아들", "age": "", "allergies": [None, "땅콩"]}])
        self.assertNotIn("age", fam["members"][0])
        self.assertEqual(fam["members"][0]["allergies"], ["땅콩"])
        self.assertEqual(families.find_member(families.resolve(3), " 엄마")[0]["name"], "엄마")
        with self.assertRaises(ValueError):
            tools.check_medicine(otc_name="판콜에이", member_name=123, as_of="2026-12-08", family_id=3)

    def test_same_label_twice_shows_age(self):
        m = [{"name": "아들", "age": 9}, {"name": "아들", "age": 24}]
        self.assertEqual(families.labels(m), "아들(9세), 아들(24세)")

    def test_digit_particle(self):
        from ourhome.korean import josa
        self.assertEqual(josa("구성원2", "이/가"), "가")
        self.assertEqual(josa("구성원1", "이/가"), "이")

    def test_broken_api_rows_do_not_crash(self):
        rows = datagokr._as_list({"item": [{"a": None, "b": 3, "c": {"x": 1}}, "쓰레기", None]})
        self.assertEqual(rows, [{"a": "", "b": "3", "c": ""}])
        self.assertEqual(datagokr._json_items('{"response":{"header":{"resultCode":0},"body":{"items":""}}}', "x"), [])
        s = aw.forecast_summary([{"fcstDate": "20261208", "fcstTime": "0900", "category": "PTY"}], "2026-12-08", 7)
        self.assertEqual(s["pty"], [])
        self.assertIsNone(aw.rain_advice({"pty": ["9"], "pop_max": 0}))

    def test_server_turns_unexpected_errors_into_korean(self):
        from mcp.server.mcpserver.exceptions import ToolError

        from ourhome import server

        def boom():
            raise KeyError("x")
        with self.assertRaises(ToolError) as e:
            server._run(boom)
        self.assertIn("공공데이터 응답을 처리하지 못했어요", str(e.exception))

    def test_ping_server_reads_mcp2_result(self):
        from types import SimpleNamespace

        from scripts import ping_server
        res = SimpleNamespace(structured_content={"items": [1], "errors": []}, content=[])
        self.assertEqual(ping_server.summarize(res)["items"], [1])


class WelfareGumiTests(unittest.TestCase):
    """2026-12-02 실제 구미시 결과에서 맞지 않던 후보."""

    def test_disability_named_service_needs_disability_in_family(self):
        svc = {"servNm": "장애인인식개선 강사양성 및 자원봉사자 교육", "trgterIndvdlNmArray": ""}
        plain = families.test_family(3)
        self.assertFalse(welfare.fits(svc, plain["members"][3], plain))
        fam4 = families.resolve(4)
        self.assertTrue(welfare.fits(svc, fam4["members"][1], fam4))

    def test_shingles_vaccine_is_for_older_people(self):
        svc = {"servNm": "구미시 예방접종(대상포진) 지원사업"}
        self.assertFalse(welfare.fits_age(svc, {"age": 38}))
        self.assertTrue(welfare.fits_age(svc, {"age": 78}))


class ScheduleLineTests(Base):
    def test_no_schedule_is_said_not_hidden(self):
        m = [{"name": "아들", "age": 9, "school": SCHOOL}]
        r = tools.check_school_meal(as_of="2026-12-08", members=m)
        self.assertIn("테스트초등학교: 오늘 NEIS에 올라온 학교 일정은 없어요.", self.texts(r, "학사일정"))


class VacationDayTests(Base):
    def test_vacation_ceremony_is_a_school_day(self):
        m = [{"name": "아들", "age": 9, "school": SCHOOL}]
        r = tools.check_school_meal(as_of="2026-12-29", members=m)
        self.assertFalse(any("급식이 없어요" in t for t in self.texts(r, "급식")))
        self.assertIn("테스트초등학교: 12월 29일 학교 일정은 방학식", self.texts(r, "학사일정"))
        r = tools.check_school_meal(as_of="2026-12-30", members=m)
        self.assertIn("테스트초등학교: 12월 30일은 겨울방학이라 급식이 없어요.", self.texts(r, "급식"))


class SchoolAuditTests(unittest.TestCase):
    def test_audit_finds_right_school_by_short_name_and_region(self):
        from scripts.check_schools import audit

        def row(a, c, n, lctn, addr):
            return {"ATPT_OFCDC_SC_CODE": a, "SD_SCHUL_CODE": c, "SCHUL_NM": n, "LCTN_SC_NM": lctn, "ORG_RDNMA": addr}
        rows = [row("R10", "1", "옥계중학교", "경상북도", "경상북도 구미시 옥계북로 51"),
                row("K10", "2", "옥계중학교", "강원특별자치도", "강원특별자치도 강릉시 옥계면 1"),
                row("I10", "3", "세종초등학교", "세종특별자치시", "세종특별자치시 한누리대로 1"),
                row("F10", "4", "광주북초등학교", "광주광역시", "광주광역시 북구 무등로 1")]
        rep = audit(rows)
        self.assertEqual(rep["counts"]["정식+지역 맞음"], 4)
        self.assertEqual(rep["counts"]["줄임말+지역 맞음"], 4)
        self.assertEqual(rep["problems"], {})

    def test_codeless_school_and_tagged_address(self):
        from ourhome import regions
        from scripts.check_schools import NameIndex, audit

        def row(a, c, n, lctn, addr):
            return {"ATPT_OFCDC_SC_CODE": a, "SD_SCHUL_CODE": c, "SCHUL_NM": n, "LCTN_SC_NM": lctn, "ORG_RDNMA": addr}
        incheon = row("E10", "7331070", "삼산중학교", "인천광역시", "인천광역시 부평구 삼산로 1")
        yangsan = row("S10", "", "삼산중학교", "경상남도", "경상남도 양산시 동면 금오2길 24")
        dosol = row("B10", "7011484", "서울도솔학교", "서울특별시", "(본교)서울특별시 도봉구 평화로15번길 9-26")
        rows = [incheon, yangsan, dosol, row("B10", "", "(가칭)서울산빛초등학교", "서울특별시", "서울특별시 송파구 위례서이로 10")]
        idx = NameIndex(rows)
        # 이름만이면 개교 전 학교가 있어도 되묻고, 양산을 알려 주면 개교 전이라고 말한다
        with self.assertRaisesRegex(regions.RegionError, "여러 곳"):
            regions.pick_school(idx.search("삼산중학교"), "삼산중학교", None)
        with self.assertRaisesRegex(regions.RegionError, "개교 전"):
            regions.pick_school(idx.search("삼산중"), "삼산중", regions.complete({"ctpv": "경상남도", "sgg": "양산시"}))
        self.assertEqual(regions.pick_school(idx.search("삼산중"), "삼산중", regions.complete({"ctpv": "인천", "sgg": "부평구"}))["code"],
                         "7331070")
        with self.assertRaisesRegex(regions.RegionError, "개교 전"):
            regions.pick_school(idx.search("서울산빛초"), "서울산빛초", None)
        self.assertEqual(regions.complete({"address": "(본교)서울특별시 도봉구"})["sgg"], "도봉구")
        rep = audit(rows)
        self.assertEqual(rep["counts"]["학교 코드 없음(개교 전, 점검 제외)"], 2)
        self.assertEqual(rep["problems"], {})

    def test_invisible_chars_and_decomposed_hangul(self):
        import unicodedata

        from ourhome import regions, server
        for a in (unicodedata.normalize("NFD", "전라북도 전주시 완산구 홍산로 111"),
                  "\ufeff전라북도 전주시 완산구", "전라북도\u200b 전주시\u00a0완산구"):
            self.assertEqual(regions.complete({"address": a})["sgg"], "전주시완산구")
        got = server._plain({"name": unicodedata.normalize("NFD", "아들"), "allergies": ["땅콩\u200b"], "age": 9})
        self.assertEqual(got, {"name": "아들", "allergies": ["땅콩"], "age": 9})


class ToolCheckScriptTests(Base):
    def test_call_sorts_outcomes_and_flags_leaked_values(self):
        from scripts import check_tools as ct
        self.assertEqual(ct._call(lambda: (_ for _ in ()).throw(ValueError("누가 드실 약인가요?")))[0], "asked")
        self.assertEqual(ct._call(lambda: {}["x"])[0], "crash")
        self.assertEqual(ct._call(lambda: {"items": [], "errors": ["x"]})[0], "partial")
        self.assertEqual(ct._bad_text({"items": [{"text": "급식: None"}, {"text": "괜찮아요"}]}), ["급식: None"])
        book = ct.Book("약")
        for name in ("판콜에이", "없는약이름"):
            how, out = ct._call(tools.check_medicine, otc_name=name, members=[ct.RX_MEMBER])
            book.note(name, how, out)
        self.assertNotIn("crash", book.counts)


class ToolCheckFindingsTests(Base):
    def test_empty_parens_in_dish_name(self):
        from ourhome.rules import allergy
        self.assertEqual(allergy.parse_neis_dishes("카레라이스(채식)() (2.)"), [{"name": "카레라이스(채식)", "codes": [2]}])

    def test_province_only_region_is_enough_for_school(self):
        from ourhome import regions
        self.assertEqual(regions.complete({"address": "부산광역시"}), {"ctpv": "부산광역시"})
        self.assertEqual(regions.complete({"ctpv": "부산", "address": "해운대구"})["sgg"], "해운대구")
        with self.assertRaisesRegex(ValueError, "사는 지역"):
            tools.check_air_weather(members=[{"name": "엄마", "age": 40}], region="부산")
        out = tools.find_family_support(members=[{"name": "엄마", "age": 40}], region="부산")
        self.assertTrue(any("시·군·구를 알려 주시면" in e for e in out["errors"]))

    def test_welfare_names_for_new_gu_and_sejong(self):
        from ourhome import regions
        self.assertIn(["인천광역시", "서구"], regions.complete({"address": "인천 검단구"})["welfare_names"])
        self.assertIn(["세종특별자치시", ""], regions.complete({"address": "세종"})["welfare_names"])

    def test_medicine_space_variant_and_fallback_description(self):
        from unittest import mock

        from ourhome.rules import medicine
        from ourhome.sources import datagokr
        self.assertIn("어린이타이레놀현탁액", medicine.search_variants("어린이 타이레놀 현탁액"))
        with mock.patch.object(datagokr, "easy_drug", return_value=[]):
            out = tools.check_medicine(otc_name="판콜에이", members=[{"name": "엄마", "age": 40}])
        desc = [i["text"] for i in out["items"] if i["topic"] == "약 설명"]
        self.assertEqual(len(desc), 1)
        self.assertIn("상자 설명서나 약사님께", desc[0])
        out = tools.check_medicine(otc_name="xyzcold", members=[{"name": "엄마", "age": 40}])
        self.assertTrue(any("한글 제품명" in i["text"] for i in out["items"]))

    def test_english_drug_name(self):
        out = tools.check_medicine(otc_name="Qwertyx Zzz", members=[{"name": "엄마", "age": 40}])
        self.assertTrue(any("한글 제품명" in i["text"] for i in out["items"]))  # 표에 없는 영어 이름
        from ourhome.rules import medicine
        self.assertEqual(medicine.korean_name("Tylenol 500"), "타이레놀")
        self.assertEqual(medicine.korean_name("Acetaminophen"), "아세트아미노펜")
        self.assertIsNone(medicine.korean_name("판콜에이"))
        medicine.EN_BRANDS["pancold"] = "판콜에이"  # 가짜 API 에 있는 약으로 끝까지 확인
        try:
            out = tools.check_medicine(otc_name="pancold", members=[{"name": "엄마", "age": 40}])
        finally:
            del medicine.EN_BRANDS["pancold"]
        texts = [i["text"] for i in out["items"]]
        self.assertTrue(any("영어 이름 ‘pancold’ → 국내 제품 ‘판콜에이" in t for t in texts))
        self.assertFalse(any("찾을 수 없는 약" in t or "찾지 못했어요" in t for t in texts))


class DrugNameIndexTests(unittest.TestCase):
    """data/drug_names.json(식약처 허가 품목 한글·영어 이름) 로 영어·섞어 쓴 이름 찾기."""

    ITEMS = (["타이레놀정500밀리그람", "Tylenol Tablet 500mg", 1], ["타이레놀8시간이알서방정", "Tylenol 8 Hour ER Tab.", 1],
             ["타이레놀콜드-에스정", "Tylenol Cold-S Tab.", 1], ["판콜에이내복액", "Pancold-A Solution", 1],
             ["판콜에스내복액", "Pancold-S Solution", 1], ["노바스크정5밀리그람", "Norvasc Tab. 5mg", 0],
             ["노바스크정10밀리그람", "Norvasc Tab. 10mg", 0], ["이지엔6프로연질캡슐", "EZN6 Pro Soft Cap.", 1],
             ["이지엔6애니연질캡슐", "EZN6 Any Soft Cap.", 1], ["무명정", "", 1],
             ["넬슨이부프로펜정", "Ibuprofen Tab. 200mg", 1], ["동광이부프로펜정", "Ibuprofen Tab. 400mg", 1])

    def setUp(self):
        from ourhome import config
        from ourhome.rules import medicine
        self.medicine, self.config, self._dir = medicine, config, config.DATA_DIR
        tmp = Path(tempfile.mkdtemp())
        (tmp / "drug_names.json").write_text(json.dumps({"items": self.ITEMS}, ensure_ascii=False), encoding="utf-8")
        config.DATA_DIR = tmp
        medicine._name_index.cache_clear()
        medicine._en_of.cache_clear()

    def tearDown(self):
        self.config.DATA_DIR = self._dir
        self.medicine._name_index.cache_clear()
        self.medicine._en_of.cache_clear()

    def test_english_names(self):
        k = self.medicine.korean_name
        self.assertEqual(k("Tylenol Tablet 500mg"), "타이레놀정500밀리그람")
        self.assertEqual(k("tylenol 500mg"), "타이레놀정500밀리그람")
        self.assertEqual(k("Tylenol cold"), "타이레놀콜드-에스정")
        self.assertEqual(k("Tylenol"), "타이레놀")
        self.assertEqual(k("Norvasc 10mg"), "노바스크정10밀리그람")
        self.assertEqual(k("EZN6"), "이지엔6")
        self.assertEqual(k("Advil"), "애드빌")  # 표에 없으면 자주 쓰는 상표 표
        self.assertIsNone(k("qwerty"))
        self.assertIsNone(k("타이레놀"))

    def test_ambiguous_english_asks_with_candidates(self):
        from ourhome import tools as t
        self.assertEqual(self.medicine.korean_name("EZN6 Soft"), "이지엔6")  # 여럿이어도 공통 상표명이 있으면 그것으로
        self.assertIsNone(self.medicine.korean_name("Ibuprofen"))  # 회사마다 이름이 달라 하나를 짚지 않는다
        self.assertEqual(self.medicine.search_variants("Ibuprofen"), [])
        self.assertEqual(self.medicine.korean_name("Ibuprofen 400mg"), "동광이부프로펜정")
        with self.assertRaisesRegex(ValueError, "여러 개예요"):
            t.check_medicine(otc_name="Ibuprofen", members=[{"name": "엄마", "age": 40}])

    def test_mixed_exact_korean_span_wins(self):
        v = self.medicine.search_variants("노바스크정5밀리그람 (Norvasc Tab. 10mg)")
        self.assertEqual(v[1], "노바스크정5밀리그람")  # 한글 제품명이 통째로 있으면 그것이 먼저

    def test_mixed_and_full_audit(self):
        from scripts import check_drugs
        self.assertIn("타이레놀", self.medicine.search_variants("Tylenol(타이레놀)"))
        rep = check_drugs.audit([list(i) for i in self.ITEMS])
        self.assertEqual(rep["problems"], {})
        self.assertEqual(rep["counts"]["한글: 그 약"], len(self.ITEMS))

    def test_live_sample_keeps_going_on_api_error(self):
        from ourhome.client import DataUnavailable
        from scripts import check_drugs
        items = [list(i) for i in self.ITEMS]
        fake = check_drugs.FakeSearch([i[0] for i in items])

        def search(q):  # 실제 API 대신: 한 품목만 서버 오류
            if q.startswith("무명정"):
                raise DataUnavailable("mfds", "System Error")
            return fake(q)
        rep = check_drugs.audit(items, search=search, only=items[:3] + [["무명정", "", 1]])
        self.assertEqual(rep["counts"]["품목"], 4)
        self.assertEqual(rep["counts"]["API 오류"], 1)
        self.assertEqual(list(rep["problems"]), ["API 오류"])



class MedicineEnglishDurTests(Base):
    """영어만·한글 영어 섞어 쓴 약 이름이 성분 중복·DUR·약사 메모까지 국내 제품명으로 이어지는지."""

    ITEMS = (["노바스크정5밀리그람(암로디핀베실산염)", "Norvasc Tab. 5mg", 0],
             ["판콜에이내복액", "Pancold-A Solution", 1], ["베포타정(베포타스틴베실산염)", "Bepota Tab.", 1],
             ["넬슨이부프로펜정", "Ibuprofen Tab. 200mg", 1], ["동광이부프로펜정", "Ibuprofen Tab. 400mg", 1])

    def setUp(self):
        super().setUp()
        from ourhome import config
        from ourhome.rules import medicine
        self.medicine, self.config, self._dir = medicine, config, config.DATA_DIR
        tmp = Path(tempfile.mkdtemp())
        (tmp / "drug_names.json").write_text(json.dumps({"items": self.ITEMS}, ensure_ascii=False), encoding="utf-8")
        (tmp / "dur_ingredients.json").write_text(json.dumps({"map": {"bepotastine": "베포타스틴"}}), encoding="utf-8")
        config.DATA_DIR = tmp
        self._clear()
        self.dur_queries: list[tuple[str, str]] = []

        def fetch(url, params):
            if "getDrugPrdtPrmsnInq" in url and "베포타" in params.get("item_name", ""):
                return json.dumps({"header": {"resultCode": "00"}, "body": {"totalCount": 1, "items": [
                    {"ITEM_SEQ": "77", "ITEM_NAME": "베포타정(베포타스틴베실산염)",
                     "ITEM_INGR_NAME": "Bepotastine Besilate"}]}}, ensure_ascii=False)
            if "DURPrdlstInfoService03" in url:
                op, q = url.rsplit("/", 1)[1], params.get("itemName") or ""
                self.dur_queries.append((op, q))
                rows = []
                if op == "getEfcyDplctInfoList03" and q in ("노바스크정5밀리그람", "판콜에이내복액"):
                    rows = [{"ITEM_NAME": q, "EFFECT_NAME": "테스트효능군"}]
                if op == "getUsjntTabooInfoList03" and q == "판콜에이내복액":
                    rows = [{"ITEM_NAME": q, "INGR_KOR_NAME": "페닐레프린", "MIXTURE_INGR_KOR_NAME": "테스트성분",
                             "MIXTURE_ITEM_NAME": "노바스크정5밀리그람(암로디핀베실산염)", "PROHBT_CONTENT": "함께 쓰지 않음"}]
                if op == "getOdsnAtentInfoList03" and q == "베포타스틴":
                    rows = [{"ITEM_NAME": "다른제품(베포타스틴)", "INGR_NAME": "베포타스틴베실산염",
                             "INGR_ENG_NAME": "Bepotastine Besilate", "PROHBT_CONTENT": "어르신 주의"}]
                return json.dumps({"header": {"resultCode": "00"}, "body": {"items": rows, "totalCount": len(rows)}},
                                  ensure_ascii=False)
            if "getDrugPrdtPrmsnInq" in url and params.get("item_name", "").replace(" ", "") == "판콜에이내복액":
                params = {**params, "item_name": "판콜에이"}
            return fake_fetch(url, params)

        # 호출마다 새 캐시: 어떤 이름으로 DUR 를 불렀는지 매번 기록하려고
        tools.CLIENT_FACTORY = lambda d: DataClient(d, mode="live", fetcher=fetch, snapshot_root=self.tmp / "snap2",
                                                    cache_root=Path(tempfile.mkdtemp()))

    def _clear(self):
        for f in (self.medicine._name_index, self.medicine._en_of, self.medicine._dur_ingredients):
            f.cache_clear()

    def tearDown(self):
        self.config.DATA_DIR = self._dir
        self._clear()
        super().tearDown()

    def _run(self, otc, rx, age=70):
        r = tools.check_medicine(otc_name=otc, member_name="할머니",
                                 members=[{"name": "할머니", "age": age, "medicines": [{"name": rx, "times": ["아침"]}]}])
        return r, [f"{i['topic']}|{i['text']}" for i in r["items"]]

    def test_english_and_mixed_names_reach_dur(self):
        for otc in ("Pancold-A Solution", "판콜에이내복액 (Pancold-A Solution)", "Pancold-A Solution 판콜에이내복액"):
            for rx in ("Norvasc 5mg", "노바스크정5밀리그람", "Norvasc 노바스크정5밀리그람"):
                with self.subTest(otc=otc, rx=rx):
                    self.dur_queries.clear()
                    r, texts = self._run(otc, rx)
                    # DUR 품목 검색은 사용자가 쓴 이름이 아니라 허가 제품명으로
                    self.assertIn(("getUsjntTabooInfoList03", "판콜에이내복액"), self.dur_queries)
                    self.assertIn(("getEfcyDplctInfoList03", "노바스크정5밀리그람"), self.dur_queries)
                    self.assertFalse([q for _, q in self.dur_queries if medicine_has_latin(q)])
                    self.assertTrue(any(t.startswith("병용금기|") for t in texts), texts)
                    self.assertTrue(any(t.startswith("효능군 중복|") and "테스트효능군" in t for t in texts), texts)
                    self.assertFalse(any("찾을 수 없는 약" in t or "찾지 못했어요" in t for t in texts), texts)
                    memo = r["pharmacist_memo"]
                    self.assertIn("노바스크정5밀리그람", memo)
                    self.assertIn("판콜에이내복액", memo)

    def test_english_ingredient_mapped_for_age_check(self):
        self.assertEqual(self.medicine.korean_ingredient("Bepotastine Besilate"), "베포타스틴")
        self.assertEqual(self.medicine.display_name("Bepotastine Besilate"), "베포타스틴")
        _, texts = self._run("Bepota Tab.", "노바스크정5밀리그람")
        self.assertTrue(any(t.startswith("노인주의|") and "베포타스틴" in t for t in texts), texts)

    def test_ambiguous_english_rx_is_asked_not_missing(self):
        _, texts = self._run("판콜에이내복액", "Ibuprofen")
        self.assertTrue(any("여러 개예요" in t for t in texts), texts)
        self.assertFalse(any("찾을 수 없는 약" in t or "찾지 못했어요" in t for t in texts), texts)

    def test_build_pairs(self):
        from scripts import build_dur_ingredients as b
        got = b.pairs_from([{"INGR_ENG_NAME": "Chlorpheniramine Maleate", "INGR_NAME": "클로르페니라민말레산염"},
                            {"INGR_ENG_NAME": "A/B", "INGR_NAME": "가"}])
        self.assertEqual(got, {"Chlorpheniramine Maleate": "클로르페니라민말레산염"})


def medicine_has_latin(text: str) -> bool:
    import re
    return bool(re.search(r"[A-Za-z]", text))


class DurIngredientDataTests(unittest.TestCase):
    """저장소의 data/dur_ingredients.json(실제 DUR 목록에서 만든 영어→한글 성분 표)."""

    def test_real_map_translates_common_ingredients(self):
        from ourhome.rules import medicine
        medicine._dur_ingredients.cache_clear()
        if not (medicine.config.DATA_DIR / "dur_ingredients.json").exists():
            self.skipTest("data/dur_ingredients.json 없음")
        self.assertGreater(len(medicine._dur_ingredients()), 400)
        for en, ko in (("Zolpidem Tartrate", "졸피뎀"), ("Bepotastine Besilate", "베포타스틴"),
                       ("Dextromethorphan Hydrobromide", "덱스트로메토르판"), ("Doxylamine Succinate", "독시라민")):
            self.assertEqual(medicine.korean_ingredient(en), ko)


class PercentDrugNameTests(Base):
    """이름에 '%'가 든 약: 식약처 서버가 System Error 를 내므로 '%' 앞까지만 보낸다(2026-12-02 실제 확인)."""

    def test_query_cut_before_percent(self):
        from ourhome.sources.datagokr import _drug_query
        self.assertEqual(_drug_query("라미실덤겔1%(테르비나핀)"), "라미실덤겔1")
        self.assertEqual(_drug_query("타이레놀정500밀리그람"), "타이레놀정500밀리그람")
        self.assertEqual(_drug_query("5%포도당키트주사"), "포도당키트주사")  # 앞 조각이 너무 짧으면 긴 조각으로
        q = _drug_query("마더스염화리소짐정90밀리그램(염화리소짐)(수출명:Mother's Lysozyme tablet 90mg)(수출용)")
        self.assertNotIn("'", q)
        self.assertTrue(q.startswith("마더스염화리소짐정90밀리그램"))

    def test_percent_name_found_and_server_error_falls_through(self):
        sent = []

        def fetch(url, params):
            if "getDrugPrdtPrmsnInq" in url:
                q = params.get("item_name", "")
                sent.append(q)
                if "%" in q or q == "라미실덤겔1":  # 실제 서버처럼 '%'는 오류, 첫 검색어도 일부러 오류
                    return json.dumps({"header": {"resultCode": "99", "resultMsg": "System Error!!"}})
                rows = [{"ITEM_SEQ": "1", "ITEM_NAME": "라미실덤겔1%(테르비나핀)", "ITEM_INGR_NAME": "Terbinafine"}]
                return json.dumps({"header": {"resultCode": "00"}, "body": {"items": [r for r in rows if q in r["ITEM_NAME"]],
                                                                         "totalCount": 1}}, ensure_ascii=False)
            return fake_fetch(url, params)

        tools.CLIENT_FACTORY = lambda d: DataClient(d, mode="live", fetcher=fetch, snapshot_root=self.tmp / "s3",
                                                    cache_root=self.tmp / "c3")
        r = tools.check_medicine(otc_name="라미실덤겔1%(테르비나핀)", members=[{"name": "엄마", "age": 40}])
        self.assertFalse(any("%" in q for q in sent), sent)
        self.assertFalse(any("찾을 수 없는 약" in it["text"] or "찾지 못했어요" in it["text"] for it in r["items"]), r)
        self.assertTrue(any("라미실덤겔" in it["text"] for it in r["items"]), r)


class CappedSearchTests(unittest.TestCase):
    """식약처 검색은 100건까지만 준다: 꽉 찬 결과에서 이름 중간에만 든 엉뚱한 약을 고르지 않는다."""

    def test_full_result_contains_only_is_rejected(self):
        from ourhome.rules import medicine
        rows = [{"ITEM_NAME": f"가네리드정{i}"} for i in range(100)]
        self.assertIsNone(medicine.best_match(rows, "리드"))
        self.assertEqual(medicine.best_match(rows[:5], "리드")["ITEM_NAME"], "가네리드정0")  # 덜 찼으면 예전처럼
        rows[50] = {"ITEM_NAME": "리드플루연질캡슐"}
        self.assertEqual(medicine.best_match(rows, "리드")["ITEM_NAME"], "리드플루연질캡슐")

    def test_exact_full_name_beats_same_normalized(self):
        from ourhome.rules import medicine
        rows = [{"ITEM_NAME": "제일주사(1:100,000)(수출용)"}, {"ITEM_NAME": "제일주사(1:80,000)(수출용)"}]
        self.assertEqual(medicine.best_match(rows, "제일주사(1:80,000)(수출용)")["ITEM_NAME"], "제일주사(1:80,000)(수출용)")


class RegionSpellingAuditTests(unittest.TestCase):
    """256개 시·군·구를 여러 모양으로 적어도 그 한 곳으로 가고, 엉뚱한 곳으로 가지 않는다."""

    def test_all_regions_all_spellings(self):
        from scripts import check_regions
        rep = check_regions.audit()
        self.assertEqual(rep["problems"], {})
        self.assertEqual(rep["counts"]["정식: 맞음"], 256)


class WelfareHouseholdWordsTests(Base):
    """'한부모가정'·'장애아동'·'기초수급'처럼 사람들이 쓰는 말도 대상 특성으로 알아듣고, 임신이면 임신·출산도 찾는다."""

    def test_words_map_to_target_codes(self):
        from ourhome.rules import welfare
        cases = {"한부모가정": "060", "조손가정": "060", "장애아동": "040", "기초수급": "050", "차상위계층": "050",
                 "다문화가정": "010", "북한이탈주민": "010", "국가유공자": "030", "다자녀가구": "020"}
        for word, code in cases.items():
            self.assertEqual(welfare.target_code({"household": [word]}, {}), code, word)
        self.assertIsNone(welfare.target_code({"household": ["맞벌이"]}, {}))

    def test_pregnant_also_searches_pregnancy_code(self):
        from ourhome.rules import welfare
        self.assertEqual(welfare.life_codes({"age": 32, "household": ["임신 중"]}), ["004", "007"])  # 청년 + 임신·출산
        sent = []

        def fetch(url, params):
            if "NationalWelfarelistV001" in url:
                sent.append(params.get("lifeArray"))
            return fake_fetch(url, params)
        tools.CLIENT_FACTORY = lambda d: DataClient(d, mode="live", fetcher=fetch, snapshot_root=self.tmp / "s4",
                                                    cache_root=self.tmp / "c4")
        tools.find_family_support(members=[{"name": "엄마", "age": 32, "household": ["임신"]}], region="서울 종로구")
        self.assertEqual(sorted(sent), ["004", "007"])  # 동시에 불러서 순서는 상관없음

    def test_slow_welfare_answers_within_budget(self):
        """복지 API 가 느려도 상한 안에 답하고, 못 받은 것은 '늦어 뺐다'고 알린다(2026-12-03 배포 127초)."""
        import time as _t

        def slow(url, params):
            if "welfare" in url.lower() or "Welfare" in url:
                _t.sleep(3)
            return fake_fetch(url, params)
        tools.CLIENT_FACTORY = lambda d: DataClient(d, mode="live", fetcher=slow, snapshot_root=self.tmp / "s5",
                                                    cache_root=self.tmp / "c5")
        old = tools.TOOL_BUDGET
        tools.TOOL_BUDGET = 1.0
        try:
            t0 = _t.monotonic()
            r = tools.find_family_support(family_id=3)
            self.assertLess(_t.monotonic() - t0, 2.5)
        finally:
            tools.TOOL_BUDGET = old
        self.assertTrue(any("늦어" in e for e in r["errors"]), r["errors"])

    def test_budget_does_not_change_fast_answers(self):
        tools.CLIENT_FACTORY = lambda d: DataClient(d, mode="live", fetcher=fake_fetch, snapshot_root=self.tmp / "s6",
                                                    cache_root=self.tmp / "c6a")
        fast = tools.find_family_support(family_id=3)
        old = tools.TOOL_BUDGET
        tools.TOOL_BUDGET = 0
        tools.CLIENT_FACTORY = lambda d: DataClient(d, mode="live", fetcher=fake_fetch, snapshot_root=self.tmp / "s6",
                                                    cache_root=self.tmp / "c6b")
        try:
            plain = tools.find_family_support(family_id=3)
        finally:
            tools.TOOL_BUDGET = old
        self.assertEqual(fast["items"], plain["items"])
        self.assertEqual(fast["errors"], plain["errors"])

    def test_many_ages_and_words_never_crash(self):
        from scripts.check_tools import HOUSEHOLD_WORDS
        for word in HOUSEHOLD_WORDS:
            for age in (0, 5, 6, 12, 13, 18, 19, 34, 35, 64, 65, 120):
                r = tools.find_family_support(members=[{"name": "가족", "age": age, "household": [word]}],
                                              region="서울 종로구")
                self.assertIn("items", r)


class ReleaseReviewTests(Base):
    """2026-12-06 릴리즈 전 검수에서 나온 문제들."""

    def _patch_dur(self, fn):
        orig = tools.datagokr.dur
        tools.datagokr.dur = fn
        self.addCleanup(setattr, tools.datagokr, "dur", orig)

    def test_allergy_phrases_are_understood(self):
        for words, want in ((["땅콩, 우유"], ["땅콩", "우유"]), (["심한 땅콩 알레르기"], ["땅콩"]),
                            (["계란 흰자"], ["난류"]), (["달걀(흰자)"], ["난류"]), (["땅콩과 호두"], ["땅콩", "호두"]),
                            (["밀(글루텐)"], ["밀"]), (["메밀국수"], ["메밀"]), (["땅콩류"], ["땅콩"])):
            self.assertEqual(allergy.split_known(words), (want, []), words)
        self.assertEqual(allergy.split_known(["키위"]), ([], ["키위"]))
        self.assertEqual(allergy.split_known(["사과 알레르기"]), ([], ["사과"]))  # '과'를 조사로 잘라 '사'로 읽지 않음
        self.assertEqual(allergy.split_known(["땅콩과 키위"]), (["땅콩"], ["키위"]))

    def test_pasted_menu_does_not_say_none(self):
        m = [{"name": "딸", "age": 5, "allergies": ["달걀"], "school": {"type": "daycare"}}]
        r = tools.check_school_meal(as_of="2026-12-08", members=m, pasted_menu="오므라이스, 미역국, 사과")
        self.assertTrue(any("오므라이스" in t for t in self.texts(r, level="위험")))
        clear = self.texts(r, level="참고")
        self.assertTrue(clear and all("해당 없음" not in t and "선생님께 확인" in t for t in clear))

    def test_unchecked_meal_for_allergic_child_is_todo(self):
        m = [{"name": "딸", "age": 5, "allergies": ["달걀"], "school": {"type": "daycare"}}]
        r = tools.check_school_meal(as_of="2026-12-08", members=m)
        self.assertTrue(self.texts(r, "급식", level="할 일"))
        m[0]["allergies"] = []
        r = tools.check_school_meal(as_of="2026-12-08", members=m)
        self.assertFalse(self.texts(r, "급식", level="할 일"))

    def test_none_words_do_not_make_items(self):
        m = [{"name": "할머니", "age": 75, "allergies": ["없음"], "medicines": [{"name": "없음"}]}]
        fam = families.resolve(None, m)
        self.assertEqual((fam["members"][0]["allergies"], fam["members"][0]["medicines"]), ([], []))
        self.assertEqual(families.resolve(None, [{"name": "딸", "age": "9개월"}])["members"][0]["age"], 0)

    def test_profile_edit_keeps_school_and_medicines(self):
        fam = families.resolve(3, [{"name": "아들", "allergies": ["땅콩", "우유"]}])
        son = next(m for m in fam["members"] if m["name"] == "아들")
        self.assertEqual(son["school"]["code"], "7091418")
        self.assertEqual(son["allergies"], ["땅콩", "우유"])
        self.assertEqual(len(next(m for m in fam["members"] if m["name"] == "할머니")["medicines"]), 5)
        self.assertEqual(families.resolve("테스트 가족 3")["name"], families.resolve(3)["name"])

    def test_same_region_keeps_fixture_station(self):
        for reg in ({"address": "서울 강남구"}, "서울", {"ctpv": "서울특별시", "sgg": "강남구"}):
            self.assertEqual(families.resolve(3, None, reg)["region"].get("station"), "강남구", reg)
        self.assertIsNone(families.resolve(3, None, "부산 해운대구")["region"].get("station"))

    def test_same_title_members_by_age(self):
        fam = families.resolve(None, [{"name": "아들", "age": 9}, {"name": "아들", "age": 24}])
        self.assertEqual(families.find_member(fam, "아들(9세)")[0]["age"], 9)
        self.assertEqual(families.find_member(fam, "24살 아들")[0]["age"], 24)

    def test_age_rule(self):
        self.assertTrue(medicine.age_rule_applies("12세 미만", 9))
        self.assertFalse(medicine.age_rule_applies("12세 미만", 17))
        self.assertIsNone(medicine.age_rule_applies("", 9))
        self.assertIsNone(medicine.age_rule_applies("6개월 미만", 0))
        self.assertTrue(medicine.age_rule_applies("6개월 이상 12세 미만", 9))
        self.assertEqual(medicine.age_rule_text({"PROHBT_CONTENT": "만 12세 미만 소아에게 투여하지 말 것"}), "12세미만")

    def test_age_taboo_checks_age_and_product(self):
        row = {"INGR_NAME": "슈도에페드린", "PROHBT_CONTENT": "12세 미만 소아에는 투여하지 말 것"}

        def dur(client, kind, item, rows=100):
            return [row] if kind == "특정연령대금기" else []
        self._patch_dur(dur)
        kid = tools.check_medicine("판콜에이", "아들", members=[{"name": "아들", "age": 9}], as_of="2026-12-08")
        self.assertTrue(self.texts(kid, "특정연령대금기", level="위험"))
        teen = tools.check_medicine("판콜에이", "아들", members=[{"name": "아들", "age": 17}], as_of="2026-12-08")
        self.assertFalse(self.texts(teen, "특정연령대금기"))
        # 같은 성분의 다른 제품 기준이면 '위험'이라고 단정하지 않는다
        self._patch_dur(lambda client, kind, item, rows=100: [])
        orig = tools._dur_by_ingredient
        tools._dur_by_ingredient = lambda client, kind, ing: [row] if kind == "특정연령대금기" else []
        self.addCleanup(setattr, tools, "_dur_by_ingredient", orig)
        other = tools.check_medicine("판콜에이", "아들", members=[{"name": "아들", "age": 9}], as_of="2026-12-08")
        self.assertFalse(self.texts(other, "특정연령대금기", level="위험"))
        self.assertTrue(self.texts(other, "특정연령대금기", level="할 일"))

    def test_dur_failure_does_not_say_nothing_found(self):
        def dur(*a, **k):
            raise DataUnavailable("DUR", "응답 없음")
        self._patch_dur(dur)
        r = tools.check_medicine("판콜에이", "할머니", family_id=3, as_of="2026-12-08")
        texts = self.texts(r, "병용 확인")
        self.assertTrue(texts and all("없었어요" not in t for t in texts))
        self.assertTrue(self.texts(r, "병용 확인", level="할 일"))
        self.assertIn("끝나지 않았습니다", r["pharmacist_memo"])

    def test_empty_mixture_name_is_not_a_match(self):
        self._patch_dur(lambda client, kind, item, rows=100: [{"MIXTURE_ITEM_NAME": "", "INGR_KOR_NAME": "가",
                                                               "MIXTURE_INGR_KOR_NAME": ""}] if kind == "병용금기" else [])
        r = tools.check_medicine("판콜에이", "할머니", family_id=3, as_of="2026-12-08")
        self.assertFalse(self.texts(r, "병용금기"))

    def test_checked_product_is_named(self):
        r = tools.check_medicine("울트라셋", "엄마", members=[{"name": "엄마", "age": 40}], as_of="2026-12-08")
        self.assertTrue(any("울트라셋이알서방정" in t for t in self.texts(r, "약 이름")))
        # 같은 이름으로 시작하는 제품의 성분이 다르면 어떤 제품으로 봤는지 밝히고 전체 이름을 묻는다
        rows = [{"ITEM_NAME": "타이레놀정500밀리그람", "ITEM_INGR_NAME": "Acetaminophen"},
                {"ITEM_NAME": "타이레놀콜드에스정", "ITEM_INGR_NAME": "Acetaminophen/Chlorpheniramine Maleate"}]
        self.assertEqual(tools._same_brand_others(rows, "타이레놀", rows[0]), ["타이레놀콜드에스정"])

    def test_dates(self):
        self.assertEqual(tools.config.parse_date("2026-12-08T07:00:00"), "2026-12-08")
        self.assertEqual(tools.config.parse_date("오늘"), "2026-12-08")
        self.assertEqual(tools.config.parse_date("내일"), "2026-12-09")
        self.assertEqual(tools.config.parse_date("12월 9일"), "2026-12-09")
        with self.assertRaises(ValueError):
            tools.config.parse_date("다음주")

    def test_tomorrow_forecast_area_for_merged_province(self):
        self.assertEqual(aw.forecast_areas("전남광주통합특별시"), ["광주", "전남"])

    def test_seoul_zone_warning(self):
        gangnam = regions.complete({"address": "서울 강남구"})["warn_area"]
        mapo = regions.complete({"address": "서울 마포구"})["warn_area"]
        for text in ("o 호우주의보 : 서울(동남권, 서남권), 경기도(광명)", "o 호우주의보 : 서울동남권, 서울서남권"):
            self.assertTrue(aw.parse_warnings(text, gangnam), text)
            self.assertFalse(aw.parse_warnings(text, mapo), text)
        self.assertTrue(aw.parse_warnings("o 한파주의보 : 서울", mapo))

    def test_dry_warning_is_note(self):
        w = aw.parse_warnings("o 건조주의보 : 서울", "서울")
        self.assertEqual(w[0]["kind"], "건조")
        self.assertIn("건조", aw.MILD_WARNINGS)
        self.assertNotIn("기상 정보를 확인해 주세요", w[0]["advice"])


class FinalCheckTests(Base):
    """2026-12-06 릴리즈 직전 최종 점검."""

    def test_family_words_in_member_name(self):
        fam = families.resolve(3)
        self.assertEqual(len(families.find_member(fam, "가족")), len(fam["members"]))
        self.assertEqual([m["name"] for m in families.find_member(fam, "아들·딸")], ["아들", "딸"])

    def test_meal_text_names_the_day(self):
        r = tools.check_school_meal("2026-12-09", 3, member_name="아들")
        texts = self.texts(r)
        self.assertFalse(any("오늘" in t for t in texts), texts)
        r = tools.check_school_meal("2026-12-08", 3, member_name="아들")
        self.assertTrue(any("오늘 급식" in t for t in self.texts(r, level="위험")))

    def test_same_brand_needs_form_after_name(self):
        rows = [{"ITEM_NAME": "판콜에이내복액", "ITEM_INGR_NAME": "Acetaminophen"},
                {"ITEM_NAME": "판콜에이치건조시럽", "ITEM_INGR_NAME": "Ibuprofen"}]
        self.assertEqual(tools._same_brand_others(rows, "판콜에이", rows[0]), [])

    def test_unknown_prescription_is_todo(self):
        m = [{"name": "할머니", "age": 70, "medicines": [{"name": "혈압약"}]}]
        r = tools.check_medicine(members=m, as_of="2026-12-08")
        self.assertFalse(self.texts(r, level="위험"))
        self.assertTrue(self.texts(r, "복용 약 확인", level="할 일"))

    def test_unknown_prescription_in_memo_and_no_duplicate(self):
        m = [{"name": "할머니", "age": 70, "medicines": [{"name": "혈압약"}]}]
        r = tools.check_medicine(members=m, otc_name="판콜에이", member_name="할머니", as_of="2026-12-08")
        memo = r["pharmacist_memo"]
        self.assertIn("혈압약(제품 이름 확인 필요)", memo)
        self.assertNotIn("등록된 복용 약은 없습니다", memo)
        self.assertIn("확인이 끝나지 않았습니다", memo)
        self.assertEqual(len(self.texts(r, "복용 약 확인", level="할 일")), 1)
        self.assertFalse(any("확인이 끝나지 않았어요" in t for t in self.texts(r, "병용 확인")))
        self.assertFalse(any("없었어요" in t for t in self.texts(r)))
