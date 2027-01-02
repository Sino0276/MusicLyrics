"""검색에 쓸 제목과 가수 이름 정리"""
import unittest

from src.lyrics.normalizer import normalize_artist, normalize_title


class NormalizeTest(unittest.TestCase):
    def test_featuring_with_inner_parentheses(self):
        """플로는 피처링 가수의 한글 이름을 괄호로 덧붙임. 안쪽 괄호까지만 지워 제목에 ')가 남았음"""
        for title, expected in (
                ("Be Natural (feat. SR14B 'TAEYONG (태용)')", "Be Natural"),
                ("Song (feat. A (가) & B (나)) (Remix)", "Song (Remix)"),
                ("Song (Feat. A)", "Song"),
                ("Song (feat. A (가)", "Song")):   # 닫는 괄호가 빠진 제목
            with self.subTest(title):
                self.assertEqual(normalize_title(title), expected)

    def test_artist_with_other_name(self):
        """플로의 가수 이름은 로마자와 한글을 함께 적음"""
        for artist, expected in (("TWICE (트와이스)", "TWICE"), ("세븐틴 (SEVENTEEN)", "세븐틴")):
            with self.subTest(artist):
                self.assertEqual(normalize_artist(artist), expected)

    def test_artist_name_is_not_cut(self):
        """이름에 들어 있는 ft나 x를 피처링과 협업 표시로 보고 잘랐음 (Daft Punk → Da, X JAPAN → 빈 이름)"""
        for name in ("Daft Punk", "X JAPAN", "X Ambassadors", "Soft Cell", "Craft Spells", "With Confidence",
                     "Lil Nas X", "&TEAM", "feat. 지코"):
            with self.subTest(name):
                self.assertEqual(normalize_artist(name), name)

    def test_other_singers_are_removed(self):
        for artist, expected in (
                ("Taylor Swift & Ed Sheeran", "Taylor Swift"), ("Taylor Swift feat. Ed Sheeran", "Taylor Swift"),
                ("Lil Nas X & Jack Harlow", "Lil Nas X"), ("아이유 (feat. 지코)", "아이유"), ("아이유feat. 지코", "아이유"),
                ("A x B", "A"), ("A; B", "A"), ("A ft. B", "A"), ("A with B", "A"), ("김경호 및 백청강", "김경호")):
            with self.subTest(artist):
                self.assertEqual(normalize_artist(artist), expected)


if __name__ == "__main__":
    unittest.main()
