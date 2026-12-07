"""🎨 명화 · 🎬 고전 영화 하이라이트 (일본어/한국어 해설).

- 명화: 위키백과 문서의 대표 그림(Wikimedia Commons, 퍼블릭 도메인)을 받아
        장면마다 AI 가 고른 부분을 확대해 보여주며 숨은 이야기를 해설한다.
- 고전 영화: Wikimedia Commons 에 올라온 퍼블릭 도메인 영화 파일에서 구간을 잘라 하이라이트로 편집한다.
        원래 소리는 빼고, 해설 음성 + 직접 생성한 배경음악을 넣는다.
- 해설 사실은 위키백과(일본어·영어) 문서에서만 가져오고, 설명란에 출처로 표기한다.

저작권: 목록의 작품은 작가·감독이 오래전에 세상을 떠났거나(사후 70년 경과) 공개 연도가 아주 오래된 작품만 넣었다.
그래도 Commons 의 라이선스 표기를 다시 확인해 퍼블릭 도메인·자유 라이선스가 아니면 쓰지 않는다.
"""
from __future__ import annotations

import logging
import random
import re
from pathlib import Path
from urllib.parse import quote

from .config import load_prompt

log = logging.getLogger(__name__)

# key: 일본어 제목, 한국어 제목, 영어 위키백과 문서, 일본어 위키백과 문서, 작가·연도
ARTWORKS = {
    "mona_lisa": ("モナ・リザ", "모나리자", "Mona Lisa", "モナ・リザ", "レオナルド・ダ・ヴィンチ, 1503年頃"),
    "starry_night": ("星月夜", "별이 빛나는 밤", "The Starry Night", "星月夜 (ゴッホ)", "フィンセント・ファン・ゴッホ, 1889年"),
    "great_wave": ("神奈川沖浪裏", "가나가와 해변의 높은 파도", "The Great Wave off Kanagawa", "神奈川沖浪裏",
                   "葛飾北斎, 1831年頃"),
    "red_fuji": ("凱風快晴（赤富士）", "붉은 후지산", "Fine Wind, Clear Morning", "凱風快晴", "葛飾北斎, 1831年頃"),
    "pearl": ("真珠の耳飾りの少女", "진주 귀걸이를 한 소녀", "Girl with a Pearl Earring", "真珠の耳飾りの少女",
              "ヨハネス・フェルメール, 1665年頃"),
    "scream": ("叫び", "절규", "The Scream", "叫び (エドヴァルド・ムンク)", "エドヴァルド・ムンク, 1893年"),
    "venus": ("ヴィーナスの誕生", "비너스의 탄생", "The Birth of Venus", "ヴィーナスの誕生 (ボッティチェッリ)",
              "サンドロ・ボッティチェッリ, 1485年頃"),
    "night_watch": ("夜警", "야경", "The Night Watch", "夜警 (絵画)", "レンブラント, 1642年"),
    "las_meninas": ("ラス・メニーナス", "시녀들", "Las Meninas", "ラス・メニーナス", "ディエゴ・ベラスケス, 1656年"),
    "kiss": ("接吻", "키스", "The Kiss (Klimt)", "接吻 (クリムト)", "グスタフ・クリムト, 1908年"),
    "liberty": ("民衆を導く自由の女神", "민중을 이끄는 자유의 여신", "Liberty Leading the People", "民衆を導く自由の女神",
                "ウジェーヌ・ドラクロワ, 1830年"),
    "last_supper": ("最後の晩餐", "최후의 만찬", "The Last Supper (Leonardo)", "最後の晩餐 (レオナルド)",
                    "レオナルド・ダ・ヴィンチ, 1498年頃"),
    "grande_jatte": ("グランド・ジャット島の日曜日の午後", "그랑드 자트섬의 일요일 오후",
                     "A Sunday Afternoon on the Island of La Grande Jatte", "グランド・ジャット島の日曜日の午後",
                     "ジョルジュ・スーラ, 1886年"),
    "mikaeri": ("見返り美人図", "뒤돌아보는 미인", "Beauty Looking Back", "見返り美人図", "菱川師宣, 17世紀"),
    "fujin_raijin": ("風神雷神図屏風", "풍신뇌신도", "Wind God and Thunder God Screens", "風神雷神図", "俵屋宗達, 17世紀"),
    "sunflowers": ("ひまわり", "해바라기", "Sunflowers (Van Gogh series)", "ひまわり (絵画)", "フィンセント・ファン・ゴッホ, 1888年"),
}

# key: 일본어 제목, 한국어 제목, 영어 위키백과 문서, 일본어 위키백과 문서, Commons 검색어, 감독·연도, 지역 주의
FILMS = {
    "trip_moon": ("月世界旅行", "달 세계 여행", "A Trip to the Moon", "月世界旅行 (映画)", "Le Voyage dans la Lune",
                  "ジョルジュ・メリエス, 1902年", ""),
    "train_arrival": ("ラ・シオタ駅への列車の到着", "열차의 도착", "L'Arrivée d'un train en gare de La Ciotat",
                      "ラ・シオタ駅への列車の到着", "L'Arrivée d'un train en gare de La Ciotat", "リュミエール兄弟, 1896年", ""),
    "train_robbery": ("大列車強盗", "대열차 강도", "The Great Train Robbery (1903 film)", "大列車強盗",
                      "The Great Train Robbery 1903", "エドウィン・S・ポーター, 1903年", ""),
    "gertie": ("恐竜ガーティ", "공룡 거티", "Gertie the Dinosaur", "恐竜ガーティ", "Gertie the Dinosaur",
               "ウィンザー・マッケイ, 1914年", ""),
    "namakura": ("なまくら刀", "무딘 칼", "Namakura Gatana", "なまくら刀", "Namakura Gatana", "幸内純一, 1917年", ""),
    "caligari": ("カリガリ博士", "칼리가리 박사의 밀실", "The Cabinet of Dr. Caligari", "カリガリ博士",
                 "Das Cabinet des Dr. Caligari", "ローベルト・ヴィーネ, 1920年", ""),
    "nosferatu": ("吸血鬼ノスフェラトゥ", "노스페라투", "Nosferatu", "吸血鬼ノスフェラトゥ", "Nosferatu 1922",
                  "F・W・ムルナウ, 1922年", ""),
    "potemkin": ("戦艦ポチョムキン", "전함 포템킨", "Battleship Potemkin", "戦艦ポチョムキン", "Battleship Potemkin 1925",
                 "セルゲイ・エイゼンシュテイン, 1925年", ""),
    "movie_camera": ("カメラを持った男", "카메라를 든 사나이", "Man with a Movie Camera", "これがロシヤだ",
                     "Man with a Movie Camera", "ジガ・ヴェルトフ, 1929年", ""),
    "the_kid": ("キッド", "키드", "The Kid (1921 film)", "キッド (1921年の映画)", "The Kid 1921 Chaplin",
                "チャールズ・チャップリン, 1921年", "미국·일본은 퍼블릭 도메인, 유럽 등 일부 국가는 아직 보호 중"),
    "gold_rush": ("黄金狂時代", "황금광 시대", "The Gold Rush", "黄金狂時代", "The Gold Rush 1925 Chaplin",
                  "チャールズ・チャップリン, 1925年", "미국·일본은 퍼블릭 도메인, 유럽 등 일부 국가는 아직 보호 중"),
    "the_general": ("キートン将軍", "제너럴", "The General (1926 film)", "キートン将軍", "The General 1926 Keaton",
                    "バスター・キートン, 1926年", "미국·일본은 퍼블릭 도메인, 유럽 등 일부 국가는 아직 보호 중"),
}

EU_NOTE = "미국·일본은 퍼블릭 도메인, 유럽 등 일부 국가는 아직 보호 중"
# 🔄 '다른 영화로 바꾸기' 에서 새로 뽑히는 영화들 (모두 1930년 이전 무성 영화 — 미국 퍼블릭 도메인)
# (일본어 제목, 한국어 제목, 영어 위키 제목, 일본어 위키 제목, Commons 검색어, 감독·연도, 저작권 참고)
FILMS.update({
    "lost_world": ("ロスト・ワールド", "잃어버린 세계", "The Lost World (1925 film)", "ロスト・ワールド (1925年の映画)",
                   "The Lost World 1925", "ハリー・O・ホイト, 1925年", EU_NOTE),
    "phantom_opera": ("オペラの怪人", "오페라의 유령", "The Phantom of the Opera (1925 film)", "オペラの怪人 (1925年の映画)",
                      "The Phantom of the Opera 1925", "ルパート・ジュリアン, 1925年", ""),
    "metropolis": ("メトロポリス", "메트로폴리스", "Metropolis (1927 film)", "メトロポリス (1927年の映画)",
                   "Metropolis 1927", "フリッツ・ラング, 1927年", EU_NOTE),
    "sherlock_jr": ("キートンの探偵学入門", "셜록 주니어", "Sherlock Jr.", "キートンの探偵学入門", "Sherlock Jr 1924",
                    "バスター・キートン, 1924年", EU_NOTE),
    "safety_last": ("ロイドの要心無用", "마침내 안전", "Safety Last!", "ロイドの要心無用", "Safety Last 1923",
                    "フレッド・C・ニューメイヤー, 1923年", EU_NOTE),
    "haxan": ("魔女", "헥산 (마녀)", "Häxan", "魔女 (1922年の映画)", "Häxan 1922", "ベンヤミン・クリステンセン, 1922年", EU_NOTE),
    "jekyll": ("狂へる悪魔", "지킬 박사와 하이드 씨", "Dr. Jekyll and Mr. Hyde (1920 Paramount film)", "狂へる悪魔",
               "Dr. Jekyll and Mr. Hyde 1920", "ジョン・S・ロバートソン, 1920年", EU_NOTE),
    "hunchback": ("ノートルダムのせむし男", "노트르담의 꼽추", "The Hunchback of Notre Dame (1923 film)",
                  "ノートルダムのせむし男 (1923年の映画)", "The Hunchback of Notre Dame 1923", "ウォーレス・ワースリー, 1923年", ""),
    "nanook": ("極北のナヌーク", "북극의 나누크", "Nanook of the North", "極北のナヌーク", "Nanook of the North 1922",
               "ロバート・フラハティ, 1922年", ""),
    "intolerance": ("イントレランス", "인톨러런스", "Intolerance (film)", "イントレランス", "Intolerance 1916",
                    "D・W・グリフィス, 1916年", ""),
    "immigrant": ("チャップリンの移民", "이민자", "The Immigrant (1917 film)", "チャップリンの移民", "The Immigrant 1917 Chaplin",
                  "チャールズ・チャップリン, 1917年", EU_NOTE),
    "one_week": ("キートンの文化生活一週間", "일주일", "One Week (1920 film)", "キートンの文化生活一週間", "One Week 1920 Keaton",
                 "バスター・キートン, 1920年", EU_NOTE),
    "steamboat_bill": ("キートンの蒸気船", "스팀보트 빌 주니어", "Steamboat Bill, Jr.", "キートンの蒸気船",
                       "Steamboat Bill Jr 1928", "バスター・キートン, 1928年", EU_NOTE),
    "navigator": ("キートンの海底王", "항해자", "The Navigator (1924 film)", "キートンの海底王", "The Navigator 1924 Keaton",
                  "バスター・キートン, 1924年", EU_NOTE),
    "joan_arc": ("裁かるゝジャンヌ", "잔 다르크의 수난", "The Passion of Joan of Arc", "裁かるゝジャンヌ",
                 "The Passion of Joan of Arc 1928", "カール・テオドア・ドライヤー, 1928年", EU_NOTE),
    "fantasmagorie": ("ファンタスマゴリー", "판타스마고리", "Fantasmagorie (1908 film)", "ファンタスマゴリー",
                      "Fantasmagorie 1908", "エミール・コール, 1908年", ""),
    "manoir_diable": ("悪魔の館", "악마의 성", "The House of the Devil (film)", "悪魔の館 (1896年の映画)",
                      "Le Manoir du diable 1896", "ジョルジュ・メリエス, 1896年", ""),
    "factory_exit": ("工場の出口", "공장을 나서는 노동자들", "Workers Leaving the Lumière Factory", "工場の出口",
                     "Workers Leaving the Lumière Factory", "リュミエール兄弟, 1895年", ""),
    "lusitania": ("ルシタニア号の沈没", "루시타니아호의 침몰", "The Sinking of the Lusitania", "ルシタニア号の沈没",
                  "The Sinking of the Lusitania 1918", "ウィンザー・マッケイ, 1918年", ""),
    "little_nemo": ("リトル・ニモ", "리틀 네모", "Little Nemo (1911 film)", "リトル・ニモ (1911年の映画)",
                    "Little Nemo 1911", "ウィンザー・マッケイ, 1911年", ""),
    "frankenstein": ("フランケンシュタイン", "프랑켄슈타인", "Frankenstein (1910 film)", "フランケンシュタイン (1910年の映画)",
                     "Frankenstein 1910", "J・サール・ドーリー, 1910年", ""),
    "alice_1903": ("不思議の国のアリス", "이상한 나라의 앨리스", "Alice in Wonderland (1903 film)",
                   "不思議の国のアリス (1903年の映画)", "Alice in Wonderland 1903", "セシル・ヘプワース, 1903年", ""),
    "golem": ("巨人ゴーレム", "골렘", "The Golem: How He Came into the World", "巨人ゴーレム",
              "The Golem How He Came into the World 1920", "パウル・ヴェゲナー, 1920年", ""),
    "thief_bagdad": ("バグダッドの盗賊", "바그다드의 도둑", "The Thief of Bagdad (1924 film)", "バグダッドの盗賊 (1924年の映画)",
                     "The Thief of Bagdad 1924", "ラオール・ウォルシュ, 1924年", EU_NOTE),
    "zorro": ("奇傑ゾロ", "쾌걸 조로", "The Mark of Zorro (1920 film)", "奇傑ゾロ", "The Mark of Zorro 1920",
              "フレッド・ニブロ, 1920年", ""),
    "faust": ("ファウスト", "파우스트", "Faust (1926 film)", "ファウスト (1926年の映画)", "Faust 1926 Murnau",
              "F・W・ムルナウ, 1926年", ""),
    "sunrise": ("サンライズ", "선라이즈", "Sunrise: A Song of Two Humans", "サンライズ (1927年の映画)",
                "Sunrise A Song of Two Humans 1927", "F・W・ムルナウ, 1927年", ""),
    "impossible_voyage": ("不可能な世界旅行", "불가능한 여행", "The Impossible Voyage", "不可能な世界旅行",
                          "Le Voyage à travers l'impossible 1904", "ジョルジュ・メリエス, 1904年", ""),
    "strike": ("ストライキ", "파업", "Strike (1925 film)", "ストライキ (映画)", "Strike 1925 Eisenstein",
               "セルゲイ・エイゼンシュテイン, 1925年", ""),
    "wings": ("つばさ", "날개", "Wings (1927 film)", "つばさ (1927年の映画)", "Wings 1927", "ウィリアム・A・ウェルマン, 1927年",
              EU_NOTE),
    "kobutori": ("瘤取り", "혹부리 영감", "Kobutori (1929 film)", "こぶとり爺さん", "Kobutori 1929",
                 "山本早苗, 1929年", ""),
})
# 🧸 옛날 애니메이션 (퍼블릭 도메인) — 실제 영상이 나오는 애니 쇼츠
TM_NOTE = "영상은 퍼블릭 도메인이지만 캐릭터 이름·모습은 상표로 보호될 수 있음 — 제목·썸네일에 공식 로고 사용 금지"
FILMS.update({
    "feline_follies": ("フィーライン・フォーリーズ", "펠릭스 더 캣: 고양이 소동", "Feline Follies", "フィリックス・ザ・キャット",
                       "Feline Follies 1919", "パット・サリバン／オットー・メスマー, 1919年", TM_NOTE),
    "superman_1941": ("スーパーマン (フライシャー版)", "슈퍼맨 (플라이셔판)", "Superman (1941 film)",
                      "スーパーマン (1941年のアニメ)", "Superman 1941 Fleischer", "マックス・フライシャー, 1941年",
                      "미국 퍼블릭 도메인 · " + TM_NOTE),
    "popeye_sindbad": ("ポパイとシンドバッド", "뽀빠이와 신드바드", "Popeye the Sailor Meets Sindbad the Sailor",
                       "ポパイ", "Popeye the Sailor Meets Sindbad the Sailor 1936", "デイヴ・フライシャー, 1936年",
                       "미국 퍼블릭 도메인 · " + TM_NOTE),
    "gulliver_1939": ("ガリバー旅行記", "걸리버 여행기 (1939)", "Gulliver's Travels (1939 film)",
                      "ガリバー旅行記 (1939年の映画)", "Gulliver's Travels 1939", "デイヴ・フライシャー, 1939年",
                      "미국 퍼블릭 도메인"),
    "prince_achmed": ("アクメッド王子の冒険", "아크메드 왕자의 모험", "The Adventures of Prince Achmed", "アクメッド王子の冒険",
                      "Die Abenteuer des Prinzen Achmed 1926", "ロッテ・ライニガー, 1926年", EU_NOTE),
})
# 🗡 일본 시대극 (時代劇) — 일본에서 저작권이 끝난 작품만: 감독이 1967년 이전에 사망 + 1953년 이전 공개
# (옛 저작권법 '사망 후 38년' · 공개 후 50년이 2004년 연장 전에 모두 끝남). 구로사와 아키라·이토 다이스케·
# 이나가키 히로시·기누가사 데이노스케 작품은 아직 보호 중이라 넣지 않는다. Commons 에 실제 영상이 있는 것만.
JIDAI_NOTE = "일본·미국 퍼블릭 도메인 (원래 소리는 쓰지 않음) · 유럽 일부 국가는 아직 보호 중일 수 있음"
FILMS.update({
    "ninjo_kamifusen": ("人情紙風船", "인정 종이풍선", "Humanity and Paper Balloons", "人情紙風船",
                        "Humanity and Paper Balloons 1937", "山中貞雄, 1937年", JIDAI_NOTE),
    "hyakuman_ryo": ("丹下左膳余話 百萬両の壺", "단게 사젠: 백만 냥의 항아리", "The Million Ryo Pot",
                     "丹下左膳余話 百萬両の壺", "The Million Ryo Pot 1935", "山中貞雄, 1935年", JIDAI_NOTE),
    "kochiyama": ("河内山宗俊", "고우치야마 소슌", "Kōchiyama Sōshun (film)", "河内山宗俊 (映画)",
                  "Priest of Darkness 1936", "山中貞雄, 1936年", JIDAI_NOTE),
    "jitsuroku_chushingura": ("忠魂義烈 実録忠臣蔵", "실록 주신구라 (47인의 무사)", "Chūkon giretsu: Jitsuroku Chūshingura",
                              "忠魂義烈 実録忠臣蔵", "Chūkon giretsu Jitsuroku Chūshingura 1928", "牧野省三, 1928年",
                              JIDAI_NOTE),
    "genroku_chushingura": ("元禄忠臣蔵", "겐로쿠 주신구라 (47인의 낭인)", "The 47 Ronin (1941 film)", "元禄忠臣蔵",
                            "The 47 Ronin 1941", "溝口健二, 1941年", JIDAI_NOTE),
    "zangiku": ("残菊物語", "잔국 이야기 (메이지 시대 가부키 배우)", "The Story of the Last Chrysanthemums", "残菊物語",
                "The Story of the Last Chrysanthemum 1939", "溝口健二, 1939年", JIDAI_NOTE),
})
JIDAI_FILMS = ["ninjo_kamifusen", "hyakuman_ryo", "kochiyama", "jitsuroku_chushingura", "genroku_chushingura",
               "zangiku"]
ANIME_FILMS = ["namakura", "kobutori", "gertie", "fantasmagorie", "little_nemo", "lusitania", "feline_follies",
               "superman_1941", "popeye_sindbad", "gulliver_1939", "prince_achmed"]
FILM_LIST_SIZE = 12
DEFAULT_FILM_LIST = list(FILMS)[:FILM_LIST_SIZE]


def _film_list_path(settings) -> Path:
    return Path(settings.data_dir) / "classics" / "film_list.json"


def made_works(settings, kind: str = "film") -> set[str]:
    """이미 대본을 만든 작품 키."""
    from .models import Topic, session_scope
    try:
        with session_scope(settings.db_url) as ses:
            return {t.key.removeprefix(f"classic-{kind}-")
                    for t in ses.query(Topic).filter(Topic.key.like(f"classic-{kind}-%"))}
    except Exception:  # noqa: BLE001
        return set()


def film_list(settings) -> list[str]:
    """지금 화면에 보이는 고전 영화 목록 (🔄 바꾸기 전까지 그대로)."""
    import json
    p = _film_list_path(settings)
    try:
        keys = [k for k in json.loads(p.read_text(encoding="utf-8")) if k in FILMS]
        if keys:
            return keys
    except Exception:  # noqa: BLE001
        pass
    return list(DEFAULT_FILM_LIST)


def shuffle_film_list(settings, n: int = FILM_LIST_SIZE, rng=None) -> list[str]:
    """🔄 고전 영화 목록을 다른 영화로 바꾸기: 지금 목록·이미 만든 영화를 빼고 새로 뽑는다.
    새 영화가 모자라면 이미 만든 것 → 지금 목록 순서로 채운다."""
    import json
    rng = rng or random.Random()
    now, made = set(film_list(settings)), made_works(settings, "film")
    fresh = [k for k in FILMS if k not in now and k not in made]
    old_made = [k for k in FILMS if k not in now and k in made]
    rest = [k for k in FILMS if k in now]
    picked = []
    for group in (fresh, old_made, rest):
        rng.shuffle(group)
        picked += group[: n - len(picked)]
    p = _film_list_path(settings)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(picked, ensure_ascii=False), encoding="utf-8")
    return picked

PLAN_SCHEMA = {
    "type": "object",
    "properties": {
        "title": {"type": "string"}, "title_ko": {"type": "string"}, "summary_ko": {"type": "string"},
        "hashtags": {"type": "array", "items": {"type": "string"}},
        "scenes": {"type": "array", "items": {
            "type": "object",
            "properties": {"idx": {"type": "integer"}, "narration": {"type": "string"},
                           "on_screen_text": {"type": "string"}, "focus_x": {"type": "number"},
                           "focus_y": {"type": "number"}, "zoom": {"type": "number"}, "position": {"type": "number"},
                           "visual_reason": {"type": "string"}},
            "required": ["idx", "narration", "on_screen_text", "focus_x", "focus_y", "zoom", "position",
                         "visual_reason"],
            "additionalProperties": False}},
    },
    "required": ["title", "title_ko", "summary_ko", "hashtags", "scenes"], "additionalProperties": False,
}


def catalog(kind: str) -> dict:
    return ARTWORKS if kind == "art" else FILMS


def label(kind: str, key: str, lang: str = "ko") -> str:
    w = catalog(kind)[key]
    return f"{w[1]} ({w[0]})" if lang == "ko" else w[0]


# ---------------------------------------------------------------- 위키백과 · Commons
STOP_WORDS = {"the", "a", "an", "of", "to", "in", "at", "on", "with", "and", "film", "le", "la", "les", "l", "de",
              "des", "du", "d", "un", "une", "en", "das", "der", "die", "des", "dr"}


def _words(text: str) -> list[str]:
    import unicodedata
    t = unicodedata.normalize("NFKD", text.lower())
    t = "".join(c for c in t if not unicodedata.combining(c))
    return [w for w in re.findall(r"[a-z0-9]+", t) if w not in STOP_WORDS and not re.fullmatch(r"\d{4}", w)]


def film_names(w: tuple) -> list[str]:
    """파일 이름 확인용 작품 제목들: 영어 위키 제목(괄호 빼고) · 검색어(연도 앞까지)."""
    names = [re.sub(r"\(.*?\)", "", w[2]).strip(), re.split(r"\s\d{4}\b", w[4])[0].strip()]
    return [n for n in dict.fromkeys(names) if _words(n)]


def title_matches(title: str, names: list[str]) -> bool:
    have = set(_words(re.sub(r"^File:", "", title)))
    return any(set(_words(n)) <= have for n in names)


class WikiClient:
    COMMONS = "https://commons.wikimedia.org/w/api.php"
    retry_scale = 1.0        # 테스트에서 0 으로 (기다리지 않게)

    def __init__(self, http=None):
        from .production.visuals import _Client
        self.c = _Client(http)
        self.http = self.c.http

    def page(self, lang: str, title: str, limit: int = 7000) -> dict | None:
        """문서 본문(일반 텍스트)·주소. 제목이 없으면 검색 첫 결과."""
        api = f"https://{lang}.wikipedia.org/w/api.php"
        for attempt in range(2):
            r = self.http.get(api, params={"action": "query", "format": "json", "titles": title, "redirects": 1,
                                           "prop": "extracts|info|pageimages", "explaintext": 1, "inprop": "url",
                                           "piprop": "name"})
            r.raise_for_status()
            for p in r.json().get("query", {}).get("pages", {}).values():
                if "missing" not in p and p.get("extract"):
                    return {"lang": lang, "title": p["title"], "url": p.get("fullurl") or
                            f"https://{lang}.wikipedia.org/wiki/{quote(p['title'])}",
                            "text": p["extract"][:limit], "image": p.get("pageimage", "")}
            if attempt == 0:  # 제목이 다르면 검색
                s = self.http.get(api, params={"action": "query", "format": "json", "list": "search",
                                               "srsearch": title, "srlimit": 1})
                s.raise_for_status()
                hits = s.json().get("query", {}).get("search", [])
                if not hits:
                    return None
                title = hits[0]["title"]
        return None

    def commons_image(self, filename: str, width: int = 2560) -> dict | None:
        from .production.visuals import _strip_html, commons_license_ok
        r = self.http.get(self.COMMONS, params={"action": "query", "format": "json", "titles": f"File:{filename}",
                                                "prop": "imageinfo", "iiprop": "url|extmetadata|size|mime",
                                                "iiurlwidth": width})
        r.raise_for_status()
        for p in r.json().get("query", {}).get("pages", {}).values():
            if "missing" in p or not p.get("imageinfo"):
                return None      # 위키백과에만 있는 비자유 이미지
            info = p["imageinfo"][0]
            meta = info.get("extmetadata", {})
            lic = meta.get("LicenseShortName", {}).get("value", "")
            if not commons_license_ok(lic):
                log.warning("라이선스 확인 실패로 사용 안 함: %s (%s)", filename, lic)
                return None
            return {"url": info.get("thumburl") or info.get("url"), "page": info.get("descriptionurl", ""),
                    "author": _strip_html(meta.get("Artist", {}).get("value", "")) or "unknown", "license": lic,
                    "source": "wikimedia_commons", "title": p.get("title", "")}
        return None

    def commons_videos(self, query: str, names: list[str] | None = None) -> list[dict]:
        """퍼블릭 도메인·자유 라이선스 영상 파일 (긴 것 = 전편 우선).
        names 를 주면 파일 이름에 작품 제목 낱말이 모두 들어 있는 것만 (예: '달 세계 여행' 검색에
        NASA 달 탐사 중계 영상이 섞여 나오는 것을 막음)."""
        from .production.visuals import _strip_html, commons_license_ok
        import time
        for attempt in range(4):        # Commons 가 잠깐 막으면(429) 조금 기다렸다 다시
            r = self.http.get(self.COMMONS, params={
                "action": "query", "format": "json", "generator": "search", "gsrnamespace": 6,
                "gsrsearch": f"{query} filetype:video", "gsrlimit": 15, "prop": "videoinfo",
                "viprop": "url|size|mime|extmetadata|derivatives"})
            if r.status_code not in (429, 503) or attempt == 3:
                break
            ra = r.headers.get("retry-after", "")
            time.sleep(min(int(ra) if ra.isdigit() else 10 * (attempt + 1), 60) * self.retry_scale)
        r.raise_for_status()
        out = []
        for p in r.json().get("query", {}).get("pages", {}).values():
            info = (p.get("videoinfo") or [{}])[0]
            meta = info.get("extmetadata", {})
            lic = meta.get("LicenseShortName", {}).get("value", "")
            if not info.get("url") or not commons_license_ok(lic):
                continue
            if re.search(r"trailer|予告|teaser|excerpt|clip", p.get("title", ""), re.I):
                continue
            if names and not title_matches(p.get("title", ""), names):
                log.info("작품과 관계없는 영상 제외: %s", p.get("title", ""))
                continue
            derivs = [d for d in info.get("derivatives", []) if "video/" in d.get("type", "")
                      and 300 <= int(d.get("height") or 0) <= 480]
            # webm(vp9) 우선: 같은 영화라도 360p mov(mpeg4)가 480p webm 보다 2배쯤 큼 (3시간 영화 1.5GB vs 0.8GB)
            derivs.sort(key=lambda d: ("webm" not in d.get("type", ""), int(d.get("height") or 0)))
            out.append({"url": derivs[0]["src"] if derivs else info["url"], "page": info.get("descriptionurl", ""),
                        "author": _strip_html(meta.get("Artist", {}).get("value", "")) or "unknown",
                        "license": lic, "source": "wikimedia_commons", "title": p.get("title", ""),
                        "duration": float(info.get("duration") or 0), "size": int(info.get("size") or 0)})
        out.sort(key=lambda v: -v["duration"])
        return out

    def download(self, url: str, out: Path, max_mb: float) -> Path:
        return self.c.download(url, out, max_mb)

    def download_resumable(self, url: str, part: Path, max_mb: float, tries: int = 12, wait=None) -> Path:
        """큰 영화 파일 받기: 서버가 중간에 연결을 끊어도(peer closed connection) 받은 곳부터 이어 받는다.
        .part 파일이 남아 있으면 다음 실행에서도 이어 받는다."""
        import time
        import httpx
        wait = wait or time.sleep
        total = None
        for attempt in range(1, tries + 1):
            have = part.stat().st_size if part.exists() else 0
            if total and have >= total:
                return part
            headers = {"Range": f"bytes={have}-"} if have else {}
            try:
                with self.http.stream("GET", url, headers=headers, timeout=httpx.Timeout(60, connect=30)) as r:
                    if r.status_code == 416:          # 이미 다 받음
                        return part
                    r.raise_for_status()
                    if have and r.status_code != 206:  # 이어 받기를 지원 안 하면 처음부터
                        have = 0
                    rng = r.headers.get("content-range", "")
                    total = int(rng.rsplit("/", 1)[1]) if "/" in rng and rng.rsplit("/", 1)[1].isdigit() else \
                        (have + int(r.headers.get("content-length", 0)) or None)
                    if total and total > max_mb * 1024 * 1024:
                        raise ValueError(f"파일이 너무 큼 ({total / 1e6:.0f}MB > {max_mb}MB): {url}")
                    with open(part, "ab" if have else "wb") as f:
                        last_log = time.time()
                        for chunk in r.iter_bytes(1 << 16):
                            f.write(chunk)
                            if time.time() - last_log > 10 and total:
                                last_log = time.time()
                                log.info("영화 파일 받는 중 %.0f / %.0fMB", f.tell() / 1e6, total / 1e6)
                size = part.stat().st_size
                if not total or size >= total:
                    return part
                log.warning("연결이 끊겼습니다 (%.0f / %.0fMB) → 이어 받기", size / 1e6, total / 1e6)
            except (httpx.TransportError, httpx.RemoteProtocolError) as e:
                size = part.stat().st_size if part.exists() else 0
                log.warning("영화 파일 받기 중 연결 끊김 (%d/%d회, %.0fMB 받음): %s → %d초 뒤 이어 받기",
                            attempt, tries, size / 1e6, str(e)[:120], min(5 * attempt, 30))
            except httpx.HTTPStatusError as e:
                if e.response.status_code not in (429, 500, 502, 503, 504):
                    raise
                log.warning("서버 혼잡(%s) → 잠시 뒤 이어 받기", e.response.status_code)
            wait(min(5 * attempt, 30))
        raise RuntimeError(f"영화 파일을 끝까지 받지 못했습니다 ({tries}번 이어 받기 시도). 인터넷 연결을 확인하고 "
                           "다시 실행하면 받은 곳부터 이어서 받습니다.")


def gather_sources(wiki: WikiClient, en_title: str, ja_title: str) -> list[dict]:
    pages = []
    for lang, title in (("ja", ja_title), ("en", en_title)):
        if not title:
            continue
        try:
            p = wiki.page(lang, title)
        except Exception as e:  # noqa: BLE001
            log.warning("위키백과(%s) 읽기 실패 %s: %s", lang, title, e)
            p = None
        if p:
            pages.append(p)
    if not pages:
        raise RuntimeError("위키백과 문서를 읽지 못했습니다 (인터넷 연결을 확인하세요)")
    return pages


# ---------------------------------------------------------------- 화면 준비
def target_size(style: str) -> tuple[int, int]:
    return (1920, 1080) if style == "frame" else (1080, 1920)


def crop_focus(img, x: float, y: float, zoom: float, size: tuple[int, int]):
    """그림에서 (x, y) 를 중심으로 zoom 배 확대한 부분 (화면 비율 유지). zoom≈1 이면 그림 전체(빈 곳은 흐린 배경)."""
    from PIL import Image
    from .production.visuals import fit_with_blur
    img = img.convert("RGB")
    if zoom <= 1.05:
        return fit_with_blur(img, size)
    W, H = img.size
    aspect = size[0] / size[1]
    bw, bh = (W, W / aspect) if W / H < aspect else (H * aspect, H)   # 그림 안에 들어가는 가장 큰 상자
    bw, bh = bw / zoom, bh / zoom
    cx = min(max(x * W, bw / 2), W - bw / 2)
    cy = min(max(y * H, bh / 2), H - bh / 2)
    box = (int(cx - bw / 2), int(cy - bh / 2), int(cx + bw / 2), int(cy + bh / 2))
    return img.crop(box).resize(size, Image.LANCZOS)


def keyframe_times(film: Path) -> list[float]:
    """키프레임(대부분 장면이 바뀌는 곳) 시각 목록 — 키프레임만 읽어서 빠름."""
    from .tools import run_text, tool
    proc = run_text([tool("ffmpeg"), "-hide_banner", "-skip_frame", "nokey", "-i", str(film), "-vf", "showinfo",
                     "-an", "-f", "null", "-"])
    return sorted({round(float(t), 2) for t in re.findall(r"pts_time:([\d.]+)", proc.stderr or "")})


def pick_starts(positions: list[float], lengths: list[float], duration: float, cuts: list[float],
                taken: list[tuple] = ()) -> list[float]:
    """AI 가 고른 위치(0~1)에 가장 가까운 장면 전환점에서 시작, 서로 겹치지 않게. taken: 이미 쓴 구간."""
    lo, out, used = duration * 0.03, [], list(taken)
    for p, L in zip(positions, lengths):
        hi = max(lo, duration - L - duration * 0.02)
        want = min(max(p * duration, lo), hi)
        cands = [c for c in cuts if lo <= c <= hi and abs(c - want) <= max(duration * 0.08, 5)] or [want]
        free = [c for c in sorted(cands, key=lambda c: abs(c - want))
                if all(c >= e or c + L <= s for s, e in used)]
        if free:
            start = free[0]
        else:  # 원하는 곳이 이미 쓰였으면 앞 구간이 끝난 바로 뒤 (가까운 장면 전환점)
            after = max(e for s, e in used if not (want >= e or want + L <= s))
            nxt = [c for c in cuts if after <= c <= hi and c - after <= max(duration * 0.08, 5)]
            start = min(nxt[0] if nxt else after, hi)
        start = round(start, 2)
        if duration < sum(lengths):  # 아주 짧은 영화: 겹쳐도 됨
            start = round(min(max(want, 0), max(duration - L, 0)), 2)
        used.append((start, start + L))
        out.append(start)
    return out


# 편집 기준 (편집 프롬프트에서 이 프로그램이 할 수 있는 부분):
#  - 샷 길이와 글자 교체 간격은 따로: 한 장면(=자막 몇 덩어리) 안에서도 영화 샷은 짧게 바뀐다
#  - 인트로(첫 장면)는 가장 화려하게: 짧은 샷 + 서로 다른 전환 3종
#  - 같은 영화 안 샷↔샷은 컷, 장면(그림)↔장면은 매번 다른 전환 (producer 에서)
SHOT_SEC = 3.0          # 본문 샷 길이 목표
INTRO_SHOT_SEC = 1.4    # 인트로 샷 길이 (빠르게)
INTRO_TRANSITIONS = ["zoomin", "pixelize", "slideleft", "circleopen"]
INTRO_XFADE = 0.3


def plan_shots(start: float, length: float, cuts: list[float], duration: float, intro: bool = False) -> list[tuple]:
    """장면 하나를 짧은 샷 여러 개로: 다음 샷은 앞 샷 뒤로 조금 건너뛴 장면 전환점에서 (몽타주)."""
    target = INTRO_SHOT_SEC if intro else SHOT_SEC
    n = max(1, round(length / target))
    if intro:
        n = min(n, len(INTRO_TRANSITIONS))     # 인트로 전환이 겹치지 않게 (최대 4샷 = 전환 3종)
    each = length / n
    shots, s = [], start
    for k in range(n):
        if k:
            want = s + each * 1.8
            nxt = [c for c in cuts if want <= c <= want + each * 2]
            s = nxt[0] if nxt else want
        s = round(min(max(s, 0), max(duration - each - 0.1, 0)), 2)
        if shots and s < shots[-1][0] + shots[-1][1] * 0.9:   # 영화 끝에 닿으면 같은 샷을 반복하지 않고 샷 수를 줄임
            k_left = n - len(shots)
            shots = [(a, round(b + each * k_left / len(shots), 3)) for a, b in shots]
            break
        shots.append((s, round(each, 3)))
    return shots


def _fit_chain(size: tuple[int, int], fill: bool = False) -> tuple[str, int, int]:
    """fill: 흐린 배경 없이 자리를 꽉 채우게 잘라냄 (🔁 루프 쇼츠: 화면 대부분이 영화 장면)."""
    if fill:   # 이미 가벼운 크기로 받음
        w, h = size[0] // 2 * 2, size[1] // 2 * 2
        return (f"scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h},setsar=1,fps=30,format=yuv420p",
                w, h)
    w, h = size[0] * 2 // 3 // 2 * 2, size[1] * 2 // 3 // 2 * 2   # 1280x720 / 720x1280 로 가볍게
    return (f"split[a][b];[a]scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h},boxblur=20[bg];"
            f"[b]scale={w}:{h}:force_original_aspect_ratio=decrease[fg];[bg][fg]overlay=(W-w)/2:(H-h)/2,setsar=1,"
            f"fps=30,format=yuv420p"), w, h


def cut_clip(film: Path, start: float, length: float, out: Path, size: tuple[int, int], fill: bool = False) -> Path:
    """구간 자르기 + 화면 비율에 맞게 (남는 곳은 흐린 배경, fill 이면 꽉 채워 자름), 원래 소리 제거."""
    from .production.composer import run_ffmpeg
    chain, _, _ = _fit_chain(size, fill)
    run_ffmpeg(["-ss", f"{start:.2f}", "-i", str(film), "-t", f"{length:.2f}", "-filter_complex", f"[0:v]{chain}[v]",
                "-map", "[v]", "-an", "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", str(out)])
    return out


def cut_scene(film: Path, shots: list[tuple], out: Path, size: tuple[int, int], intro: bool = False,
              fill: bool = False) -> dict:
    """샷 여러 개를 한 장면 클립으로. 본문은 컷, 인트로는 서로 다른 전환."""
    from .production.composer import run_ffmpeg
    chain, _, _ = _fit_chain(size, fill)
    if len(shots) == 1:
        cut_clip(film, shots[0][0], shots[0][1], out, size, fill)
        return {"shots": shots, "transitions": []}
    d = INTRO_XFADE if intro else 0
    args, fc = [], []
    for i, (s, L) in enumerate(shots):
        args += ["-ss", f"{s:.2f}", "-t", f"{L + (d if i else 0):.3f}", "-i", str(film)]
        fc.append(f"[{i}:v]{chain},settb=AVTB[s{i}]")
    trans = []
    if intro:
        last, acc = "s0", shots[0][1]
        for i in range(1, len(shots)):
            t = INTRO_TRANSITIONS[(i - 1) % len(INTRO_TRANSITIONS)]
            trans.append(t)
            fc.append(f"[{last}][s{i}]xfade=transition={t}:duration={d}:offset={acc - d:.3f}[x{i}]")
            last, acc = f"x{i}", acc + shots[i][1]
        fc.append(f"[{last}]null[v]")
    else:
        fc.append("".join(f"[s{i}]" for i in range(len(shots))) + f"concat=n={len(shots)}:v=1:a=0[v]")
        trans = ["cut"] * (len(shots) - 1)
    run_ffmpeg([*args, "-filter_complex", ";".join(fc), "-map", "[v]", "-an", "-c:v", "libx264", "-preset",
                "veryfast", "-crf", "20", str(out)])
    return {"shots": shots, "transitions": trans}


def loop_film_scenes(film: Path, scenes: list[dict], lengths: list[float], duration: float, cuts: list[float],
                     work: Path, size: tuple[int, int], meta: dict) -> list[dict]:
    """🔁 루프 쇼츠 영화 장면: 1번 = 가장 강렬한 장면부터 한 번에 이어서 (0초에 실제 장면),
    마지막 = 1번 바로 앞 구간 (끝 화면이 그대로 첫 화면으로 이어져 반복 재생이 붙음), 가운데 = 단서 대목 몽타주.
    마지막 장면은 producer 가 클립의 **끝** 부분을 쓰므로 1번 시작 시각에서 정확히 끝난다."""
    n = len(scenes)
    first_len, last_len = lengths[0], lengths[-1]
    # 1번 시작 = AI 가 고른 위치에 가장 가까운 장면 전환점 (0초가 정확히 그 샷의 시작)
    want = float(scenes[0].get("position") or 0.5) * duration
    lo, hi = min(last_len, duration), max(duration - 1.0, last_len)
    cands = [c for c in cuts if lo <= c <= hi and abs(c - want) <= max(duration * 0.08, 5)]
    s1 = round(min(cands, key=lambda c: abs(c - want)) if cands else min(max(want, lo), hi), 2)
    s0 = round(max(s1 - last_len, 0), 2)
    last_len = s1 - s0
    first_len = max(min(first_len, duration - s1), 1.0)
    starts = [s0] + pick_starts([float(sc.get("position") or i / n) for i, sc in enumerate(scenes[1:-1], 1)],
                                [L * 1.9 for L in lengths[1:-1]], duration, cuts, taken=[(s0, s1 + first_len)])
    out = [None] * n
    cut_clip(film, s1, first_len, work / "scene_01.mp4", size, fill=True)
    out[0] = {**meta, "kind": "video", "path": str(work / "scene_01.mp4"), "clip_start": s1,
              "shots": [(s1, first_len)], "inner_transitions": []}
    for i in range(1, n - 1):
        shots = plan_shots(starts[i], lengths[i], cuts, duration)
        info = cut_scene(film, shots, work / f"scene_{i + 1:02d}.mp4", size, fill=True)
        out[i] = {**meta, "kind": "video", "path": str(work / f"scene_{i + 1:02d}.mp4"), "clip_start": starts[i],
                  "shots": info["shots"], "inner_transitions": info["transitions"]}
    cut_clip(film, s0, last_len, work / f"scene_{n:02d}.mp4", size, fill=True)
    out[-1] = {**meta, "kind": "video", "path": str(work / f"scene_{n:02d}.mp4"), "clip_start": s0,
               "shots": [(s0, last_len)], "inner_transitions": [], "loop_into_first": True}
    return out


# ---------------------------------------------------------------- 대본
def plan(llm, kind: str, key: str, pages: list[dict], lang: str, target_chars: int, n_scenes: int = 6,
         hook_seconds: int = 0, loop_settings=None) -> dict:
    """hook_seconds > 0 이면 ⚡ 결과 먼저 쇼츠 규칙으로, loop_settings 를 주면 🔁 반복 루프 쇼츠 규칙으로."""
    w = catalog(kind)[key]
    info = "\n\n".join(f"[위키백과 {p['lang']}: {p['title']}] {p['url']}\n{p['text'][:3500]}" for p in pages)
    prompt = load_prompt(
        "classic_highlight", kind="명화(그림)" if kind == "art" else "고전 영화(무성영화 포함)",
        work=f"{w[0]} / {w[1]} / {w[2]} — {w[-2] if kind == 'film' else w[4]}",
        language="일본어" if lang == "ja" else "한국어", chars=target_chars, min_chars=int(target_chars * 0.85),
        max_chars=int(target_chars * 1.08), scenes=n_scenes, info=info,
        focus_rule=("각 장면의 focus_x·focus_y(0~1, 그림 왼쪽 위가 0,0)·zoom(1~3) 으로 그 장면에서 이야기하는 그림 속 부분을 "
                    "가리킨다. 1번 장면은 그림 전체(zoom 1), 나머지는 해설하는 인물·사물 쪽으로 확대(zoom 1.6~2.6). "
                    "position 은 0") if kind == "art" else
                   ("각 장면의 position(0~1)은 그 장면에서 이야기하는 대목이 영화 전체 길이 중 어디쯤인지 (처음 0, 끝 1). "
                    "2번 장면부터는 줄거리 순서대로 커지게. 1번(훅) 장면은 영화에서 가장 강렬하고 유명한 장면의 위치. "
                    "focus_x·focus_y 0.5, zoom 1"),
        tone="です・ます調" if lang == "ja" else "해요체(~해요, ~이에요)")
    schema = PLAN_SCHEMA
    if loop_settings is not None:
        from . import loop as LP
        prompt += LP.rules(kind, lang, loop_settings, target_chars)
        data, _ = llm.complete_json(prompt, schema=LP.extend_schema(PLAN_SCHEMA))
        return LP.finish(data, loop_settings)
    if hook_seconds:
        from . import hook as H
        prompt += H.rules(lang, hook_seconds, target_chars)
        schema = H.extend_schema(PLAN_SCHEMA)
    data, _ = llm.complete_json(prompt, schema=schema)
    if hook_seconds:
        from . import hook as H
        data = H.finish_script(data)
    return data


def make_classic(kind: str = "art", key: str = "", lang: str = "ja", settings=None, wiki: WikiClient | None = None,
                 produce_now: bool = True, llm=None, hook: bool | None = None, loop: bool = False) -> dict:
    """작품 하나로 하이라이트 대본을 만들고(바로 제작 또는 검토 대기) 결과 dict 반환.
    loop: 🔁 반복 루프 쇼츠 (20~30초 · 0초 실제 장면 · 질문 하나·답은 끝 2초 · 끝→처음 이어짐 · 질문 한 줄 템플릿)"""
    from PIL import Image
    from .config import get_settings
    from .context import RunContext
    from .models import Script, Topic
    from .pipeline import next_batch
    from .writing.script_writer import normalize_script, source_details
    base = settings or get_settings()
    cat = catalog(kind)
    profile = "japan" if lang == "ja" else "general"
    name = next_batch(base, profile=profile, suffix="art" if kind == "art" else "film")
    wiki = wiki or WikiClient()
    with RunContext(name, base, llm=llm) as ctx:
        s = ctx.settings
        if not key:  # 추천: 아직 안 만든 작품 중 하나 (영화는 지금 보이는 목록 안에서)
            done = {t.key for t in ctx.session.query(Topic).filter(Topic.key.like(f"classic-{kind}-%"))}
            pool = film_list(base) if kind == "film" else list(cat)
            left = [k for k in pool if f"classic-{kind}-{k}" not in done] or pool
            key = random.choice(left)
        if key not in cat:
            raise KeyError(f"목록에 없는 작품: {key}")
        w = cat[key]
        pages = gather_sources(wiki, w[2], w[3])
        work = ctx.run_dir / "classics" / key
        work.mkdir(parents=True, exist_ok=True)
        size = target_size(s.production.style)
        hook = False if loop else (s.script.hook_mode if hook is None else hook)   # ⚡ 결과 먼저 쇼츠
        if loop:
            from . import loop as LP
            size = LP.media_size(tuple(s.production.resolution))
            target = LP.target_chars(s)
            data = plan(ctx.llm, kind, key, pages, lang, target, n_scenes=LP.scene_count(s.script.loop_seconds),
                        loop_settings=s)
        elif hook:
            from . import hook as H
            target = H.target_chars(s)
            data = plan(ctx.llm, kind, key, pages, lang, target, n_scenes=7, hook_seconds=s.script.hook_seconds)
        else:
            target = int(s.script.target_chars_ko * 0.9)
            data = plan(ctx.llm, kind, key, pages, lang, target)
        scenes = [sc for sc in data.get("scenes", []) if sc.get("narration")][:8]
        if not scenes:
            raise RuntimeError("AI 가 해설 대본을 만들지 못했습니다")
        lengths = [max(len(re.sub(r"\s", "", sc["narration"])) / s.script.chars_per_second * 1.25 + 1.5, 5)
                   for sc in scenes]
        visuals = []
        if kind == "art":
            filename = next((p["image"] for p in pages if p.get("image")), "")
            info = wiki.commons_image(filename) if filename else None
            if not info:
                raise RuntimeError("이 작품의 퍼블릭 도메인 그림 파일을 찾지 못했습니다 (Commons 에 없음)")
            src = wiki.download(info["url"], work / "painting.jpg", 60)
            img = Image.open(src)
            for i, sc in enumerate(scenes, 1):
                out = work / f"scene_{i:02d}.jpg"
                full = i == 1 or (loop and i == len(scenes))   # 🔁 루프: 끝 장면도 그림 전체 → 첫 장면으로 이어짐
                z = 1.0 if full else min(max(float(sc.get("zoom") or 2), 1.0), 3.2)
                crop_focus(img, float(sc.get("focus_x", .5)), float(sc.get("focus_y", .5)), z, size).save(out,
                                                                                                         quality=92)
                visuals.append({**info, "kind": "image", "path": str(out)})
        else:
            names = film_names(w)
            vids = wiki.commons_videos(w[4], names)
            if not vids and names and names[0] != w[4]:
                vids = wiki.commons_videos(names[0], names)
            if not vids:
                raise RuntimeError(f"Wikimedia Commons 에서 '{w[0]}' 영상 파일을 찾지 못했습니다")
            cache = base.data_dir / "classics" / "films"
            cache.mkdir(parents=True, exist_ok=True)
            film, v, errors = None, None, []
            for cand in vids[:4]:
                import hashlib
                tag = hashlib.sha1(cand["url"].encode()).hexdigest()[:8]   # 파일마다 다른 이름 (다른 영상에 이어 붙지 않게)
                f = cache / f"{key}-{tag}{Path(cand['url'].split('?')[0]).suffix or '.webm'}"
                if not f.exists() or f.stat().st_size < 1000:
                    log.info("영화 파일 받는 중: %s (%s)", cand["title"], cand["url"])
                    part = f.with_suffix(f.suffix + ".part")
                    try:
                        wiki.download_resumable(cand["url"], part, 900)
                    except ValueError as e:          # 너무 큰 파일 → 다음 후보
                        log.warning("%s → 다른 파일을 찾습니다", e)
                        errors.append(str(e))
                        continue
                    part.replace(f)
                film, v = f, cand
                break
            if film is None:
                raise RuntimeError("영화 파일이 모두 너무 커서 받지 않았습니다: " + " / ".join(errors))
            from .production.composer import probe
            try:
                dur = probe(film)["duration"] or v["duration"]   # 실제 파일 길이 (Commons 정보는 틀릴 수 있음)
            except Exception:  # noqa: BLE001
                dur = v["duration"]
            cuts = keyframe_times(film)
            meta_v = {k: v[k] for k in ("url", "page", "author", "license", "source", "title")}
            if loop and len(scenes) >= 2:
                visuals = loop_film_scenes(film, scenes, lengths, dur, cuts, work, size, meta_v)
            else:
                # 샷을 건너뛰며 쓰므로 장면이 차지하는 영화 구간은 길이의 약 2배
                starts = pick_starts([float(sc.get("position") or i / len(scenes)) for i, sc in enumerate(scenes)],
                                     [L * 1.9 for L in lengths], dur, cuts)
                for i, (st_, L) in enumerate(zip(starts, lengths), 1):
                    shots = plan_shots(st_, L, cuts, dur, intro=i == 1)
                    info = cut_scene(film, shots, work / f"scene_{i:02d}.mp4", size, intro=i == 1)
                    visuals.append({**meta_v, "kind": "video", "path": str(work / f"scene_{i:02d}.mp4"),
                                    "clip_start": st_, "shots": info["shots"],
                                    "inner_transitions": info["transitions"]})
        sources = [p["url"] for p in pages]
        research = {"sources": [{"url": p["url"], "title": p["title"], "publisher": "Wikipedia",
                                 "published_date": "", "facts": []} for p in pages],
                    "articles": [], "confidence": "user"}
        script = {"title": data.get("title") or w[0], "hashtags": data.get("hashtags", []), "estimated_seconds": 0,
                  "scenes": [{"idx": i, "narration": sc["narration"], "on_screen_text": sc.get("on_screen_text", ""),
                              "visual_query": "", "visual_subject": "", "seconds": 0, "fixed_visual": vis,
                              "visual_reason": sc.get("visual_reason", ""),
                              **({k: sc.get(k) for k in ("emoji", "highlight", "pointer", "pointer_x", "pointer_y")}
                                 if hook else {})}
                             for i, (sc, vis) in enumerate(zip(scenes, visuals), 1)],
                  "sources": sources, "risk_notes": f"{'명화' if kind == 'art' else '고전 영화'} 하이라이트 · {w[-1] if kind == 'film' else ''}".strip(" ·"),
                  "title_ko": data.get("title_ko", ""), "summary_ko": data.get("summary_ko", ""),
                  "classic": {"kind": kind, "key": key, "work": w[0], "work_ko": w[1]},
                  # 편집 기준: 장면 사이 전환(매번 다른 종류)+효과음, 끝 화면 1.8초 유지, 최종 음량 -15 LUFS, 편집노트
                  "edit": {"transitions": True, "xfade": 0.4, "tail": 0.8 if hook else 1.8, "loudness": -15.0,
                           "notes": True}}
        if hook:
            script["hook"] = True
        if loop:
            from . import loop as LP
            script["loop"] = {"question": data.get("question", ""), "answer": data.get("answer", "")}
            script["edit"] = LP.edit_settings()
            script["risk_notes"] = "🔁 반복 루프 쇼츠 · " + script["risk_notes"]
        topic_key = f"classic-{kind}-{key}"
        script = normalize_script(script, topic_key, s.script.chars_per_second, set(sources))
        from .writing.script_writer import ensure_cta
        script = normalize_script(ensure_cta(script, s.script), topic_key, s.script.chars_per_second, set(sources))
        script["source_details"] = source_details(script, research)
        flags = ["length"] if script["estimated_seconds"] > s.script.max_seconds * s.production.max_tts_speed else []
        t = Topic(run_id=ctx.run.id, key=topic_key, title=f"{w[0]} ({w[1]})", summary=script["summary_ko"],
                  score=100, research=research, confidence="user", status="checked")
        ctx.session.add(t)
        ctx.session.flush()
        go = produce_now and not flags
        row = Script(topic_id=t.id, version=1, json=script, char_count=script["char_count"],
                     est_seconds=script["estimated_seconds"], risk_flags=flags,
                     approval_status="approved" if go else "pending_review",
                     reviewer_note=("명화" if kind == "art" else "고전 영화") + " 하이라이트")
        ctx.session.add(row)
        ctx.set_status("pending_review")
        ctx.session.commit()
        return {"run": name, "script_id": row.id, "title": script["title"], "title_ko": script["title_ko"],
                "work": label(kind, key), "seconds": script["estimated_seconds"], "approved": go, "flags": flags,
                "note": w[-1] if kind == "film" else "", "key": key, "format": "loop" if loop else
                ("hook" if hook else "standard"), "question": data.get("question", "") if loop else ""}
