"""발음 표기 — 일본어 읽기, 한글 표기, 중국어 외래어 표기법"""
import re
import sys
import unittest
from importlib.util import find_spec

from src.lyrics import rare_kanji
from src.lyrics.kana_romaji import kana_to_romaji
from src.lyrics.language import is_credit
from src.lyrics.pronounce import japanese_words, pronounce, pronounce_lines

# 일본어 → 실제로 소리 나는 대로 읽은 가타카나
READINGS = {
    "君の声": "キミノコエ", "私は人だ": "ワタシワヒトダ", "あの人": "アノヒト", "明日へ": "アシタエ", "今日は雨": "キョウワアメ",
    "浸って": "ヒタッテ", "待っていた": "マッテイタ", "行ったんだ": "イッタンダ", "学校へ行く": "ガッコウエイク",
    "大丈夫じゃない": "ダイジョウブジャナイ", "一人で": "ヒトリデ", "何もない": "ナニモナイ", "何でも": "ナンデモ", "空が青い": "ソラガアオイ",
    "その日": "ソノヒ", "日々": "ヒビ", "二人の夜": "フタリノヨル", "風が吹く": "カゼガフク", "目を閉じて": "メヲトジテ",
    "手を伸ばす": "テヲノバス", "星の下で": "ホシノシタデ", "心の中": "ココロノナカ", "涙が止まらない": "ナミダガトマラナイ",
    "大人になる": "オトナニナル", "生きている": "イキテイル", "生まれた": "ウマレタ", "僕らは": "ボクラワ", "この世界で": "コノセカイデ",
    "夢を見た": "ユメヲミタ", "遠く離れて": "トオクハナレテ", "笑っていて": "ワラッテイテ", "僕の方へ": "ボクノホウエ", "永遠に": "エイエンニ",
    "春が来た": "ハルガキタ", "君が来ない": "キミガコナイ", "辛い夜": "ツライヨル", "今夜": "コンヤ", "行方": "ユクエ", "昨日": "キノウ",
    "景色": "ケシキ", "時計の針": "トケイノハリ", "小さな花": "チイサナハナ", "貴方": "アナタ", "幸せ": "シアワセ",
    "開いた扉": "ヒライタトビラ", "歌を歌う": "ウタヲウタウ", "月明かり": "ツキアカリ", "真っ白": "マッシロ", "十年後": "ジュウネンゴ",
    "声にならない": "コエニナラナイ", "間違って": "マチガッテ", "抱きしめて": "ダキシメテ", "一つ": "ヒトツ", "上を向いて": "ウエヲムイテ",
    "雨上がり": "アメアガリ", "誰か": "ダレカ", "僕たち": "ボクタチ", "花びら": "ハナビラ", "忘れられない": "ワスレラレナイ",
    "最後の一日": "サイゴノイチニチ",
    "側にいて": "ソバニイテ", "ずっと側に": "ズットソバニ", "君の側で": "キミノソバデ", "一番側で": "イチバンソバデ", "あたし側にいる": "アタシソバニイル",
    "向こう側に": "ムコウガワニ", "反対側": "ハンタイガワ", "両側": "リョウガワ", "女側": "オンナガワ",
    "もう良いかい": "モウイイカイ", "良いんだよ": "イインダヨ", "でも良いの": "デモイイノ", "良い": "イイ", "良い感じ": "イイカンジ",
    "気持ち良い風": "キモチイイカゼ", "良い子だけ": "ヨイコダケ", "良い夢": "ヨイユメ", "良かった": "ヨカッタ", "良ければ": "ヨケレバ",
    "一日中": "イチニチジュウ", "今日中に": "キョウジュウニ", "一晩中": "ヒトバンジュウ", "一年中": "イチネンジュウ",
    "四六時中": "シロクジチュウ", "夜中": "ヨナカ", "日中": "ニッチュウ",
}

# 숫자가 있는 말 → 실제로 소리 나는 대로 읽은 가타카나. 부르는 법을 알 수 없는 숫자는 그대로 둠
NUMBERS = {
    "13秒先": "ジュウサンビョウサキ", "1秒だけ": "イチビョウダケ", "1000年の恋": "センネンノコイ", "1000年後": "センネンゴ", "不確定な20": "フカクテイナニジュウ",
    "2個分": "ニコブン", "６畳半": "ロクジョウハン", "100％愛": "ヒャクパーセントアイ", "3秒前": "サンビョウマエ", "０時": "レイジ", "力0でも": "チカラゼロデモ",
    "24時間": "ニジュウヨジカン", "365日": "サンビャクロクジュウゴニチ", "17歳": "ジュウナナサイ", "18歳": "ジュウハッサイ", "14歳": "ジュウヨンサイ", "20歳": "ハタチ",
    "1歳": "イッサイ", "1999年": "センキュウヒャクキュウジュウキュウネン", "2024年": "ニセンニジュウヨネン", "2000年": "ニセンネン", "3月9日": "サンガツココノカ",
    "8月31日": "ハチガツサンジュウイチニチ", "4月1日": "シガツツイタチ", "7月7日": "シチガツナノカ", "12月24日": "ジュウニガツニジュウヨッカ", "9月": "クガツ",
    "2日": "フツカ", "3日": "ミッカ", "10日": "トオカ", "4時": "ヨジ", "7時": "シチジ", "9時": "クジ", "25時": "ニジュウゴジ", "10時": "ジュウジ",
    "10分": "ジュップン", "1分": "イップン", "3分": "サンプン", "4分": "ヨンプン", "5分": "ゴフン", "6分": "ロップン", "8分": "ハップン", "3本": "サンボン",
    "1本": "イッポン", "6本": "ロッポン", "300回": "サンビャッカイ", "100回": "ヒャッカイ", "1000回": "センカイ", "10000回": "イチマンカイ",
    "3回": "サンカイ", "4回": "ヨンカイ", "10回": "ジュッカイ", "8回": "ハッカイ", "1番": "イチバン", "2番目": "ニバンメ", "2度": "ニド",
    "3度目": "サンドメ", "1度": "イチド", "5センチ": "ゴセンチ", "5cmの": "ゴセンチノ", "1mmの": "イチミリノ", "1mgの": "イチミリグラムノ", "2年": "ニネン",
    "4年": "ヨネン", "9年": "キュウネン", "100年": "ヒャクネン", "600の": "ロッピャクノ", "3000の": "サンゼンノ", "8000の": "ハッセンノ",
    "1000万": "イッセンマン", "1億": "イチオク", "2倍": "ニバイ", "100倍": "ヒャクバイ", "1歩": "イッポ", "3歩": "サンポ", "3匹": "サンビキ",
    "1匹": "イッピキ", "20世紀": "ニジュッセイキ", "21世紀": "ニジュウイッセイキ", "1週間": "イッシュウカン", "3ヶ月": "サンカゲツ", "1ヶ月": "イッカゲツ",
    "6ヶ月": "ロッカゲツ", "1階": "イッカイ", "3階": "サンガイ", "100円": "ヒャクエン", "1から": "イチカラ", "3つ": "ミッツ", "1つ": "ヒトツ",
    "2人": "フタリ", "1人で": "ヒトリデ", "3人": "サンニン", "4人": "ヨニン", "10人": "ジュウニン", "1枚": "イチマイ", "8枚": "ハチマイ", "1杯": "イッパイ",
    "3杯": "サンバイ", "2杯": "ニハイ", "1曲": "イッキョク", "10代": "ジュウダイ", "1日中": "イチニチジュウ", "1日1回": "イチニチイッカイ",
    "1,000回": "センカイ", "第1話": "ダイイチワ", "3時半": "サンジハン", "午前2時": "ゴゼンニジ", "30分": "サンジュップン", "4時間": "ヨジカン",
    "1時間": "イチジカン", "4443で外れる": "4443デハズレル", "3.14の": "3.14ノ", "7:00に": "7:00ニ", "007は": "007ワ", "MP3を": "MP3ヲ",
    "2人(ふたり)で": "フタリデ", "三百": "サンビャク", "九時": "クジ", "二日": "フツカ", "七夕": "タナバタ", "十分だ": "ジュウブンダ", "一杯": "イッパイ",
    "一人": "ヒトリ", "二十歳": "ハタチ", "千切れる": "チギレル", "八百屋": "ヤオヤ", "一月": "イチガツ", "五月雨": "サミダレ", "八月": "ハチガツ",
    "万年": "マンネン", "何百回": "ナンビャッカイ", "十年後": "ジュウネンゴ", "3つ数えて": "ミッツカゾエテ", "10個": "ジュッコ", "10月10日": "ジュウガツトオカ",
    "20日": "ハツカ", "99回": "キュウジュウキュウカイ", "2回目": "ニカイメ", "5分前": "ゴフンマエ", "10秒": "ジュウビョウ", "1、2、3で": "1、2、3デ",
}

# 일본어 → 한글. 앞뒤 단어에 따라 읽기가 달라지는 경우 포함
KOREAN = {
    "君の声": "키미노 코에", "大丈夫じゃない": "다이조우부자나이", "ずっと": "즛토", "学校へ行く": "갓코우에 이쿠", "本気(マジ)で": "마지데",
    "チェック": "쳇쿠", "ファン": "판", "りんご": "링고", "さんぽ": "삼포", "待っている": "맛테이루", "スーパー": "스-파-",
    "夢(ららら)": "유메 (라라라)",
}
KOREAN_IN_CONTEXT = {
    "何が見える": "나니가 미에루", "何か言って": "나니카 잇테", "何を": "나니오", "何？": "나니？", "何だろう": "난다로우",
    "何でもない": "난데모 나이", "何の話": "난노 하나시", "何と言う": "난토 이우", "何度も": "난도모", "何年": "난넨",
    "何一つ": "나니 히토츠", "何万回": "남망카이", "何言ってるの": "나니 잇테루노", "君の": "키미노", "全部君": "젬부 키미",
    "田中君": "타나카 쿤", "四つ": "욧츠", "三つ": "밋츠", "一回": "잇카이", "一歩": "잇포", "第六感": "다이롯칸",
    "何百回": "남뱟카이", "あ゙あ": "아아", "吹いた風が": "후이타 카제가", "か゛ら": "카라", "ｶﾞﾗｽ": "가라스", "何十回": "난쥿카이",
    "四年": "요넨", "一枚": "이치마이", "一から": "이치카라", "身体中": "카라다쥬우", "あの方": "아노 카타", "君の方へ": "키미노 호우에",
    "そんな風に": "손나 후우니", "風に": "카제니", "真っ新": "맛사라", "こんにちは": "콘니치와", "または": "마타와", "僕は": "보쿠와",
    "春風": "하루카제", "ｿﾝﾅこと": "손나 코토", "心模様": "코코로모요우", "好奇心": "코우키신", "世界中": "세카이쥬우",
    "光を": "히카리오", "一人": "히토리", "二人": "후타리",
}

# 사전이 모르는 한자가 있는 말 → 실제로 소리 나는 대로 읽은 가타카나
RARE = {
    "隱してた": "カクシテタ", "戾らない": "モドラナイ", "敎えて": "オシエテ", "埃を拂う": "ホコリヲハラウ", "同じ樣な": "オナジヨウナ",
    "過剩": "カジョウ", "殘酷": "ザンコク", "晚餐": "バンサン", "戀を": "コイヲ", "覺えて": "オボエテ", "會いたい": "アイタイ",
    "月を眺む": "ツキヲナガム", "償エ": "ツグナエ", "穿つ": "ウガツ", "穿 (うが) った": "ウガッタ",
}

# 중국어 → 한글 (외래어 표기법 예시와 자주 쓰는 말)
CHINESE = {
    "北京": "베이징", "上海": "상하이", "四川": "쓰촨", "重庆": "충칭", "香港": "샹강", "长春": "창춘", "张家界": "장자제",
    "西安": "시안", "青岛": "칭다오", "厦门": "샤먼", "哈尔滨": "하얼빈", "广州": "광저우", "深圳": "선전", "成都": "청두",
    "武汉": "우한", "杭州": "항저우", "苏州": "쑤저우", "郑州": "정저우", "毛泽东": "마오쩌둥", "邓小平": "덩샤오핑",
    "李小龙": "리샤오룽", "张学友": "장쉐유", "刘德华": "류더화", "周杰伦": "저우제룬", "王菲": "왕페이", "云南": "윈난",
    "旅顺": "뤼순", "元": "위안", "月": "웨", "女": "뉘", "你好": "니하오", "谢谢": "셰셰", "我爱你": "워아이니",
    "日": "르", "新疆": "신장", "吉林": "지린", "天津": "톈진", "大连": "다롄", "九寨沟": "주자이거우", "泉州": "취안저우",
    "桂林": "구이린", "孙文": "쑨원", "温州": "원저우", "雄": "슝", "穷": "충", "自": "쯔", "次": "츠", "略": "뤠",
    "君": "쥔", "我愛你": "워아이니", "音乐": "인웨", "快乐": "콰이러", "长大": "장다", "觉得": "줴더",
    "睡觉": "수이자오",
}


def loose(text: str) -> str:
    """띄어쓰기와, 소리가 같은 표기(쥬/주)의 차이를 무시"""
    return text.replace(" ", "").replace("쥬", "주").replace("쥿", "줏")


@unittest.skipUnless(find_spec("sudachipy") and find_spec("sudachidict_core"), "sudachipy 미설치")
class JapaneseTest(unittest.TestCase):
    def test_readings(self):
        for text, expected in READINGS.items():
            with self.subTest(text):
                # 조사 を는 ヲ와 オ 어느 쪽으로 적어도 같은 소리
                self.assertEqual("".join(japanese_words(text)).replace("ヲ", "オ"), expected.replace("ヲ", "オ"))

    def test_numbers(self):
        for text, expected in NUMBERS.items():
            with self.subTest(text):
                self.assertEqual("".join(japanese_words(text)).replace(" ", ""), expected)

    def test_korean(self):
        for text, expected in KOREAN.items():
            with self.subTest(text):
                self.assertEqual(pronounce(text, "ja", "ko"), expected)

    def test_korean_in_context(self):
        for text, expected in KOREAN_IN_CONTEXT.items():
            with self.subTest(text):
                self.assertEqual(loose(pronounce(text, "ja", "ko") or ""), loose(expected))


    def test_rare_kanji(self):
        for text, expected in RARE.items():
            with self.subTest(text):
                self.assertEqual("".join(japanese_words(text)), expected)

    def test_unknown_kanji_is_kept(self):
        """읽을 수 없으면 틀린 발음 대신 한자를 그대로 둠"""
        self.assertEqual("".join(japanese_words("踠と")), "踠ト")

    def test_spaced_parentheses_are_chorus(self):
        """띄어 쓴 괄호는 읽을 수 있는 한자의 독음이 아니라 코러스"""
        self.assertEqual("".join(japanese_words("夢 (きみと)")), "ユメ(キミト)")


@unittest.skipUnless(find_spec("sudachipy") and find_spec("sudachidict_core"), "sudachipy 미설치")
class RareKanjiTest(unittest.TestCase):
    def test_every_old_form_has_one_modern_form(self):
        pairs = rare_kanji._OLD_AND_NEW.split()
        self.assertEqual({len(pair) for pair in pairs}, {2})
        self.assertEqual(len({pair[0] for pair in pairs}), len(pairs))
        self.assertEqual([p for p in pairs if rare_kanji.modernize(p[1]) != p[1]], [])   # 바꾼 글자가 다시 바뀌지 않음

    def test_stem_reading(self):
        words = {"眺める": "ナガメル", "穿つ": "ウガツ"}
        self.assertEqual(rare_kanji.stem_reading("眺", "む", words.get), "ナガ")
        self.assertEqual(rare_kanji.stem_reading("穿", "って", words.get), "ウガ")
        for following in ("", "と", "。", "夜"):
            with self.subTest(following):
                self.assertIsNone(rare_kanji.stem_reading("眺", following, words.get))


@unittest.skipUnless(find_spec("pypinyin"), "pypinyin 미설치")
class ChineseTest(unittest.TestCase):
    def test_korean(self):
        for text, expected in CHINESE.items():
            with self.subTest(text):
                self.assertEqual(pronounce(text, "zh-CN", "ko").replace(" ", ""), expected)

    def test_keeps_other_text(self):
        self.assertIn("love you", pronounce("(我) love you", "zh-CN", "ko"))

    @unittest.expectedFailure
    def test_traditional_word_with_several_readings(self):
        """알려진 한계: 여러 소리가 나는 글자는 번체 단어에서 잘못 고를 수 있음"""
        self.assertEqual(pronounce("銀行", "zh-CN", "ko"), "인 항")

    def test_every_syllable_can_be_written(self):
        """사전에 있는 모든 한자의 음절을 한글로 바꿀 수 있음 (모음이 없는 감탄사 呣·嗯·噷 제외)"""
        from pypinyin import Style, lazy_pinyin
        from pypinyin.constants import PINYIN_DICT
        from src.lyrics.chinese_hangul import _syllable
        chars = [chr(code) for code in PINYIN_DICT if 0x4E00 <= code <= 0x9FFF]
        syllables = {tuple(lazy_pinyin(c, style=s, strict=True)[0] for s in (Style.INITIALS, Style.FINALS))
                     for c in chars}
        self.assertEqual([s for s in syllables if s[1] and not re.fullmatch("[가-힣]+", _syllable(*s))], [])


class RomajiTest(unittest.TestCase):
    """로마자 표기"""

    def test_kana_to_romaji(self):
        for kana, expected in {
            "キミノコエ": "kiminokoe", "トーキョー": "tookyoo", "ガッコウ": "gakkou", "マッチャ": "matcha", "ザッシ": "zasshi",
            "シンアイ": "shin'ai", "コンヤ": "kon'ya", "シンブン": "shinbun", "コンニチワ": "konnichiwa", "ヅ": "zu",
            "パーティー": "paatii", "トゥルー": "turuu", "ウォッチ": "wotchi", "ヴァイオリン": "vaiorin", "ツァラ": "tsara",
            "エッ？": "e?", "ッテ": "tte", "「キミ」、": '"kimi",', "２コ": "2ko", "アイ원츄": "ai원츄", "ー": "-", "": "",
        }.items():
            with self.subTest(kana):
                self.assertEqual(kana_to_romaji(kana), expected)

    def test_every_kana_has_romaji(self):
        for code in (*range(0x30A1, 0x30F5), 0x30F5, 0x30F6):
            with self.subTest(chr(code)):
                self.assertNotRegex(kana_to_romaji(chr(code)), "[ァ-ヺ]")

    @unittest.skipUnless(find_spec("sudachipy"), "일본어 사전이 없음")
    def test_lines(self):
        self.assertEqual(pronounce_lines(["君の声", "hello"], "ja", "en"), ["kimino koe", None])


class CreditTest(unittest.TestCase):
    """작사·작곡 등 제작 정보 줄에는 발음을 붙이지 않음"""

    def test_credits_have_no_pronunciation(self):
        for line in ("作词 : 初音", "作曲：花子", "编曲 : 太郎", "作詞・作曲: 山田", "制作人 : 李", "母带工程师 : 王", "翻译 : 小明",
                     "唄：花子", "吉他 : 張", "混音母带 Mixed and Mastered by : 王", "音乐制作公司Music Production Company : 公司"):
            for src_lang, ui_lang in (("ja", "ko"), ("ja", "en"), ("zh-CN", "ko"), ("zh-CN", "en")):
                with self.subTest(line=line, src_lang=src_lang, ui_lang=ui_lang):
                    self.assertTrue(is_credit(line))
                    self.assertIsNone(pronounce(line, src_lang, ui_lang))

    def test_lyrics_are_not_credits(self):
        """부르는 사람 이름이나 콜론이 있어도 가사는 그대로 발음을 붙임"""
        for line in ("【花子】：君の声", "【音】: 夜の街", "(人声): 君の声", "君が歌う曲：夜", "午前3:00の街", "作られた世界", "この音 君の曲"):
            with self.subTest(line):
                self.assertFalse(is_credit(line))
                self.assertTrue(pronounce(line, "ja", "ko"))


@unittest.skipUnless(find_spec("pypinyin"), "pypinyin 미설치")
class DictionaryMemoryTest(unittest.TestCase):
    """메모리를 50MB 쓰는 중국어 사전은 필요한 동안에만 둠"""

    def test_chinese_released_after_each_song(self):
        for ui_lang in ("ko", "en"):
            for _ in range(2):   # 내린 뒤에도 다시 읽어 같은 결과를 냄
                with self.subTest(ui_lang):
                    expected = pronounce("银行行长", "zh-CN", ui_lang)
                    self.assertTrue(expected)
                    self.assertIn("pypinyin", sys.modules)
                    self.assertEqual(pronounce_lines(["银行行长"], "zh-CN", ui_lang), [expected])
                    self.assertFalse([name for name in sys.modules if name.startswith("pypinyin")])

if __name__ == "__main__":
    unittest.main()
