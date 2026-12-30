"""영상 제목에서 곡명 추정 — 실제로 재생했던 제목 모음"""
import unittest

from src.lyrics.matching import Candidate, GuessMatcher, TrackMatcher
from src.media.base import TrackInfo

# (재생 정보의 가수, 제목, 추정에 들어 있어야 하는 (원곡 가수, 곡명))
TITLES = [
    ("isegye idol", "이세계아이돌(ISEGYE IDOL) 'NAMELESS' Official Performance MV", ("이세계아이돌", "NAMELESS")),
    ("isegye idol", "ISEGYE IDOL (이세계아이돌) ‘Smile for you’ Special Clip", ("", "Smile for you")),
    ("스텔라이브 StelLive Official", "StelLive  | ' Tell Your World (livetune) ' Cover", ("", "Tell Your World")),
    ("스텔라이브 StelLive Official", "스텔라이브 (StelLive) | TWINKLE", ("", "TWINKLE")),
    ("can't be blue 캔트비블루", "can't be blue 'Take It Anymore'  (Official Video)", ("can't be blue", "Take It Anymore")),
    ("chogakusei", "【超学生】酔いどれ知らず @歌ってみた", ("", "酔いどれ知らず")),
    ("ado", "【Ado】Overdose 歌いました", ("", "Overdose")),
    ("비챤 VIichan", "유령도쿄／Cover ✦", ("", "유령도쿄")),
    ("토키노 메리 Tokino Mary", "「appetite」『명조: 워더링 웨이브 / 안나 OST』 / 토키노 메리 (Tokino Mary) cover",
     ("안나 OST", "appetite")),
    ("리쵸파", "Lilpa '푸름과 여름/青と夏' - Mrs.GREEN APPLE Cover Lyrics (릴파 푸름과 여름 커버 가사)",
     ("Mrs.GREEN APPLE", "青と夏")),
    ("이오몽", "[ 이오몽 x 앵보 - 만찬가 晩餐歌 Duet Cover ]", ("이오몽 x 앵보", "晩餐歌")),
    ("오덕게이머", "우르릉 쾅쾅쾅 아이네 Cover | 가사/Lyrics", ("", "우르릉 쾅쾅쾅")),
    ("hanon", "プロポーズ - なとり／hanon (cover)", ("なとり", "プロポーズ")),
    ("다즈비", "死神 (米津玄師) Acoustic Arrange ver.／ダズビー COVER", ("米津玄師", "死神")),
    ("宵-yoi", "ラプンツェル(n-buna) ／ 宵-yoi cover", ("n-buna", "ラプンツェル")),
    ("고세구", "엄정화 - Ending Credit｜Cover by 고세구", ("엄정화", "Ending Credit")),
    ("어오세 저장소", "하나코 나나 - 베텔기우스 ( ベテルギウス ) Live cover. [가사/해석]", ("하나코 나나", "베텔기우스")),
    ("텐코 시부키", "혁명도중 [革命道中 / アイナ・ジ・エンド] / 텐코 시부키 (Tenko Shibuki) COVER",
     ("アイナ・ジ・エンド", "革命道中")),
    ("클론", "꿍따리 샤바라 (Kung Ddari Sha Bah Rah)", ("", "꿍따리 샤바라")),
    ("raon", "LOVIN'♡RABBIT", ("", "LOVIN'♡RABBIT")),
    ("애쉬그레이", "Hello Mr. my yesterday (From 애니메이션 \"명탐정 코난\" 10기)", ("", "Hello Mr. my yesterday")),
]


def guesses(artist: str, title: str) -> list[tuple[str, str]]:
    return [(g.artist, g.title) for g in TrackMatcher(TrackInfo(title, artist)).guesses]


class SongGuessTest(unittest.TestCase):
    def test_titles(self):
        for artist, title, expected in TITLES:
            with self.subTest(title):
                found = guesses(artist, title)
                self.assertIn(expected, found)
                self.assertLessEqual(len(found), 3)

    def test_nothing_to_guess(self):
        for title in ("", "【cover】", "StelLive", "#shorts"):
            with self.subTest(title):
                self.assertEqual(guesses("StelLive", title), [])

    def test_order_is_unknown(self):
        """가수 이름을 곡명으로 착각할 수 있으면 표시해 제목만으로 찾지 않게 함"""
        found = TrackMatcher(TrackInfo("10cm - 폰서트", "웅키")).guesses
        self.assertEqual({g.title: g.is_title for g in found}, {"10cm": False, "폰서트": False})

    def test_match_name_buried_in_title(self):
        """홍보 문구에 묻힌 곡명도 후보와 비교. 가수만 같은 다른 곡은 거절"""
        track = TrackInfo("이세계아이돌(ISEGYE IDOL) 'NAMELESS' Official Performance MV", "isegye idol", duration=190)
        for name, singer, accepted in [("NAMELESS", "ISEGYE IDOL", True), ("KIDDING", "ISEGYE IDOL", False),
                                       ("Nameless", "Eminem", False)]:
            with self.subTest(name, singer=singer):
                self.assertEqual(TrackMatcher(track).accepts(Candidate([name], [singer], 260)), accepted)


    def test_short_guess_needs_evidence(self):
        """흔한 곡명만 같은 다른 노래는 거절하고, 가수나 길이로 확인되거나 특징적인 제목이면 채택"""
        for artist, title, duration, name, singer, length, accepted in [
            ("아오쿠모 린", "OVERDOSE (なとり) / 아오쿠모 린 cover", 201, "Overdose", "Sasha Lopez", 193, False),
            ("아오쿠모 린", "OVERDOSE (なとり) / 아오쿠모 린 cover", 201, "Overdose", "なとり", 194, True),
            ("isegye idol", "이세계아이돌(ISEGYE IDOL) '화이트 (WHITE)' Special Clip", 0, "화이트", "폴킴", 236, False),
            ("isegye idol", "이세계아이돌(ISEGYE IDOL) '화이트 (WHITE)' Special Clip", 214, "화이트", "HAHA", 215, False),
            ("유즈하 리코", "Error [ niki ] / 유즈하 리코 cover", 238, "Error", "The Warning", 237, False),
            ("꽃감이", "【 꽃감이 】 - 『 숨바꼭질 ( Hide-and-seek ) 』 (cover)", 195, "숨바꼭질", "APRIL", 200, False),
            ("꽃감이", "【 꽃감이 】 - 『 숨바꼭질 ( Hide-and-seek ) 』 (cover)", 0, "숨바꼭질", "T-ara", 226, False),
            ("raon", "🚬酔いどれ知らず (취한 줄을 모르고)┃Cover by Raon", 139, "酔いどれ知らず", "Kanaria", 134, True),
            ("megatera zero", "サムライハート　(Some Like It Hot!!)", 0, "サムライハート", "森口博子", 262, False),
        ]:
            with self.subTest(title, singer=singer):
                track = TrackInfo(title, artist, duration=duration)
                self.assertEqual(GuessMatcher(track).accepts(Candidate([name], [singer], length)), accepted)


if __name__ == "__main__":
    unittest.main()
