import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from matching import detect_name, find_matches  # noqa: E402
from utils import plan_parts  # noqa: E402

CANDS = {
    1: ["Solo Leveling", "Yolg'iz daraja", "Sololeveling"],
    2: ["Tower of God", "Xudo minorasi"],
    3: ["Tower of Dragons"],
}


class MatchingTests(unittest.TestCase):
    def test_exact(self):
        self.assertEqual(find_matches(detect_name("Solo_Leveling_Chapter_45.pdf"), CANDS), [1])

    def test_uzbek_name_and_noise(self):
        self.assertEqual(find_matches(detect_name("[UZ] Xudo minorasi 33-bob.pdf"), CANDS), [2])

    def test_fuzzy_spacing(self):
        self.assertEqual(find_matches(detect_name("SoloLeveling_ch12.pdf"), CANDS), [1])

    def test_no_match_and_empty(self):
        self.assertEqual(find_matches(detect_name("random_series_10.pdf"), CANDS), [])
        self.assertEqual(find_matches(detect_name("ch5.pdf"), CANDS), [])

    def test_ambiguous_returns_several(self):
        self.assertGreater(len(find_matches("tower", CANDS)), 1)


class PartsTests(unittest.TestCase):
    def test_single_part(self):
        self.assertEqual(plan_parts([1000] * 5, 10**9), [(1, 5)])

    def test_split_covers_all_pages_in_order(self):
        sizes = [10] * 25
        parts = plan_parts(sizes, 100, overhead=1.0)
        self.assertEqual(parts[0][0], 1)
        self.assertEqual(parts[-1][1], 25)
        for (a, b), (c, d) in zip(parts, parts[1:]):
            self.assertEqual(c, b + 1)
        for a, b in parts:
            self.assertLessEqual(sum(sizes[a - 1:b]), 100)

    def test_oversized_page_gets_own_part(self):
        parts = plan_parts([10, 500, 10], 100, overhead=1.0)
        self.assertEqual(parts, [(1, 1), (2, 2), (3, 3)])


if __name__ == "__main__":
    unittest.main()
