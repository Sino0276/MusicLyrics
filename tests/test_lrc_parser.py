"""LRC 시각 형식 읽기"""
import unittest

from src.lyrics.lrc_parser import parse_lrc, sync_quality


def parsed(text: str) -> list[tuple[int, str]]:
    return [(line.time_ms, line.text) for line in parse_lrc(text)]


class ParseLrcTest(unittest.TestCase):
    def test_timestamp_formats(self):
        """소스마다 다른 시각 표기를 모두 읽음"""
        for text, expected in {
            "[01:02.34]a": 62340,
            "[01:02.345]a": 62345,
            "[01:02.3]a": 62300,
            "[01:02:34]a": 62340,   # NetEase 일부 곡
            "[01:02]a": 62000,
            "[1:02.34]a": 62340,
            "[100:00.00]a": 6000000,
            "  [01:02.34] a ": 62340,
            "\ufeff[01:02.34]a": 62340,
        }.items():
            with self.subTest(text):
                self.assertEqual(parsed(text), [(expected, "a")])

    def test_repeated_line(self):
        """한 줄에 시각이 여러 개면 시각마다 나눠 시간순으로 정렬"""
        self.assertEqual(parsed("[00:10.00][00:40.00]후렴\n[00:20.00]절"),
                         [(10000, "후렴"), (20000, "절"), (40000, "후렴")])

    def test_ignores_lines_without_time(self):
        self.assertEqual(parsed("[ti:제목]\n[offset:0]\n그냥 글\n[00:01.00]a"), [(1000, "a")])

    def test_keeps_blank_lines(self):
        """간주를 나타내는 빈 줄은 유지"""
        self.assertEqual(parsed("[00:01.00]\n[00:02.00]a"), [(1000, ""), (2000, "a")])

    def test_sync_quality(self):
        for text, expected in {
            "[00:01.00]a\n[00:02.00]b": 2,
            "[00:01.00]a\n[00:02:00]b\n[00:03:00]c": 1,
            "[00:01]a": 1,
            "[00:01.00]": 0,
            "a": 0,
            "": 0,
        }.items():
            with self.subTest(text):
                self.assertEqual(sync_quality(text), expected)


if __name__ == "__main__":
    unittest.main()
