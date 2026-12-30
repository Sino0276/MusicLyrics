"""가타카나 → 로마자 (헵번식). 장음은 영어 자판으로 읽기 쉽게 소리 나는 모음을 그대로 적음 (コーヒー → koohii)"""
import re
import unicodedata

_ROMAJI: dict[str, str] = {}


def _add_row(kana: str, latin: str) -> None:
    """공백으로 구분된 가나/로마자 목록을 변환표에 등록"""
    _ROMAJI.update(zip(kana.split(), latin.split(), strict=True))


_add_row("ア イ ウ エ オ ァ ィ ゥ ェ ォ", "a i u e o a i u e o")
_add_row("カ キ ク ケ コ ガ ギ グ ゲ ゴ ヵ ヶ", "ka ki ku ke ko ga gi gu ge go ka ke")
_add_row("サ シ ス セ ソ ザ ジ ズ ゼ ゾ", "sa shi su se so za ji zu ze zo")
_add_row("タ チ ツ テ ト ダ ヂ ヅ デ ド", "ta chi tsu te to da ji zu de do")
_add_row("ナ ニ ヌ ネ ノ ハ ヒ フ ヘ ホ", "na ni nu ne no ha hi fu he ho")
_add_row("バ ビ ブ ベ ボ パ ピ プ ペ ポ", "ba bi bu be bo pa pi pu pe po")
_add_row("マ ミ ム メ モ ヤ ユ ヨ ャ ュ ョ", "ma mi mu me mo ya yu yo ya yu yo")
_add_row("ラ リ ル レ ロ ワ ヰ ヱ ヲ ヮ ヴ", "ra ri ru re ro wa i e wo wa vu")
_add_row("シャ シュ ショ シェ ジャ ジュ ジョ ジェ", "sha shu sho she ja ju jo je")
_add_row("チャ チュ チョ チェ ヂャ ヂュ ヂョ ヂェ", "cha chu cho che ja ju jo je")
for _kana, _latin in zip("キギニヒビピミリ", "k g n h b p m r".split(), strict=True):
    _add_row(" ".join(_kana + small for small in "ャュョェ"), " ".join(_latin + y for y in ("ya", "yu", "yo", "ye")))
_add_row("ファ フィ フェ フォ フュ ティ ディ トゥ ドゥ テュ デュ", "fa fi fe fo fyu ti di tu du tyu dyu")
_add_row("ウィ ウェ ウォ ヴァ ヴィ ヴェ ヴォ ヴュ イェ スィ ズィ", "wi we wo va vi ve vo vyu ye si zi")
_add_row("ツァ ツィ ツェ ツォ クァ クィ クェ クォ クヮ グァ グヮ", "tsa tsi tse tso kwa kwi kwe kwo kwa gwa gwa")

_SYMBOLS = str.maketrans("、。「」『』【】〜", ",.\"\"\"\"[]~")
_TOKEN = re.compile("|".join(sorted(_ROMAJI, key=len, reverse=True)) + "|.", re.S)


def _plain_symbol(char: str) -> str:
    """일본어 문장 부호와 전각 문자를 영어에서 쓰는 모양으로 (？ → ?, ２ → 2)"""
    return unicodedata.normalize("NFKC", char.translate(_SYMBOLS))


def kana_to_romaji(kana: str) -> str:
    """가타카나 한 어절을 로마자로 변환. 변환표에 없는 문자는 그대로 둠"""
    out = ""
    doubled = False   # 바로 앞이 ッ
    for token in _TOKEN.findall(kana):
        if token == "ッ":
            doubled = True   # 뒤에 이어지는 소리가 없으면 적지 않음
            continue
        latin = _ROMAJI.get(token)
        if latin is None:
            if token == "ー" and out and out[-1] in "aiueo":
                latin = out[-1]
            else:
                latin = "n" if token == "ン" else "-" if token == "ー" else _plain_symbol(token)
        elif doubled and latin[0] not in "aiueon":
            latin = ("t" if latin.startswith("ch") else latin[0]) + latin
        elif out.endswith("n") and latin[0] in "aiueoy":
            latin = "'" + latin   # シンアイ(shin'ai)를 シナイ(shinai)와 구분
        out += latin
        doubled = False
    return out
