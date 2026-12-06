"""⚽ 일본 축구 명경기 복기 쇼츠 — 실제 사진·영상이 있는 경기만 자동으로.

흐름 (사람 손 없이):
  1. 일본이 뛴 명경기 목록(MATCHES)에서 아직 안 만든 경기를 고른다
  2. Wikimedia Commons 에서 그 경기에서 찍힌 사진·영상을 찾는다
     - 자유 라이선스(CC BY / BY-SA / 퍼블릭 도메인)만. NC·ND·라이선스 없음은 버림
     - 그 경기 분류(Category)에 들어 있거나, 설명에 두 팀 이름 + 경기 날짜(연도)가 있는 파일만 (다른 경기 사진이 섞이지 않게)
  3. **사진·영상이 모자라면 그 경기는 건너뛰고 다음 경기** → 실제 사진·영상 없는 영상은 만들지 않는다
  4. 위키백과 경기 기록 + 아래 골 기록으로 ⚡ 결과 먼저 대본 → 장면마다 실제 영상(우선)·사진을 배정
  5. 사진은 장면마다 다른 부분을 확대 + 촬영자·라이선스 표기, 영상은 구간을 잘라 원래 소리 없이 사용

중계 영상(방송사 저작권)·게티 등 언론사 사진은 쓰지 않는다.
"""
from __future__ import annotations

import json
import logging
import random
import re
import time
from pathlib import Path

from .config import load_prompt

log = logging.getLogger(__name__)
COMMONS = "https://commons.wikimedia.org/w/api.php"

# key: 경기 정보. opp = 상대 팀 이름(파일 설명에서 찾을 낱말들, 영어 우선), goals = 참고 골 기록 (위키백과와 대조)
MATCHES: dict[str, dict] = {
    "bel2018": dict(ja="ロストフの14秒 日本 2-3 ベルギー", ko="로스토프의 14초 · 일본 2-3 벨기에", date="2018-07-02",
                    comp="2018 FIFAワールドカップ ラウンド16", opp=["Belgium", "ベルギー", "België", "Belgique"],
                    wiki_ja="ロストフの14秒", wiki_en="Belgium v Japan (2018 FIFA World Cup)",
                    goals=["48' 原口元気 (日本)", "52' 乾貴士 (日本)", "69' フェルトンゲン (ベルギー)", "74' フェライニ (ベルギー)",
                           "90+4' シャドリ (ベルギー)"]),
    "col2018": dict(ja="日本 2-1 コロンビア", ko="일본 2-1 콜롬비아", date="2018-06-19", comp="2018 FIFAワールドカップ グループH",
                    opp=["Colombia", "コロンビア"], wiki_ja="2018 FIFAワールドカップ・グループH",
                    wiki_en="2018 FIFA World Cup Group H",
                    goals=["3' C・サンチェス退場 (コロンビア)", "6' 香川真司 PK (日本)", "39' キンテーロ FK (コロンビア)",
                           "73' 大迫勇也 (日本)"]),
    "sen2018": dict(ja="日本 2-2 セネガル", ko="일본 2-2 세네갈", date="2018-06-24", comp="2018 FIFAワールドカップ グループH",
                    opp=["Senegal", "セネガル", "Sénégal"], wiki_ja="2018 FIFAワールドカップ・グループH",
                    wiki_en="2018 FIFA World Cup Group H",
                    goals=["11' マネ (セネガル)", "34' 乾貴士 (日本)", "71' ワゲ (セネガル)", "78' 本田圭佑 (日本)"]),
    "pol2018": dict(ja="日本 0-1 ポーランド", ko="일본 0-1 폴란드", date="2018-06-28", comp="2018 FIFAワールドカップ グループH",
                    opp=["Poland", "ポーランド", "Polska"], wiki_ja="2018 FIFAワールドカップ・グループH",
                    wiki_en="2018 FIFA World Cup Group H", goals=["59' ベドナレク (ポーランド)"]),
    "ger2022": dict(ja="ドーハの歓喜 日本 2-1 ドイツ", ko="도하의 환희 · 일본 2-1 독일", date="2022-11-23",
                    comp="2022 FIFAワールドカップ グループE", opp=["Germany", "ドイツ", "Deutschland"],
                    wiki_ja="2022 FIFAワールドカップ・グループE", wiki_en="2022 FIFA World Cup Group E",
                    goals=["33' ギュンドアン PK (ドイツ)", "75' 堂安律 (日本)", "83' 浅野拓磨 (日本)"]),
    "esp2022": dict(ja="日本 2-1 スペイン", ko="일본 2-1 스페인", date="2022-12-01", comp="2022 FIFAワールドカップ グループE",
                    opp=["Spain", "スペイン", "España"], wiki_ja="2022 FIFAワールドカップ・グループE",
                    wiki_en="2022 FIFA World Cup Group E",
                    goals=["11' モラタ (スペイン)", "48' 堂安律 (日本)", "51' 田中碧 (日本)"]),
    "cro2022": dict(ja="日本 1-1 クロアチア (PK 1-3)", ko="일본 1-1 크로아티아 (승부차기 1-3)", date="2022-12-05",
                    comp="2022 FIFAワールドカップ ラウンド16", opp=["Croatia", "クロアチア", "Hrvatska", "Kroatien", "Croatie"],
                    wiki_ja="2022 FIFAワールドカップ・決勝トーナメント", wiki_en="2022 FIFA World Cup knockout stage",
                    goals=["43' 前田大然 (日本)", "55' ペリシッチ (クロアチア)", "PK戦 1-3"]),
    "cri2022": dict(ja="日本 0-1 コスタリカ", ko="일본 0-1 코스타리카", date="2022-11-27", comp="2022 FIFAワールドカップ グループE",
                    opp=["Costa Rica", "コスタリカ"], wiki_ja="2022 FIFAワールドカップ・グループE",
                    wiki_en="2022 FIFA World Cup Group E", goals=["81' フレール (コスタリカ)"]),
    "den2010": dict(ja="日本 3-1 デンマーク", ko="일본 3-1 덴마크", date="2010-06-24", comp="2010 FIFAワールドカップ グループE",
                    opp=["Denmark", "デンマーク", "Danmark", "Dänemark", "Daenemark"], wiki_ja="2010 FIFAワールドカップ・グループE",
                    wiki_en="2010 FIFA World Cup Group E",
                    goals=["17' 本田圭佑 FK (日本)", "30' 遠藤保仁 FK (日本)", "81' トマソン (デンマーク)",
                           "87' 岡崎慎司 (日本)"]),
    "cmr2010": dict(ja="日本 1-0 カメルーン", ko="일본 1-0 카메룬", date="2010-06-14", comp="2010 FIFAワールドカップ グループE",
                    opp=["Cameroon", "カメルーン", "Cameroun"], wiki_ja="2010 FIFAワールドカップ・グループE",
                    wiki_en="2010 FIFA World Cup Group E", goals=["39' 本田圭佑 (日本)"]),
    "par2010": dict(ja="日本 0-0 パラグアイ (PK 3-5)", ko="일본 0-0 파라과이 (승부차기 3-5)", date="2010-06-29",
                    comp="2010 FIFAワールドカップ ラウンド16", opp=["Paraguay", "パラグアイ"],
                    wiki_ja="2010 FIFAワールドカップ・決勝トーナメント", wiki_en="2010 FIFA World Cup knockout stage",
                    goals=["0-0 (延長まで)", "PK戦 3-5"]),
    "bel2002": dict(ja="日本 2-2 ベルギー (日韓W杯)", ko="일본 2-2 벨기에 (한일 월드컵)", date="2002-06-04",
                    comp="2002 FIFAワールドカップ グループH", opp=["Belgium", "ベルギー", "België", "Belgique"],
                    wiki_ja="2002 FIFAワールドカップ・グループH", wiki_en="2002 FIFA World Cup Group H",
                    goals=["57' ヴィルモッツ (ベルギー)", "59' 鈴木隆行 (日本)", "67' 稲本潤一 (日本)",
                           "75' ファン・デル・ハイデン (ベルギー)"]),
    "rus2002": dict(ja="日本 1-0 ロシア (W杯初勝利)", ko="일본 1-0 러시아 (월드컵 첫 승)", date="2002-06-09",
                    comp="2002 FIFAワールドカップ グループH", opp=["Russia", "ロシア"],
                    wiki_ja="2002 FIFAワールドカップ・グループH", wiki_en="2002 FIFA World Cup Group H",
                    goals=["51' 稲本潤一 (日本)"]),
    "civ2014": dict(ja="日本 1-2 コートジボワール", ko="일본 1-2 코트디부아르", date="2014-06-14",
                    comp="2014 FIFAワールドカップ グループC", opp=["Ivory Coast", "Côte d'Ivoire", "コートジボワール"],
                    wiki_ja="2014 FIFAワールドカップ・グループC", wiki_en="2014 FIFA World Cup Group C",
                    goals=["16' 本田圭佑 (日本)", "64' ボニー (コートジボワール)", "66' ジェルビーニョ (コートジボワール)"]),
    "swe1936": dict(ja="ベルリンの奇跡 日本 3-2 スウェーデン", ko="베를린의 기적 · 일본 3-2 스웨덴", date="1936-08-04",
                    comp="1936年 ベルリンオリンピック サッカー1回戦", opp=["Sweden", "スウェーデン", "Sverige"],
                    wiki_ja="ベルリンの奇跡", wiki_en="Football at the 1936 Summer Olympics",
                    goals=["前半 スウェーデン 2点先制", "49' 川本泰三 (日本)", "62' 右近徳太郎 (日本)", "85' 松永行 (日本)"]),
    "mex1968": dict(ja="メキシコ五輪 銅メダル 日本 2-0 メキシコ", ko="멕시코 올림픽 동메달 · 일본 2-0 멕시코",
                    date="1968-10-24", comp="1968年 メキシコシティオリンピック 3位決定戦", opp=["Mexico", "メキシコ", "México"],
                    wiki_ja="メキシコシティオリンピックにおけるサッカー競技", wiki_en="Football at the 1968 Summer Olympics",
                    goals=["20' 釜本邦茂 (日本)", "40' 釜本邦茂 (日本)"]),
    "irq1993": dict(ja="ドーハの悲劇 日本 2-2 イラク", ko="도하의 비극 · 일본 2-2 이라크", date="1993-10-28",
                    comp="1994 FIFAワールドカップ・アジア最終予選", opp=["Iraq", "イラク"], wiki_ja="ドーハの悲劇",
                    wiki_en="Agony of Doha",
                    goals=["5' 三浦知良 (日本)", "55' イラク同点", "69' 中山雅史 (日本)", "90+1' イラク同点"]),
    "irn1997": dict(ja="ジョホールバルの歓喜 日本 3-2 イラン", ko="조호르바루의 환희 · 일본 3-2 이란", date="1997-11-16",
                    comp="1998 FIFAワールドカップ・アジア第3代表決定戦", opp=["Iran", "イラン"],
                    wiki_ja="ジョホールバルの歓喜", wiki_en="1998 FIFA World Cup qualification (AFC)",
                    goals=["39' 中山雅史 (日本)", "46' アジジ (イラン)", "59' ダエイ (イラン)", "76' 城彰二 (日本)",
                           "118' 岡野雅行 Vゴール (日本)"]),
    "aus2011": dict(ja="アジアカップ決勝 日本 1-0 オーストラリア", ko="아시안컵 결승 · 일본 1-0 호주", date="2011-01-29",
                    comp="AFCアジアカップ2011 決勝", opp=["Australia", "オーストラリア"],
                    wiki_ja="AFCアジアカップ2011決勝", wiki_en="2011 AFC Asian Cup final",
                    goals=["109' 李忠成 ボレー (日本)"]),
    "usa2011w": dict(ja="なでしこ世界一 日本 2-2 アメリカ (PK 3-1)", ko="나데시코 세계 제패 · 일본 2-2 미국 (승부차기 3-1)",
                     date="2011-07-17", comp="2011 FIFA女子ワールドカップ 決勝", opp=["United States", "USA", "アメリカ"],
                     wiki_ja="2011 FIFA女子ワールドカップ決勝", wiki_en="2011 FIFA Women's World Cup final",
                     goals=["69' モーガン (アメリカ)", "81' 宮間あや (日本)", "104' ワンバック (アメリカ)", "117' 澤穂希 (日本)",
                            "PK戦 3-1"]),
}

JAPAN_WORDS = ("japan", "japanese", "日本", "nippon", "japon", "giappone", "japón", "japão", "japonia", "japans",
               "japonya", "япон", "japana", "japanu")
# 축구 경기라는 표시가 있어야 함 ('Japanese Cheesewood … Spain 2022' 같은 식물·외교 사진이 섞이지 않게)
FOOTBALL = re.compile(r"football|soccer|fifa|world ?cup|worldcup|mundial|fu(ss|ß)ball|calcio|f[uú]tbol|futebol|nogomet|"
                      r"voetbal|asian cup|olympi|サッカー|ワールドカップ|w杯|五輪|オリンピック|なでしこ|축구|월드컵|"
                      r"футбол|чемпионат мира|матч|\bwm\b|coupe du monde|copa del mundo|stadium|stadion", re.I)
NOT_MATCH_PHOTO = re.compile(r"logo|flag|map\b|kit\b|emblem|ticket|stamp|poster|badge|crest|mascot|schedule|"
                             r"bracket|draw\b|coin|banknote|\.svg$|signature|line.?ups?\b|formation", re.I)
BIG_MOMENT = re.compile(r"goal|celebrat|score|ゴール|得点|歓喜|penalty|PK|header|save", re.I)

PLAN_SCHEMA = {
    "type": "object",
    "properties": {
        "title": {"type": "string"}, "title_ko": {"type": "string"}, "summary_ko": {"type": "string"},
        "hashtags": {"type": "array", "items": {"type": "string"}},
        "scenes": {"type": "array", "items": {
            "type": "object",
            "properties": {"idx": {"type": "integer"}, "narration": {"type": "string"},
                           "on_screen_text": {"type": "string"},
                           "highlight": {"type": "array", "items": {"type": "string"}},
                           "media": {"type": "integer"}, "focus_x": {"type": "number"}, "focus_y": {"type": "number"},
                           "zoom": {"type": "number"}, "visual_reason": {"type": "string"}},
            "required": ["idx", "narration", "on_screen_text", "highlight", "media", "focus_x", "focus_y", "zoom",
                         "visual_reason"],
            "additionalProperties": False}},
    },
    "required": ["title", "title_ko", "summary_ko", "hashtags", "scenes"], "additionalProperties": False,
}


# ---------------------------------------------------------------- 실제 사진·영상 찾기 (Commons)
def _norm(t: str) -> str:
    return re.sub(r"\s+", " ", (t or "").lower())


def _word(w: str, t: str) -> bool:
    """영어 낱말은 낱말 단위로 (usa ≠ musashi, iran ≠ tirana). 한자·키릴 문자는 포함 여부."""
    w = _norm(w)
    if re.fullmatch(r"[a-z' .äöüéèáíóúãçß-]+", w):
        return re.search(rf"(?<![a-z]){re.escape(w)}", t) is not None
    return w in t


def is_this_match(text: str, m: dict) -> bool:
    """파일 이름·설명·분류에 축구 + 일본 + 상대 팀 + 그 경기 날짜(없으면 연도)가 모두 있어야 이 경기 사진으로 본다."""
    t = _norm(text)
    year = m["date"][:4]
    return (bool(FOOTBALL.search(t)) and any(_word(w, t) for w in JAPAN_WORDS)
            and any(_word(o, t) for o in m["opp"]) and (m["date"] in t or year in t))


def category_matches(cat: str, m: dict) -> bool:
    t = _norm(cat)
    return (bool(FOOTBALL.search(t)) and any(_word(w, t) for w in JAPAN_WORDS[:3])
            and any(_word(o, t) for o in m["opp"]) and m["date"][:4] in t)


API_INTERVAL = 1.5      # Commons 는 짧은 시간에 요청이 몰리면 429(Too Many Requests) 로 막는다 → 요청 사이 간격
_last_call = [0.0]


def _api(wiki, **params) -> dict:
    """간격을 두고 요청, 429·503 이면 서버가 알려 준 시간만큼 기다렸다 다시 (최대 4번)."""
    import httpx
    for attempt in range(5):
        wait = API_INTERVAL - (time.time() - _last_call[0])
        if wait > 0:
            time.sleep(wait)
        _last_call[0] = time.time()
        r = wiki.http.get(COMMONS, params={"action": "query", "format": "json", **params})
        if r.status_code in (429, 503) and attempt < 4:
            ra = r.headers.get("retry-after", "")
            sec = min(int(ra) if ra.isdigit() else 20 * (attempt + 1), 90) + 2
            log.info("Commons 가 잠시 기다리라고 함(%s) → %d초 뒤 다시", r.status_code, sec)
            time.sleep(sec if API_INTERVAL else 0)
            continue
        r.raise_for_status()
        return r.json()
    raise httpx.HTTPError("Commons 요청 재시도 초과")


def _parse(p: dict, from_category: bool, m: dict) -> dict | None:
    from .production.visuals import _strip_html, commons_license_ok
    info = (p.get("videoinfo") or p.get("imageinfo") or [{}])[0]
    meta = info.get("extmetadata", {})
    lic = meta.get("LicenseShortName", {}).get("value", "")
    title = p.get("title", "")
    if not info.get("url") or not commons_license_ok(lic) or NOT_MATCH_PHOTO.search(title):
        return None
    mime = info.get("mime", "")
    video = mime.startswith("video/") or title.lower().endswith((".webm", ".ogv", ".mpg", ".mpeg"))
    if not (video or mime.startswith("image/") or re.search(r"\.(jpe?g|png|tiff?)$", title, re.I)):
        return None
    desc = _strip_html(meta.get("ImageDescription", {}).get("value", ""))[:300]
    when = _strip_html(meta.get("DateTimeOriginal", {}).get("value", ""))[:40]
    cats = meta.get("Categories", {}).get("value", "")
    text = " ".join([title, desc, when, cats])
    if not from_category and not is_this_match(text, m):
        return None
    w, h = int(info.get("width") or 0), int(info.get("height") or 0)
    if not video and w and min(w, h) < 500:
        return None
    url = info.get("thumburl") or info["url"]
    if video:
        derivs = [d for d in info.get("derivatives", []) if "video/" in d.get("type", "")
                  and 360 <= int(d.get("height") or 0) <= 720]
        derivs.sort(key=lambda d: int(d.get("height") or 0))
        url = derivs[0]["src"] if derivs else info["url"]
    score = (3 if from_category else 0) + (3 if m["date"] in text else 0) + (1 if BIG_MOMENT.search(text) else 0)
    return {"kind": "video" if video else "image", "url": url, "page": info.get("descriptionurl", ""),
            "author": _strip_html(meta.get("Artist", {}).get("value", "")) or "unknown", "license": lic,
            "source": "wikimedia_commons", "title": title, "desc": desc or title.removeprefix("File:"),
            "date": when, "duration": float(info.get("duration") or 0), "size": int(info.get("size") or 0),
            "score": score}


def find_media(wiki, m: dict) -> dict:
    """그 경기의 자유 라이선스 사진·영상 목록 {photos, videos}."""
    found: dict[str, dict] = {}
    calls = {"ok": 0, "fail": 0}

    def api(**kw):
        try:
            d = _api(wiki, **kw)
            calls["ok"] += 1
            return d
        except Exception:
            calls["fail"] += 1
            raise
    year = m["date"][:4]
    queries = [f"Japan {m['opp'][0]} {year}", f"{m['opp'][0]} Japan {m['date']}"]
    # 1) 경기 분류 (Commons 는 경기마다 'Category:Belgium v Japan (2018 FIFA World Cup)' 같은 분류가 있는 경우가 많음)
    cats = []
    for q in queries[:1]:
        try:
            hits = api(list="search", srnamespace=14, srsearch=q, srlimit=20).get("query", {}).get("search", [])
        except Exception as e:  # noqa: BLE001
            log.warning("Commons 분류 검색 실패 %s: %s", q, e)
            hits = []
        cats += [h["title"] for h in hits if category_matches(h["title"], m)]
    for cat in cats[:3]:
        for prop, key in (("imageinfo", "ii"), ("videoinfo", "vi")):
            try:
                pages = api(generator="categorymembers", gcmtitle=cat, gcmtype="file", gcmlimit=60, prop=prop,
                             **{f"{key}prop": "url|size|mime|extmetadata" + ("|derivatives" if key == "vi" else ""),
                                f"{key}urlwidth": 1920}).get("query", {}).get("pages", {})
            except Exception as e:  # noqa: BLE001
                log.warning("Commons 분류 읽기 실패 %s: %s", cat, e)
                continue
            for p in pages.values():
                it = _parse(p, True, m)
                if it and (key == "vi") == (it["kind"] == "video"):
                    found.setdefault(it["title"], it)
    # 2) 파일 검색 (분류가 없거나 모자랄 때) — 두 팀 + 날짜(연도)가 설명에 있어야 통과
    for q in queries:
        for ftype, prop, key in (("bitmap", "imageinfo", "ii"), ("video", "videoinfo", "vi")):
            try:
                pages = api(generator="search", gsrnamespace=6, gsrsearch=f"{q} filetype:{ftype}", gsrlimit=30,
                             prop=prop, **{f"{key}prop": "url|size|mime|extmetadata" + ("|derivatives" if key == "vi"
                                                                                           else ""),
                                           f"{key}urlwidth": 1920}).get("query", {}).get("pages", {})
            except Exception as e:  # noqa: BLE001
                log.warning("Commons 파일 검색 실패 %s: %s", q, e)
                continue
            for p in pages.values():
                it = _parse(p, False, m)
                if it:
                    found.setdefault(it["title"], it)
    if not calls["ok"]:
        raise RuntimeError("Wikimedia Commons 에 접속하지 못했습니다 (인터넷 연결 또는 요청 제한) — 잠시 뒤 다시 찾아 주세요")
    # 같은 사진의 잘라낸 판(… (cropped).jpg)은 원본이 있으면 뺌
    titles = set(found)
    items = [x for x in found.values() if not (x["title"].endswith(" (cropped).jpg")
                                               and x["title"].replace(" (cropped).jpg", ".jpg") in titles)]
    best = sorted(items, key=lambda x: -x["score"])
    photos = sorted([x for x in best if x["kind"] == "image"][:MAX_PHOTOS], key=shot_order)   # 촬영 순서 (경기 흐름)
    return {"photos": photos, "videos": [x for x in best if x["kind"] == "video"][:4], "categories": cats[:3],
            "checked": time.strftime("%Y-%m-%d"), "complete": not calls["fail"]}


MAX_PHOTOS = 40
_SHOT_TIME = re.compile(r"(\d{4}-\d{2}-\d{2})[ _T](\d{2})[-:.](\d{2})(?:[-:.](\d{2}))?")


def shot_time(it: dict) -> str:
    """파일 이름·촬영일에서 촬영 시각 (예: '2018-07-02 22-04-41 …jpg' → '22:04')."""
    mt = _SHOT_TIME.search(it.get("title", "")) or _SHOT_TIME.search(it.get("date", ""))
    return f"{mt.group(2)}:{mt.group(3)}" if mt else ""


def shot_order(it: dict) -> tuple:
    mt = _SHOT_TIME.search(it.get("title", "")) or _SHOT_TIME.search(it.get("date", ""))
    num = re.search(r"(\d+)\)?\.\w+$", it.get("title", ""))
    return (mt.group(0) if mt else "~", it.get("title", "")[:-len(num.group(0))] if num else it.get("title", ""),
            int(num.group(1)) if num else 0)


def media_dir(settings) -> Path:
    d = settings.data_dir / "football"
    d.mkdir(parents=True, exist_ok=True)
    return d


def cached_media(settings, key: str) -> dict | None:
    p = media_dir(settings) / "media" / f"{key}.json"
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else None


def media_for(settings, wiki, key: str, refresh: bool = False) -> dict:
    """검색 결과는 저장해 두고 rescan_days 가 지나면 다시 찾는다."""
    old = None if refresh else cached_media(settings, key)
    if old:
        age = (time.time() - time.mktime(time.strptime(old["checked"], "%Y-%m-%d"))) / 86400
        if age < settings.football.rescan_days:
            return old
    res = find_media(wiki, MATCHES[key])
    if not res.get("complete", True) and not enough(res, settings):
        return res          # 일부 요청이 실패해서 모자란 결과는 저장하지 않음 (다음에 다시 찾음)
    p = media_dir(settings) / "media" / f"{key}.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    return res


def enough(media: dict, settings) -> bool:
    """영상이 1개라도 있거나 사진이 min_photos 장 이상이어야 만든다."""
    return bool(media and (media.get("videos") or len(media.get("photos", [])) >= settings.football.min_photos))


def made_matches(settings) -> set[str]:
    from .models import Topic, session_scope
    try:
        with session_scope(settings.db_url) as ses:
            return {t.key.removeprefix("football-") for t in ses.query(Topic).filter(Topic.key.like("football-%"))}
    except Exception:  # noqa: BLE001
        return set()


def scan(settings, wiki=None, keys=None, refresh: bool = False) -> list[dict]:
    """경기마다 실제 사진·영상 수 (화면의 '사진·영상 있는 경기 찾기')."""
    from .classics import WikiClient
    wiki = wiki or WikiClient()
    made = made_matches(settings)
    out = []
    for k in keys or list(MATCHES):
        try:
            md = media_for(settings, wiki, k, refresh)
            err = ""
        except Exception as e:  # noqa: BLE001
            md, err = {"photos": [], "videos": []}, str(e)[:100]
        out.append({"key": k, "match": MATCHES[k]["ja"], "ko": MATCHES[k]["ko"], "photos": len(md["photos"]),
                    "videos": len(md["videos"]), "ok": enough(md, settings), "made": k in made, "error": err})
    return out


def pick_match(settings, wiki, rng=None) -> tuple[str, dict]:
    """아직 안 만든 경기 중 실제 사진·영상이 충분한 경기 (없는 경기는 건너뜀)."""
    rng = rng or random
    made = made_matches(settings)
    pool = [k for k in MATCHES if k not in made]
    rng.shuffle(pool)
    skipped = []
    for k in pool:
        try:
            md = media_for(settings, wiki, k)
        except Exception as e:  # noqa: BLE001
            log.warning("%s 사진 찾기 실패: %s", k, e)
            continue
        if enough(md, settings):
            return k, md
        skipped.append(MATCHES[k]["ko"])
        log.info("실제 사진·영상이 모자라 건너뜀: %s (사진 %d · 영상 %d)", MATCHES[k]["ko"], len(md["photos"]),
                 len(md["videos"]))
    raise RuntimeError("실제 사진·영상이 있는 일본 경기를 더 찾지 못했습니다"
                       + (f" (건너뜀: {', '.join(skipped)})" if skipped else " (모두 만들었어요)"))


# ---------------------------------------------------------------- 장면 화면
def media_list(media: dict) -> list[dict]:
    """영상 먼저, 그다음 사진 (점수 순)."""
    return list(media.get("videos", [])) + list(media.get("photos", []))


def assign_media(scenes: list[dict], items: list[dict]) -> list[int]:
    """장면마다 쓸 자료 번호. AI 가 고른 번호를 쓰되, 없는 번호는 고치고 같은 자료가 연달아 나오지 않게.
    영상이 있으면 첫 장면은 영상."""
    n = len(items)
    out = []
    used: dict[int, int] = {}
    for i, sc in enumerate(scenes):
        k = sc.get("media")
        k = k if isinstance(k, int) and 0 <= k < n else None
        if i == 0 and items and items[0]["kind"] == "video" and (k is None or items[k]["kind"] != "video"):
            k = 0
        if k is None or (out and k == out[-1] and n > 1):
            k = min((j for j in range(n) if not out or j != out[-1]), key=lambda j: (used.get(j, 0), j))
        out.append(k)
        used[k] = used.get(k, 0) + 1
    return out


def credit_on_photo(img, item: dict, font_path: str):
    """CC BY 계열은 저작자 표기 의무 → 사진 아래쪽에 작은 글씨로."""
    from PIL import ImageDraw, ImageFont
    d = ImageDraw.Draw(img, "RGBA")
    W, H = img.size
    txt = f"Photo: {re.sub(r'\s+', ' ', item.get('author', ''))[:40]} / {item.get('license', '')} · Wikimedia Commons"
    try:
        f = ImageFont.truetype(font_path, max(18, W // 45)) if font_path else ImageFont.load_default()
    except OSError:
        f = ImageFont.load_default()
    tw = d.textlength(txt, font=f)
    y = int(H * 0.70)
    d.rectangle((W - tw - 36, y - 8, W - 8, y + f.size + 10), fill=(0, 0, 0, 150))
    d.text((W - tw - 22, y), txt, font=f, fill=(235, 235, 235))
    return img


def _download(wiki, item: dict, cache: Path, max_mb: float) -> Path:
    import hashlib
    tag = hashlib.sha1(item["url"].encode()).hexdigest()[:10]
    suf = Path(item["url"].split("?")[0]).suffix or (".webm" if item["kind"] == "video" else ".jpg")
    f = cache / f"{tag}{suf}"
    if f.exists() and f.stat().st_size > 1000:
        return f
    if item["kind"] == "video":
        part = f.with_suffix(suf + ".part")
        wiki.download_resumable(item["url"], part, max_mb)
        part.replace(f)
    else:
        wiki.download(item["url"], f, 40)
    return f


def build_visuals(wiki, scenes: list[dict], items: list[dict], picks: list[int], lengths: list[float], work: Path,
                  size: tuple[int, int], settings) -> list[dict]:
    from PIL import Image
    from .classics import crop_focus, cut_clip
    from .production.composer import probe
    cache = media_dir(settings) / "files"
    cache.mkdir(parents=True, exist_ok=True)
    files: dict[int, Path | None] = {}
    uses = {k: picks.count(k) for k in set(picks)}
    nth: dict[int, int] = {}
    out = []
    for i, (sc, k, L) in enumerate(zip(scenes, picks, lengths), 1):
        cand = [k] + [j for j in range(len(items)) if j != k]   # 받기 실패하면 다른 자료로
        vis = None
        for j in cand:
            it = items[j]
            if j not in files:
                try:
                    files[j] = _download(wiki, it, cache, settings.football.max_video_mb)
                except Exception as e:  # noqa: BLE001
                    log.warning("자료 받기 실패 %s: %s", it["title"], e)
                    files[j] = None
            if files[j] is None:
                continue
            base = {x: it[x] for x in ("url", "page", "author", "license", "source", "title")}
            if it["kind"] == "video":
                try:
                    dur = probe(files[j])["duration"] or it["duration"]
                except Exception:  # noqa: BLE001
                    dur = it["duration"]
                q = nth.get(j, 0)
                nth[j] = q + 1
                n = max(uses.get(j, 1), q + 1)
                start = max(0.0, min(dur * (q + 0.5) / n - L / 2, max(dur - L, 0)))   # 쓸 때마다 다른 구간
                path = cut_clip(files[j], start, min(L, dur) if dur else L, work / f"scene_{i:02d}.mp4", size)
                vis = {**base, "kind": "video", "path": str(path), "clip_start": round(start, 2)}
            else:
                vis = photo_scene(wiki, sc, i, j, items, files, cache, L, work, size, settings, picks)
            break
        if vis is None:
            raise RuntimeError("실제 사진·영상을 하나도 받지 못했습니다 (인터넷 연결 확인) — 사진 없는 영상은 만들지 않습니다")
        out.append(vis)
    return out


def photo_scene(wiki, sc, i, j, items, files, cache, L, work, size, settings, picks) -> dict:
    """사진 장면 = 그 무렵 찍힌 사진 1~3장을 천천히 확대·축소하며 넘기는 짧은 영상 (정지 화면보다 움직임 있게).
    고른 사진 다음에 찍힌 사진(다른 장면의 대표 사진이 아닌 것)을 이어 붙인다."""
    from PIL import Image
    from .classics import crop_focus
    from .production.composer import run_ffmpeg
    n_shots = max(1, min(3, round(L / 1.9)))
    chosen = [j]
    for k in range(j + 1, len(items)):
        if len(chosen) >= n_shots:
            break
        if items[k]["kind"] == "image" and k not in picks:
            chosen.append(k)
    shots = []
    big = (size[0] * 3 // 2 // 2 * 2, size[1] * 3 // 2 // 2 * 2)     # 확대 여유
    for n, k in enumerate(chosen):
        if k not in files:
            try:
                files[k] = _download(wiki, items[k], cache, 40)
            except Exception as e:  # noqa: BLE001
                log.warning("사진 받기 실패 %s: %s", items[k]["title"], e)
                files[k] = None
        if not files[k]:
            continue
        img = Image.open(files[k])
        if n == 0:
            z = 1.0 if i == 1 else min(max(float(sc.get("zoom") or 1.3), 1.0), 2.2)
            crop = crop_focus(img, float(sc.get("focus_x", .5)), float(sc.get("focus_y", .45)), z, big)
        else:
            crop = crop_focus(img, .5, .45, 1.15, big)
        p = work / f"scene_{i:02d}_{n}.jpg"
        credit_on_photo(crop, items[k], settings.production.font_path).save(p, quality=92)
        shots.append((k, p))
    if not shots:
        raise RuntimeError("사진을 받지 못했습니다")
    d = L / len(shots)
    fr = max(int(round(d * 30)), 2)
    args, fc = [], []
    for n, (_, p) in enumerate(shots):
        args += ["-loop", "1", "-t", f"{d:.3f}", "-i", str(p)]
        zoom = f"1+0.10*on/{fr}" if (i + n) % 2 == 0 else f"1.10-0.10*on/{fr}"      # 확대·축소 번갈아
        fc.append(f"[{n}:v]zoompan=z='{zoom}':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':d=1:s={size[0]}x{size[1]}"
                  f":fps=30,trim=end_frame={fr},setpts=PTS-STARTPTS,setsar=1,format=yuv420p[s{n}]")
    fc.append("".join(f"[s{n}]" for n in range(len(shots))) + f"concat=n={len(shots)}:v=1:a=0[v]")
    out = work / f"scene_{i:02d}.mp4"
    run_ffmpeg([*args, "-filter_complex", ";".join(fc), "-map", "[v]", "-an", "-r", "30", "-c:v", "libx264",
                "-preset", "veryfast", "-crf", "20", str(out)])
    meta = [{x: items[k][x] for x in ("url", "page", "author", "license", "source", "title")} for k, _ in shots]
    return {**meta[0], "kind": "video", "path": str(out), "photos": len(shots), "also": meta[1:],
            "photo_motion": True}


# ---------------------------------------------------------------- 대본 + 등록
def _short(it: dict) -> str:
    d = re.sub(r"\s+", " ", it.get("desc", "")).strip()
    name = it["title"].removeprefix("File:")
    return (name if len(d) < 8 else f"{name} — {d}")[:140]


def _excerpt(text: str, m: dict, width: int = 4500) -> str:
    """긴 대회 문서에서 이 경기 부분만 (상대 팀 이름 근처)."""
    if len(text) <= width:
        return text
    idx = [text.find(o) for o in m["opp"] if text.find(o) >= 0]
    i = min(idx) if idx else 0
    return text[max(0, i - 800): max(0, i - 800) + width]


def make_match(key: str = "", lang: str = "", settings=None, wiki=None, llm=None, produce_now: bool = True,
               rng=None) -> dict:
    from .classics import WikiClient, target_size
    from .config import get_settings
    from .context import RunContext
    from .models import Script, Topic
    from .pipeline import next_batch
    from .writing.script_writer import normalize_script, source_details
    base = settings or get_settings()
    wiki = wiki or WikiClient()
    lang = lang or base.football.lang
    if key:
        if key not in MATCHES:
            raise KeyError(f"목록에 없는 경기: {key}")
        media = media_for(base, wiki, key)
        if not enough(media, base):
            raise RuntimeError(f"{MATCHES[key]['ko']}: 실제 사진·영상이 모자라 만들지 않습니다 "
                               f"(사진 {len(media['photos'])}장 · 영상 {len(media['videos'])}개)")
    else:
        key, media = pick_match(base, wiki, rng)
    m = MATCHES[key]
    items = media_list(media)
    name = next_batch(base, profile="japan" if lang == "ja" else "general", suffix="football")
    with RunContext(name, base, llm=llm) as ctx:
        s = ctx.settings
        pages = []
        for lg, title in (("ja", m["wiki_ja"]), ("en", m["wiki_en"])):
            try:
                p = wiki.page(lg, title, limit=60000)
            except Exception as e:  # noqa: BLE001
                log.warning("위키백과(%s) 읽기 실패 %s: %s", lg, title, e)
                p = None
            if p:
                pages.append({**p, "text": _excerpt(p["text"], m)})
        if not pages:
            raise RuntimeError("위키백과 경기 기록을 읽지 못했습니다 (인터넷 연결을 확인하세요)")
        target = int(s.football.seconds * s.script.chars_per_second * 0.92)
        mlist = "\n".join(f"[{i}] {'🎥 영상' if it['kind'] == 'video' else '📷 사진'}"
                          + (f" {shot_time(it)}" if shot_time(it) else "") + f": {_short(it)}"
                          for i, it in enumerate(items))
        info = "\n\n".join(f"[위키백과 {p['lang']}: {p['title']}] {p['url']}\n{p['text']}" for p in pages)
        prompt = load_prompt("football_recap", match=m["ja"], comp=m["comp"], date=m["date"],
                             goals="\n".join(f"- {g}" for g in m["goals"]), media=mlist, info=info,
                             language="일본어" if lang == "ja" else "한국어", chars=target,
                             min_chars=int(target * 0.85), max_chars=int(target * 1.08),
                             tone="です・ます調" if lang == "ja" else "해요체(~해요, ~이에요)")
        data, _ = ctx.llm.complete_json(prompt, schema=PLAN_SCHEMA)
        scenes = [sc for sc in data.get("scenes", []) if sc.get("narration")][:9]
        if not scenes:
            raise RuntimeError("AI 가 대본을 만들지 못했습니다")
        lengths = [max(len(re.sub(r"\s", "", sc["narration"])) / s.script.chars_per_second * 1.25 + 1.5, 3.5)
                   for sc in scenes]
        picks = assign_media(scenes, items)
        work = ctx.run_dir / "football" / key
        work.mkdir(parents=True, exist_ok=True)
        visuals = build_visuals(wiki, scenes, items, picks, lengths, work, target_size(s.production.style), base)
        sources = [p["url"] for p in pages]
        research = {"sources": [{"url": p["url"], "title": p["title"], "publisher": "Wikipedia", "published_date": "",
                                 "facts": []} for p in pages], "articles": [], "confidence": "user"}
        n_vid = sum(1 for v in visuals if v["kind"] == "video" and not v.get("photo_motion"))
        script = {"title": data.get("title") or m["ja"], "hashtags": data.get("hashtags", []), "estimated_seconds": 0,
                  "scenes": [{"idx": i, "narration": sc["narration"], "on_screen_text": sc.get("on_screen_text", ""),
                              "visual_query": "", "visual_subject": "", "seconds": 0, "fixed_visual": vis,
                              "visual_reason": sc.get("visual_reason", ""), "highlight": sc.get("highlight", [])[:3]}
                             for i, (sc, vis) in enumerate(zip(scenes, visuals), 1)],
                  "sources": sources,
                  "risk_notes": f"⚽ 일본 경기 복기 · 실제 영상 {n_vid}장면 · 사진 {len(visuals) - n_vid}장면 (Wikimedia Commons 자유 라이선스)",
                  "title_ko": data.get("title_ko", ""), "summary_ko": data.get("summary_ko", ""),
                  "football": {"key": key, "match": m["ja"], "match_ko": m["ko"], "date": m["date"]},
                  "edit": {"transitions": True, "xfade": 0.35, "tail": 0.8, "loudness": -15.0, "notes": True}}
        topic_key = f"football-{key}"
        script = normalize_script(script, topic_key, s.script.chars_per_second, set(sources))
        script["hook"] = True      # ⚡ 결과 먼저 (색 자막 · 댓글 질문) — 이모지 화면은 쓰지 않음 (항상 실제 사진·영상)
        script["source_details"] = source_details(script, research)
        t = Topic(run_id=ctx.run.id, key=topic_key, title=m["ja"], summary=script.get("summary_ko", ""), score=100,
                  research=research, confidence="user", status="checked")
        ctx.session.add(t)
        ctx.session.flush()
        row = Script(topic_id=t.id, version=1, json=script, char_count=script["char_count"],
                     est_seconds=script["estimated_seconds"], risk_flags=[],
                     approval_status="approved" if produce_now else "pending_review",
                     reviewer_note=f"⚽ 일본 경기 복기 · 실제 영상 {n_vid} · 사진 {len(visuals) - n_vid}")
        ctx.session.add(row)
        ctx.set_status("pending_review")
        ctx.session.commit()
        return {"run": name, "script_id": row.id, "key": key, "match": m["ko"], "title": script["title"],
                "title_ko": script.get("title_ko", ""), "seconds": script["estimated_seconds"],
                "approved": produce_now, "videos": n_vid, "photos": len(visuals) - n_vid}


def daily(run_name: str = "", settings=None) -> None:
    """매일 자동 실행 (분야 'jpfootball'): 사진·영상 있는 경기 1편 → 자동 승인이면 바로 제작."""
    from .config import get_settings
    from .pipeline import produce
    s = settings or get_settings()
    res = make_match("", settings=s, produce_now=not s.review.require_approval)
    log.info("⚽ %s → %s", res["match"], res["title"])
    if res["approved"]:
        produce(res["script_id"], settings=s)
