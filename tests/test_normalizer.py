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


if __name__ == "__main__":
    unittest.main()
