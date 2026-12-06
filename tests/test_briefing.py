"""아침 알림(ourhome.briefing): 시각 읽기, 설정 저장, 에이전트 응답 꺼내기, 알림 화면."""
import datetime as dt
import os
import tempfile
import unittest
from pathlib import Path

from ourhome import briefing, config


class BriefingTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self._orig = config.CACHE_DIR
        config.CACHE_DIR = Path(self.tmp.name)

    def tearDown(self):
        config.CACHE_DIR = self._orig
        self.tmp.cleanup()

    def test_parse_time(self):
        for text, want in (("7시", "07:00"), ("6시 반", "06:30"), ("06:30", "06:30"), ("오전 6시 40분", "06:40"),
                           ("7", "07:00"), ("오후 9시", "21:00")):
            self.assertEqual(briefing.parse_time(text), want, text)
        with self.assertRaises(ValueError):
            briefing.parse_time("내일")

    def test_set_schedule_and_next_run(self):
        st = briefing.set_schedule("6시 반", "테스트 가족 1, 오늘 우리 집 챙길 거 뭐야?")
        self.assertEqual((st["time"], st["enabled"]), ("06:30", True))
        self.assertEqual(briefing.load()["question"], "테스트 가족 1, 오늘 우리 집 챙길 거 뭐야?")
        self.assertFalse(briefing.set_schedule(enabled=False)["enabled"])
        now = dt.datetime(2026, 12, 7, 7, 30, tzinfo=config.KST)
        self.assertEqual(briefing.next_run("07:00", now), dt.datetime(2026, 12, 8, 7, 0, tzinfo=config.KST))
        self.assertEqual(briefing.next_run("08:00", now), dt.datetime(2026, 12, 7, 8, 0, tzinfo=config.KST))

    def test_extract_text_documented_shape(self):
        payload = {"outputs": [{"outputs": [{"results": {"message": {"text": "오늘 챙길 것"}}}]}]}
        self.assertEqual(briefing.extract_text(payload), "오늘 챙길 것")
        with self.assertRaises(ValueError):
            briefing.extract_text({"outputs": []})

    def test_run_now_records_answer_and_failure(self):
        ok = briefing.run_now(caller=lambda q: f"**답** {q}\n- 우산 챙기기")
        self.assertTrue(ok["ok"])
        def boom(q):
            raise TimeoutError
        bad = briefing.run_now(caller=boom)
        self.assertFalse(bad["ok"])
        hist = briefing.load()["history"]
        self.assertEqual(len(hist), 2)
        page = briefing.page_html()
        self.assertIn("받지 못했어요", page)  # 최근 것(실패)이 맨 위에 정직하게
        self.assertIn("<b>답</b>", page)
        self.assertIn("<li", page)

    def test_page_escapes_html(self):
        briefing.run_now(caller=lambda q: "<script>alert(1)</script>")
        self.assertNotIn("<script>", briefing.page_html())

    def test_call_agent_needs_settings(self):
        old = {k: os.environ.pop(k, None) for k in ("OURHOME_AGENT_URL", "OURHOME_AGENT_KEY")}
        try:
            with self.assertRaises(RuntimeError):
                briefing.call_agent("q")
        finally:
            for k, v in old.items():
                if v is not None:
                    os.environ[k] = v


if __name__ == "__main__":
    unittest.main()
