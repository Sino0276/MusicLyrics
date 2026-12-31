"""재생 위치에 맞는 가사 찾기"""
import unittest

from src.lyrics.lrc_parser import LrcLine
from src.sync.engine import SyncEngine


class SyncedTest(unittest.TestCase):
    def test_line_and_offset(self):
        engine = SyncEngine()
        engine.load_lrc([LrcLine(1000, "a"), LrcLine(3000, "b")])
        for position, offset, expected in [(0.5, 0, -1), (1, 0, 0), (2.9, 0, 0), (3, 0, 1), (3, 500, 0), (2.5, -500, 1)]:
            with self.subTest(position=position, offset=offset):
                engine.set_offset(offset)
                state = engine.get_state(position, 200)
                self.assertEqual((state.line_index, state.progress), (expected, None))


    def test_offset_at(self):
        """누른 줄이 지금 시작하게 하는 오프셋. 0.1초 단위로 내려, 맞춘 직후 그 줄이 현재 줄이 됨"""
        engine = SyncEngine()
        engine.load_lrc([LrcLine(1000, "a"), LrcLine(3000, "b")])
        for line, position, expected in [(1, 3, 0), (1, 5.27, 2200), (1, 0.55, -2500), (0, 0, -1000)]:
            with self.subTest(line=line, position=position):
                offset = engine.offset_at(line, position)
                self.assertEqual(offset, expected)
                engine.set_offset(offset)
                self.assertEqual(engine.get_state(position).line_index, line)


class PlainTest(unittest.TestCase):
    def setUp(self):
        self.engine = SyncEngine()
        self.engine.load_plain("a\n\nb\nc\nd\ne")

    def test_follows_song_length(self):
        """싱크 없는 가사가 첫 부분에 멈춰 있던 문제"""
        states = [self.engine.get_state(position, 200) for position in range(0, 201, 5)]
        progress = [state.progress for state in states]
        self.assertEqual(progress, sorted(progress))
        self.assertEqual((progress[0], progress[-1]), (0, 1))
        self.assertEqual((states[0].current, states[20].current, states[-1].current), ("a", "c", "e"))
        self.assertEqual(self.engine.get_state(999, 200).progress, 1)

    def test_unknown_length(self):
        state = self.engine.get_state(100)
        self.assertEqual((state.current, state.progress), ("a", None))


if __name__ == "__main__":
    unittest.main()
