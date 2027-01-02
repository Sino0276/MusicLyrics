"""검색 후보가 재생 중인 곡인지 판정 — 실제로 잘못 찾았던 사례 모음"""
import unittest

from src.lyrics.language import detect_lyrics_lang
from src.lyrics.matching import Candidate, TrackMatcher, same_lyrics
from src.lyrics.language_version import has_mark, is_sung_in, version_language, without_mark
from src.media.base import TrackInfo


def matcher(artist, title, duration=0) -> TrackMatcher:
    return TrackMatcher(TrackInfo(title=title, artist=artist, duration=duration))


def candidate(title, artist, duration=0, sync_quality=2) -> Candidate:
    return Candidate([title], artist if isinstance(artist, list) else [artist], duration, sync_quality)


LADY = matcher("Kenshi Yonezu", "LADY", 207)
LIZE = matcher("아카네 리제 AKANE LIZE", "Drowning (WOODZ)ㅣ아카네 리제 (AKANE LIZE) 【COVER】")
ERROR_COVER = matcher("아이리 칸나 music official", "ERROR (nikiP) / 藍璃かんな cover", 236)
YOASOBI_COVER = matcher("아카네 리제", "舞台に立って(무대에 서서) - yoasobiㅣ아카네 리제(akane lize) 【cover】")

KR_VERSION = matcher("QWER", "To Be Continued (KR Version)", 198)

# (설명, 재생 중인 곡, 후보)
ACCEPTED = [
    ("번역 버전을 재생 중", matcher("사티", "Propose (Russian ver.)", 178), candidate("Propose (Russian ver.)", "Sati Akura", 177.5)),
    ("같은 가수의 번역 버전", matcher("YOASOBI", "Idol"), candidate("Idol (English ver.)", "YOASOBI")),
    ("별칭 일치", LADY, candidate("LADY", ["米津玄師", "Kenshi Yonezu"], 207)),
    ("다른 문자, 길이 일치", LADY, candidate("LADY", "米津玄師", 208)),
    ("이름 순서", matcher("Kyung Ho Kim", "Tunnel"), candidate("Tunnel", "Kim Kyung Ho")),
    ("커버 원곡 가수", matcher("이라온", "Brain / Kanaria┃Raon cover", 150), candidate("BRAIN", "Kanaria", 149)),
    ("제목의 원제", matcher("하나코 나나 Hanako Nana", "[4K] 飛行艇(비행정) - King Gnu / 하나코 나나 3D Live Cover"),
     candidate("飛行艇", "King Gnu", 260)),
    ("괄호 속 원제와 가수", matcher("토키노 메리", "도쿄 테디베어 [東京テディベア l Neru] / 토키노 메리 (Tokino Mary) Cover"),
     candidate("東京テディベア", ["Neru", "鏡音リン"])),
    ("가수 이름 병기", matcher("버즈(Buzz)", "가시"), candidate("가시", "Buzz")),
    ("유튜브 채널명", matcher("1theK (원더케이)", "아이유 - 좋은 날"), candidate("좋은 날", "아이유")),
    ("특징적인 제목", matcher("자전거 탄 풍경", "너에게 난 나에게 넌"), candidate("너에게 난 나에게 넌", "KOI", 220)),
    ("covered by", matcher("nonononono", "死神 covered by 音ノ乃のの"), candidate("死神", "大森靖子")),
    ("커버 원곡", LIZE, candidate("Drowning", "WOODZ", 245)),
    ("가수·제목이 바뀐 등록본", LIZE, candidate("21. Drowning - WOODZ", "21. Drowning", 245)),
    ("셀프 타이틀", matcher("Black Sabbath", "Black Sabbath"), candidate("Black Sabbath", "Black Sabbath", 380)),
    ("번역 제목 병기", matcher("아라하시 타비 ARAHASHI TABI", "死神(사신) / 아라하시 타비 cover"),
     candidate("死神", "米津玄師", 181)),
    ("커버 참여자만 적힘", matcher("유니콘겨털도둑", "애상 (covered by - 징버거, 뢴트게늄, 권민) 녹화본"),
     candidate("애상", "COOL", 213)),
    ("곱하기 기호 합작", matcher("하나코 나나 HANAKO NANA", "LOVEIT? - biz×ZERA(feat.LOLUET) / 하나코 나나 cover"),
     candidate("Loveit?  / biz×ZERA feat LOLUET", "biz", 155)),
    ("번역 제목은 길이로 확인", matcher("SEHUN", "무중력", 200), candidate("失重色", "SEHUN", 201)),
    ("해시태그 제목", matcher("ISEGYE IDOL", "NAMELESS with #아이네 #INE 💜 #이세계아이돌"),
     candidate("Nameless", "ISEGYE IDOL", 185)),
    ("커버 자체의 가사", ERROR_COVER, candidate("ERROR (nikiP) / 藍璃かんな Cover", "아이리 칸나", 236)),
    ("원곡의 가사", ERROR_COVER, candidate("-ERROR", "niki", 239)),
    ("같은 언어 버전을 다르게 적음", KR_VERSION, candidate("To Be Continued -KR Ver.-", "QWER", 198)),
    ("버전을 적지 않은 등록본", KR_VERSION, candidate("To Be Continued", "QWER", 198)),
]
REJECTED = [
    ("같은 가수의 다른 언어 버전", KR_VERSION, candidate("To Be Continued (Japanese Ver.)", "QWER", 198)),
    ("버전 표시만 같은 다른 곡", KR_VERSION, candidate("Discord (KR Version)", "QWER", 198)),
    ("다른 가수의 번역 버전", matcher("natori", "propose", 178), candidate("Propose (Russian ver.)", "Sati Akura", 177.5)),
    ("채널 이름만 같은 다른 커버",
     matcher("스텔라이브 StelLive Official", "StelLive | ' Tell Your World (livetune) ' Cover"),
     candidate("セカイ(SEKAI) / 스텔라이브(StelLive) cover", "스텔라이브 StelLive Official", 259)),
    ("제목만 같은 다른 노래", ERROR_COVER, candidate("ERROR", "范丞丞", 159)),
    ("커버 가수의 다른 곡", ERROR_COVER, Candidate(["最終花", "The Last Flower"], ["아이리 칸나"], 247)),
    ("커버 가수의 다른 곡, 길이 모름", matcher("아이리 칸나", "新時代（Ado） / 藍璃かんな cover"),
     candidate("ADDICT!ON", "아이리 칸나", 206)),
    ("동명이곡", LADY, candidate("LADY", "陈卓", 190)),
    ("같은 문자 다른 가수", matcher("Kenshi Yonezu", "LADY"), candidate("Lady", "Styx")),
    ("다른 가수", matcher("Kyung Ho Kim", "Tunnel"), candidate("Tunnel", "Third Day", 258)),
    ("가수명이 곡명과 같은 후보", matcher("Kyung Ho Kim", "Tunnel"), candidate("Tunnel", "Tunnel", 200)),
    ("제목 다름", matcher("아이유", "좋은 날"), candidate("분홍신", "아이유")),
    ("원곡 가수의 다른 곡", YOASOBI_COVER, candidate("YOASOBI「アイドル」", "YOASOBI")),
    ("바뀐 등록본의 다른 곡", YOASOBI_COVER, candidate("YOASOBI", "Monster", 205)),
    ("원곡 가수가 다름", matcher("이라온", "Error / niki┃raon cover"), candidate("Error", "VIXX", 225)),
    ("원곡 가수를 아는 커버", matcher("이라온", "Error / niki┃raon cover"),
     candidate("! ERROR !", "三好夏凜 (長妻樹里)", 222)),
    ("같은 커버 가수의 다른 곡", LIZE,
     candidate("출항 [抜錨] / 아카네 리제 (AKANE LIZE) cover", "아카네 리제 AKANE LIZE", 208)),
    ("cover라는 곡", matcher("꽃감이", "【 꽃감이 】 - 『 발묘 (抜錨)  』 ( cover )"), candidate("Cover", "quannnic", 168)),
    ("원곡 가수 이름을 곡명으로 착각", matcher("아카네 리제", "청록[Blue Rock] - IT'Sㅣ아카네 리제(AKANE LIZE) 【COVER】"),
     candidate("IT'S", "キンヤ", 290)),
    ("같은 가수의 다른 곡", matcher("SEHUN", "Love War - 징버거 (feat. 고단씨)"), candidate("失重色", "SEHUN", 200)),
    ("이름 일부가 같은 가수", matcher("정소연 JUNG SOYEON", "너 뿐이야 - 정소연 (JUNG SOYEON)"),
     candidate("Let Him Go", "JUNG", 200)),
]


class MatchingTest(unittest.TestCase):
    def test_accepts(self):
        for name, track, found in ACCEPTED:
            with self.subTest(name):
                self.assertTrue(track.accepts(found))

    def test_rejects(self):
        for name, track, found in REJECTED:
            with self.subTest(name):
                self.assertFalse(track.accepts(found))

    def test_chooses_version_by_duration(self):
        chosen = LADY.ranked([candidate("LADY", "Kenshi Yonezu", 244), candidate("LADY", "Kenshi Yonezu", 207)])[0]
        self.assertEqual(chosen.duration, 207)

    def test_prefers_same_language_version(self):
        """제목에 적힌 언어의 버전을, 적혀 있지 않으면 표시가 없는 등록본을 먼저 고름"""
        for title, expected in (("Idol", "Idol"), ("Idol (한국어 버전)", "Idol (Korean Ver.)"),
                                ("Idol -Japanese Version-", "Idol")):
            with self.subTest(title):
                found = [candidate(t, "A", 200) for t in ("Idol (Korean Ver.)", "Idol", "Idol [English ver]")]
                self.assertEqual(matcher("A", title, 200).ranked(found)[0].titles[0], expected)

    def test_title_comes_before_language_version(self):
        """제목이 비슷한 같은 가수의 다른 곡이 언어 버전이 같다고 앞서지 않음"""
        for title, right, wrong in [
            ("Boy With Luv (Japanese ver.)", "Boy With Luv", "Boy In Luv (Japanese ver.)"),
            ("Boy With Luv", "Boy With Luv (Korean ver.)", "Boy In Luv"),
        ]:
            track, found = matcher("A", title, 200), [candidate(wrong, "A", 230), candidate(right, "A", 200)]
            with self.subTest(title):
                self.assertEqual(track.ranked(found)[0].titles[0], right)
                self.assertEqual(track.sort_all(found)[0].titles[0], right)
        # 길이가 크게 다르면 표시가 없는 등록본이라도 뒤로
        found = [candidate("Idol", "A", 320, 0), candidate("Idol (Korean Ver.)", "A", 200)]
        self.assertEqual(matcher("A", "Idol", 200).ranked(found)[0].duration, 200)

    def test_mixed_language_version(self):
        """여러 언어를 섞어 부른 버전과 원곡을 서로 바꿔 고르지 않음"""
        titles = ("Idol", "Idol (KOR/ENG Ver.)")
        for playing in titles:
            for order in (titles, titles[::-1]):
                with self.subTest(playing, order=order):
                    ranked = matcher("A", playing, 200).ranked([candidate(title, "A", 200) for title in order])
                    self.assertEqual([c.titles[0] for c in ranked][:1], [playing])
        self.assertFalse(matcher("A", titles[1]).accepts(candidate("Idol (Japanese Ver.)", "A")))
        self.assertEqual(version_language(["Idol (한국어/Korean cover)"]), "")

    def test_version_marks(self):
        """여러 표기를 알아보고, 제목에서 표시만 남김없이 뺌"""
        for mark, language in [
            ("KR Ver.", "ko"), ("韩国语版", "ko"), ("韓國語版", "ko"), ("韩语版", "ko"), ("日本语版", "ja"),
            ("日本語ヴァージョン", "ja"), ("中国语版", "zh-CN"), ("中國語版", "zh-CN"), ("国语版", "zh-CN"),
            ("KOR/ENG Ver.", ""), ("KR/JP Version", ""), ("Korean & Japanese Ver.", ""), ("한국어/일본어 버전", ""),
            ("한국어/Korean Ver.", "ko"), ("日本語/Japanese Ver.", "ja"), ("中国語/中文版", "zh-CN"),   # 같은 언어를 두 번 적음
            ("日本語／英語版", ""), ("Kor./Eng. Ver.", ""), ("한국어、영어 버전", ""),
            ("日本語/英語版", ""), ("ENG/KOR/JPN Ver.", ""), ("Korean and English Ver.", ""),
        ]:
            title = f"Paper Moon ({mark})"
            with self.subTest(mark):
                self.assertEqual((version_language([title]), has_mark([title]), without_mark(title)),
                                 (language, True, "Paper Moon"))
        for title in ("Ōen Ver.", "Golden Ver.", "Chen Version", "Thailand", "한국어", "AC/DC ver."):
            with self.subTest(title):
                self.assertEqual((version_language([title]), without_mark(title)), ("", title))

    def test_lyrics_with_pronunciation_and_translation(self):
        """발음이나 번역을 줄마다 함께 적은 가사도 그 언어의 가사로 인정"""
        ko, ja, zh, en = "오늘도 너를", "きょうもきみを", "今天也想你", "walking with you"
        for language, lines, expected in [
            ("ko", [ko, zh] * 7 + [en, zh] * 3, True), ("ja", [ja, "쿄오모 키미오", ko] * 10 + [en, ko] * 3, True),
            ("en", [en, ko] * 10, True), ("en", [ko] * 10 + [en] * 3, False), ("en", [], False),
            ("ko", [ja] * 10 + [en] * 5, False), ("ko", [ja] * 10 + [ko], False), ("ja", [ko] * 10 + [en] * 5, False),
        ]:
            with self.subTest(language=language, count=len(lines)):
                self.assertEqual(is_sung_in(language, lines), expected)

    def test_rejects_lyrics_in_other_language(self):
        """KR Version인데 일본어로 부른 가사는 가수와 길이가 맞아도 받아들이지 않음"""
        found = candidate("To Be Continued", "QWER", 198)
        self.assertFalse(KR_VERSION.accepts_lyrics(found, ["きょうもきみをまつ", "oh yeah", "あしたへ"]))
        self.assertTrue(KR_VERSION.accepts_lyrics(found, ["오늘도 너를", "oh yeah", "oh oh", "내일로"]))

    def test_prefers_better_sync(self):
        """조건이 같으면 표준 싱크 → 다른 형식의 싱크 → 싱크 없는 가사 순"""
        found = [candidate("LADY", "Kenshi Yonezu", 207, quality) for quality in (0, 1, 2)]
        self.assertEqual([c.sync_quality for c in LADY.ranked(found)], [2, 1, 0])

    def test_chooses_right_artist(self):
        for track, found, expected in [
            (matcher("아이리 칸나", "The Last Flower"),
             [candidate("The Last Flower", "Shores Of Null", 299), candidate("The Last Flower", "AIRI KANNA")], "AIRI KANNA"),
            (matcher("ぴにょ", "Bunny Girl / バニーガール AKASAKI bass cover by ぴにょ"),
             [candidate("Bunny Girl", "1nonly"), candidate("Bunny Girl", "AKASAKI")], "AKASAKI"),
            (matcher("Cool - Topic", "애상"),
             [candidate("Control Of Me", "Topic", 200), candidate("애상", "COOL", 213)], "COOL"),
        ]:
            with self.subTest(expected):
                self.assertEqual(track.ranked(found)[0].artists, [expected])

    def test_rejects_unexpected_chinese_lyrics(self):
        lines = ["我爱你", "你好吗", "天空"]
        self.assertFalse(matcher("이라온", "Darling").accepts_lyrics(candidate("Darling", "空匪"), lines))
        self.assertTrue(matcher("周杰倫", "晴天").accepts_lyrics(candidate("晴天", "周杰伦"), lines))

    def test_same_lyrics(self):
        """줄 나눔·기호·제작 정보가 달라도 같은 노래, 짧은 말만 겹치면 다른 노래"""
        song = ["첫 번째 줄은 이렇게 시작해", "두 번째 줄이 이어지고", "세 번째 줄에서 끝나"]
        other = ["전혀 관계없는 노래의 가사", "두 번째도 다른 내용이야", "마지막까지 겹치지 않아"]
        self.assertTrue(same_lyrics(song, ["作词 : 누군가", "첫 번째 줄은 이렇게 시작해, 두 번째", "줄이 이어지고!", song[2]]))
        self.assertFalse(same_lyrics(song, other))
        self.assertFalse(same_lyrics(song, []))

    def test_language_ignores_production_credits(self):
        self.assertEqual(detect_lyrics_lang(["作词 : A", "作曲 : B", "hello there"]), "en")


if __name__ == "__main__":
    unittest.main()
