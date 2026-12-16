"""11.25. 독립 채점 지적 반영 — '산불은 시연만 있고 정답셋이 없음', '새 재난 추가 시간·비용 미제시'

- 산불(사회재난) 정답셋 12건: 선포 전후(생활안정지원은 선포 뒤만), 세입자·반파 단가, 경북 신고 기한 연장(보도 기준, 경남 미적용),
  소상공인 1,000만(보도 기준), 농업 선포 전후, 특별법 피해구제(시행령 전·후)
- 새 재난(힌남노) 추가: 운영자 입력 7칸, 승인 직후 주민 판정
"""
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))


class FireGolden(unittest.TestCase):
    def test_all_pass(self):
        import accuracy
        r = accuracy.run(ROOT / "tests" / "golden" / "scenarios_2025_fire.json")
        self.assertEqual((r["scenarios"], r["scenario_pass"]), (12, 12), [x for x in r["rows"] if not x["ok"]])


class NewEventTime(unittest.TestCase):
    def test_measure(self):
        import new_event_time
        r = new_event_time.run()
        self.assertTrue(r["in_zone"])
        self.assertEqual(r["newly"], ["포항시 전역", "경주시 전역"])
        self.assertLessEqual(r["inputs"], 9)
        self.assertGreater(r["n_ok"], 0)


if __name__ == "__main__":
    unittest.main()
