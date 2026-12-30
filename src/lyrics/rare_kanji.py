"""기본 사전(sudachi)이 읽지 못하는 한자의 읽기를 그 사전 안에서 찾기.

가사에서 읽지 못하는 한자는 대부분 옛 글자(隱す)이거나, 사전에 없는 활용형이라 어간만 떨어진
동사(眺む, 償エ)다. 앞의 것은 지금 쓰는 글자로 바꾸고, 뒤의 것은 사전에 있는 활용형(眺める, 償う)에서 읽는다.
"""
from __future__ import annotations

from typing import Callable

# 옛 글자와 지금 쓰는 글자의 짝. 지금 글자로 바꾸면 사전이 문맥에 맞게 읽음
_OLD_AND_NEW = """
亞亜 惡悪 壓圧 圍囲 醫医 爲為 壹壱 隱隠 榮栄 營営 衞衛 驛駅 圓円 鹽塩 緣縁 艷艶 應応 歐欧 毆殴 櫻桜 奧奥 橫横 溫温 穩穏 假仮 價価 畫画 會会 繪絵 壞壊 懷懐 槪概
擴拡 殼殻 覺覚 學学 嶽岳 樂楽 渴渇 勸勧 卷巻 寬寛 歡歓 罐缶 觀観 關関 陷陥 顏顔 歸帰 氣気 龜亀 僞偽 戲戯 犧犠 舊旧 據拠 擧挙 虛虚 峽峡 挾挟 狹狭 鄕郷 曉暁 區区
驅駆 勳勲 薰薫 徑径 惠恵 揭掲 溪渓 經経 繼継 莖茎 螢蛍 輕軽 鷄鶏 藝芸 擊撃 缺欠 儉倹 劍剣 圈圏 檢検 權権 獻献 硏研 縣県 險険 顯顕 驗験 嚴厳 效効 廣広 恆恒 鑛鉱
號号 國国 黑黒 濟済 碎砕 齋斎 劑剤 册冊 雜雑 參参 慘惨 棧桟 蠶蚕 贊賛 殘残 絲糸 齒歯 兒児 辭辞 濕湿 實実 寫写 釋釈 壽寿 收収 從従 澁渋 獸獣 縱縦 肅粛 處処 緖緒
敍叙 將将 稱称 涉渉 燒焼 奬奨 條条 狀状 乘乗 淨浄 剩剰 疊畳 繩縄 壤壌 孃嬢 讓譲 釀醸 觸触 囑嘱 眞真 寢寝 愼慎 盡尽 圖図 粹粋 醉酔 穗穂 隨随 髓髄 樞枢 數数 瀨瀬
聲声 靜静 齊斉 攝摂 竊窃 專専 戰戦 淺浅 潛潜 纖繊 踐践 錢銭 禪禅 雙双 壯壮 爭争 莊荘 搜捜 插挿 巢巣 曾曽 瘦痩 裝装 總総 騷騒 增増 藏蔵 臟臓 卽即 屬属 續続 墮堕
對対 體体 帶帯 滯滞 臺台 瀧滝 擇択 澤沢 單単 擔担 膽胆 團団 彈弾 斷断 癡痴 遲遅 晝昼 蟲虫 鑄鋳 廳庁 徵徴 聽聴 敕勅 鎭鎮 遞逓 鐵鉄 轉転 點点 傳伝 黨党 盜盗 燈灯
當当 鬭闘 德徳 獨独 讀読 屆届 貳弐 惱悩 腦脳 霸覇 拜拝 廢廃 賣売 麥麦 發発 髮髪 拔抜 晚晩 蠻蛮 祕秘 濱浜 甁瓶 拂払 佛仏 倂併 竝並 變変 邊辺 步歩 寶宝 豐豊 襃褒
飜翻 每毎 萬万 滿満 麵麺 默黙 藥薬 譯訳 與与 豫予 餘余 譽誉 搖揺 樣様 謠謡 來来 賴頼 亂乱 覽覧 兩両 獵猟 綠緑 淚涙 壘塁 勵励 禮礼 隸隷 靈霊 齡齢 曆暦 歷歴 戀恋
鍊錬 爐炉 勞労 樓楼 錄録 灣湾 戾戻 敎教 舍舎 淸清 靑青 內内 吳呉 娛娯 說説 稅税 脫脱 銳鋭 閱閲 悅悦 查査 產産 姬姫 眾衆 絕絶 尙尚 遙遥 搔掻 蟬蝉 蠟蝋 嚙噛 摑掴
屛屏 頰頬 剝剥 塡填 顚顛 醬醤 鷗鴎 瀆涜 潑溌 堯尭 槇槙 凜凛 恊協 况況 决決 冰氷 羣群 迹跡 蹟跡 咒呪 噓嘘 梦夢 炮砲 莓苺 躰体 鬪闘 歎嘆 泪涙 焰炎 燄炎 烟煙 皷鼓
"""
_MODERN = str.maketrans({old: new for old, new in _OLD_AND_NEW.split()})

_KANA_ROWS = ("かきくけこ", "がぎぐげご", "さしすせそ", "たちつてと", "なにぬねの", "ばびぶべぼ", "まみむめも", "らりるれろ", "わいうえお")
# 활용하면서 소리가 바뀐 글자 → 사전에 적힌 형태의 끝 글자 (穿って → 穿つ, 歩いて → 歩く)
_CHANGED_ENDINGS = {"っ": "つるう", "ん": "むぶぬ", "い": "いくぐ", "か": "い", "く": "い", "け": "い", "さ": "い"}


def modernize(text: str) -> str:
    """옛 글자를 지금 쓰는 글자로 바꿈 (隱す → 隠す)"""
    return text.translate(_MODERN)


def _dictionary_endings(kana: str) -> list[str]:
    """한자 뒤에 이 글자로 시작하는 말이 올 때, 사전에 적혀 있을 만한 끝 글자들"""
    endings = list(_CHANGED_ENDINGS.get(kana, ""))
    for row in _KANA_ROWS:
        if kana in row:
            endings += [row[2], row[3] + "る", row[1] + "る", row[1] + "い"]   # 眺む, 眺める, 染みる, 悲しい
    return endings


def stem_reading(kanji: str, following: str, read: Callable[[str], str | None]) -> str | None:
    """동사·형용사에서 떨어져 나온 한자의 읽기. 찾지 못하면 None

    following: 뒤에 이어지는 글, read: 사전에 있는 한 단어의 가타카나 읽기를 돌려주는 함수
    """
    kana = "".join(chr(ord(c) - 0x60) if "ァ" <= c <= "ヶ" else c for c in following[:1])
    if not kana:
        return None
    for ending in _dictionary_endings(kana):
        reading = read(kanji + ending) or ""
        spoken = "".join(chr(ord(c) + 0x60) for c in ending)
        if len(reading) > len(spoken) and reading.endswith(spoken):
            return reading[:-len(spoken)]
    return None
