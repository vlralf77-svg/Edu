"""⚽ 일본 축구 명경기 복기 — 실제 사진·영상이 있는 경기만, 자동으로."""
import io
import json
import subprocess

import httpx
import pytest
from PIL import Image

from agent import football as F
from agent.classics import WikiClient
from agent.llm import LLMResult
from agent.models import Script, session_scope

from .conftest import FakeLLM


@pytest.fixture(autouse=True)
def no_wait(monkeypatch):
    monkeypatch.setattr(F, "API_INTERVAL", 0)
    monkeypatch.setattr(F, "DL_INTERVAL", 0)


def _photo(color=(40, 120, 60)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (1600, 1067), color).save(buf, "JPEG")
    return buf.getvalue()


@pytest.fixture(scope="module")
def match_video(tmp_path_factory):
    p = tmp_path_factory.mktemp("v") / "m.webm"
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", "testsrc=size=480x270:rate=15:duration=30",
                    "-c:v", "libvpx", "-b:v", "150k", str(p)], check=True)
    return p.read_bytes()


def _file(title, kind="image", lic="CC BY 4.0", desc="", date="", cats=""):
    info = {"url": f"https://upload.wikimedia.org/{abs(hash(title))}.{'webm' if kind == 'video' else 'jpg'}",
            "descriptionurl": f"https://commons.wikimedia.org/wiki/{title}", "mime": f"{kind}/x", "width": 1600,
            "height": 1067, "duration": 30 if kind == "video" else 0, "size": 1000,
            "extmetadata": {"LicenseShortName": {"value": lic}, "Artist": {"value": "<a>Kremlin.ru</a>"},
                            "ImageDescription": {"value": desc}, "DateTimeOriginal": {"value": date},
                            "Categories": {"value": cats}}}
    if kind == "video":
        info["derivatives"] = [{"src": info["url"], "type": "video/webm", "height": 360}]
    return {"title": title, "videoinfo" if kind == "video" else "imageinfo": [info]}


BEL_CAT = "Category:Belgium v Japan (2018 FIFA World Cup)"


def commons(video: bytes = b"", with_media=("bel2018",)):
    """bel2018 만 사진·영상이 있음. 다른 경기는 관계없는 사진만."""
    seen = []

    def handler(req):
        u, q = str(req.url), dict(req.url.params)
        seen.append(q)
        if "wikipedia.org/w/api.php" in u:
            lang = req.url.host.split(".")[0]
            text = ("大会の他の試合の説明。" * 300 + "ベルギー戦: 日本は原口元気と乾貴士のゴールで2点を先制したが、"
                    "フェルトンゲン、フェライニ、シャドリのゴールで2-3で敗れた。") if lang == "ja" else "Belgium 3-2 Japan."
            return httpx.Response(200, json={"query": {"pages": {"1": {
                "title": q.get("titles", "X"), "fullurl": f"https://{lang}.wikipedia.org/wiki/X", "extract": text}}}})
        if "commons.wikimedia.org" in u and q.get("list") == "search":
            hits = [{"title": BEL_CAT}, {"title": "Category:Belgium v Japan (2002 FIFA World Cup)"}] \
                if "Belgium" in q["srsearch"] and "bel2018" in with_media else []
            return httpx.Response(200, json={"query": {"search": hits}})
        if "commons.wikimedia.org" in u and q.get("generator") == "categorymembers":
            assert q["gcmtitle"] == BEL_CAT
            if q["prop"] == "videoinfo":
                pages = [_file("File:Belgium - Japan 2018 highlights.webm", "video")]
            else:
                pages = [_file(f"File:Belgium-Japan 2018 ({i}).jpg", desc=f"Haraguchi goal celebration {i}")
                         for i in range(12)]
                pages += [_file("File:Japan logo.svg"), _file("File:NC photo.jpg", lic="CC BY-NC 2.0")]
            return httpx.Response(200, json={"query": {"pages": {str(i): p for i, p in enumerate(pages)}}})
        if "commons.wikimedia.org" in u and q.get("generator") == "search":
            pages = [_file("File:Japan national football team 2014.jpg", desc="Japan team photo 2014"),   # 다른 경기
                     _file("File:Poland fans.jpg", desc="Poland fans in Volgograd 2018")]                 # 일본 없음
            return httpx.Response(200, json={"query": {"pages": {str(i): p for i, p in enumerate(pages)}}})
        if u.endswith(".webm"):
            return httpx.Response(200, content=video)
        if u.endswith(".jpg"):
            return httpx.Response(200, content=_photo())
        raise AssertionError(u)
    return WikiClient(httpx.Client(transport=httpx.MockTransport(handler))), seen


class RecapLLM(FakeLLM):
    def complete_json(self, prompt, **kw):
        if "일본 축구 명경기" in prompt:
            self.prompt = prompt
            data = {"title": "ロストフの14秒", "title_ko": "로스토프의 14초", "summary_ko": "요약",
                    "hashtags": ["#サッカー日本代表"], "scenes": [
                        {"idx": i, "narration": f"{i}番目の場面です。日本は2点を先制しました。", "on_screen_text": f"場面{i}",
                         "highlight": ["2点"], "media": [3, 3, 1, 99, 2, 0][i - 1], "focus_x": .4, "focus_y": .4,
                         "zoom": 1.6, "visual_reason": "환호 사진"} for i in range(1, 7)]}
            return data, LLMResult(text=json.dumps(data))
        return super().complete_json(prompt, **kw)


def test_only_this_match_photos():
    m = F.MATCHES["bel2018"]
    assert F.is_this_match("File:Belgium v Japan Rostov 2018-07-02 World Cup.jpg", m)
    assert not F.is_this_match("File:Japan v Belgium Saitama 2002 World Cup.jpg", m)       # 같은 상대, 다른 대회
    assert not F.is_this_match("File:Belgium v Brazil 2018 World Cup.jpg", m)              # 일본 경기 아님
    assert not F.is_this_match("File:Japanese Cheesewood - Santa Margalida, Spain 2022-04-14.jpg", F.MATCHES["esp2022"])
    assert not F.is_this_match("File:Amezaiku.jpg Japanese candy art USA 2011", F.MATCHES["usa2011w"])   # 축구 아님
    assert F.is_this_match("File:Japanese players celebrating goals against Germany at the FIFA World Cup 2022.webm",
                           F.MATCHES["ger2022"])
    assert F.is_this_match("File:Kevin De Bruyne.jpg Потрясающий камбэк Бельгии в матче с Японией 2018 Belgium", m)
    assert not F.category_matches("Category:Relations of Japan and Poland in 2018", F.MATCHES["pol2018"])
    assert F.category_matches(BEL_CAT, m)
    assert not F.category_matches("Category:Belgium v Japan (2002 FIFA World Cup)", m)
    assert len(F.MATCHES) >= 15 and all(x["goals"] and x["opp"] and x["date"] for x in F.MATCHES.values())


def test_scan_skips_matches_without_media(settings):
    wiki, _ = commons()
    rows = F.scan(settings, wiki, keys=["bel2018", "pol2018"])
    bel, pol = rows
    assert bel["ok"] and bel["photos"] == 12 and bel["videos"] == 1            # NC 라이선스·로고는 빠짐
    assert not pol["ok"] and pol["photos"] == 0                                # 관계없는 사진은 안 셈
    md = F.cached_media(settings, "bel2018")
    assert md["categories"] == [BEL_CAT]
    assert all("NC" not in p["license"] for p in md["photos"])


def test_no_media_no_video(settings, monkeypatch):
    monkeypatch.setattr("agent.context.RunContext.llm", RecapLLM())
    wiki, _ = commons(with_media=())
    with pytest.raises(RuntimeError, match="사진·영상이 모자라"):
        F.make_match("bel2018", settings=settings, wiki=wiki)
    monkeypatch.setattr(F, "MATCHES", {k: F.MATCHES[k] for k in ("pol2018", "sen2018")})
    with pytest.raises(RuntimeError, match="더 찾지 못했습니다"):
        F.make_match("", settings=settings, wiki=wiki)


def test_assign_media_prefers_video_and_no_repeats():
    items = [{"kind": "video"}, {"kind": "image"}, {"kind": "image"}]
    picks = F.assign_media([{"media": 2}, {"media": 2}, {"media": 2}, {"media": 7}, {}], items)
    assert picks[0] == 0                                    # 영상이 있으면 첫 장면은 영상
    assert all(a != b for a, b in zip(picks, picks[1:]))    # 같은 자료 연달아 없음
    assert all(0 <= k < 3 for k in picks)


@pytest.mark.slow
def test_make_match_auto_and_produce(settings, monkeypatch, match_video):
    from pathlib import Path
    from agent.pipeline import produce
    import random
    llm = RecapLLM()
    monkeypatch.setattr("agent.context.RunContext.llm", llm)
    monkeypatch.setattr(F, "MATCHES", {k: F.MATCHES[k] for k in ("pol2018", "bel2018")})
    settings.production.tts_provider = "dummy"
    wiki, _ = commons(match_video)
    res = F.make_match("", settings=settings, wiki=wiki, rng=random.Random(0))    # 자동: 사진 없는 폴란드전은 건너뜀
    assert res["key"] == "bel2018" and res["approved"] and res["run"].endswith("-japan-football")
    assert "原口元気" in llm.prompt and "フェルトンゲン" in llm.prompt and "🎥 영상" in llm.prompt
    j = session_scope(settings.db_url).get(Script, res["script_id"]).json
    vis = [sc["fixed_visual"] for sc in j["scenes"]]
    assert vis[0]["kind"] == "video"                                              # 0초부터 실제 영상
    assert all(v["source"] == "wikimedia_commons" and Path(v["path"]).exists() for v in vis)
    assert res["videos"] >= 2 and res["photos"] >= 2 and j["hook"] and j["football"]["key"] == "bel2018"
    vids = [v["clip_start"] for v in vis if "clip_start" in v]
    assert len(set(vids)) == len(vids)                                            # 영상은 쓸 때마다 다른 구간
    assert not any(sc.get("emoji") for sc in j["scenes"])                         # 검은 이모지 화면 없음
    with pytest.raises(RuntimeError):                                             # 다 만들었으면 다시 안 만듦
        F.make_match("", settings=settings, wiki=wiki)
    prod = produce(res["script_id"], settings=settings)
    assert prod.status == "produced", prod.error
    meta = json.loads((Path(prod.video_path).parent / "meta.json").read_text(encoding="utf-8"))
    assert any(v.get("photo_motion") and v["photos"] >= 2 for v in vis)        # 사진 장면 = 여러 장이 움직이는 영상
    assert "Kremlin.ru" in meta["description"] and "Wikimedia Commons" in meta["description"]


def test_scheduler_runs_football_profile(settings, monkeypatch):
    from agent import scheduler
    called = []
    monkeypatch.setattr(F, "daily", lambda name, settings=None: called.append("football"))
    settings.schedule.profiles = ["jpfootball"]
    assert scheduler.daily_job(settings, run_fn=lambda *a, **k: called.append("trend"), sleep=lambda s: None)
    assert called == ["football"]


def test_rate_limit_waits_and_failed_scan_not_cached(settings):
    calls = []

    def handler(req):
        calls.append(1)
        if len(calls) == 1:
            return httpx.Response(429, headers={"retry-after": "1"}, text="too many")
        return httpx.Response(200, json={"query": {"search": []}})
    wiki = WikiClient(httpx.Client(transport=httpx.MockTransport(handler)))
    assert F._api(wiki, list="search", srsearch="x") == {"query": {"search": []}}   # 429 → 기다렸다 다시
    assert len(calls) == 2

    down = WikiClient(httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(429, text="no"))))
    rows = F.scan(settings, down, keys=["bel2018"])
    assert rows[0]["error"] and not rows[0]["ok"]
    assert F.cached_media(settings, "bel2018") is None             # 접속 실패를 '사진 0장'으로 저장하지 않음


def test_photos_in_shot_order():
    its = [{"title": "File:2018-07-02 22-50-43 A.jpg"}, {"title": "File:2018-07-02 22-04-41 B.jpg"},
           {"title": "File:Japan-Senegal (2018) 10.jpg"}, {"title": "File:Japan-Senegal (2018) 9.jpg"}]
    assert [F.shot_time(x) for x in its[:2]] == ["22:50", "22:04"]
    order = sorted(its, key=F.shot_order)
    assert order[0]["title"].endswith("22-04-41 B.jpg") and order[2]["title"].endswith(" 9.jpg")


def test_parse_match_categories():
    P = F.parse_match_category
    assert P("Category:2018 FIFA World Cup Match 54, Belgium v Japan")["opp"] == "Belgium"
    assert P("Category:2022 FIFA World Cup Match Croatia v Japan")["opp"] == "Croatia"
    q = P("Category:Iran v Japan, 28 January 2019")
    assert q["opp"] == "Iran" and q["date"] == "2019-01-28"
    w = P("Category:FIFA Women's World Cup 2019 - Netherlands vs Japan")
    assert w["women"] and w["comp"] == "FIFA Women's World Cup 2019"
    assert P("Category:United States men's national team vs. Japan (September 9, 2025)")["date"] == "2025-09-09"
    for other in ["Category:2023 FIBA World Cup Japan vs Germany", "Category:2019 Rugby World Cup Japan vs Russia",
                  "Category:Spain U19 v Japan U19, 6 September 2019", "Category:Honda WR-V (Japan)",
                  "Category:China national baseball team vs. Japan national baseball team (March 9, 2023)"]:
        assert P(other) is None, other


def test_discover_adds_matches_and_merges_named(settings):
    def handler(req):
        q = dict(req.url.params)
        if q.get("list") == "search":
            return httpx.Response(200, json={"query": {"search": [
                {"title": "Category:Qatar v Japan, 1 February 2019"}, {"title": BEL_CAT},
                {"title": "Category:2023 FIBA World Cup Japan vs Germany"}]}})
        if q.get("prop") == "categoryinfo":
            return httpx.Response(200, json={"query": {"pages": {
                "1": {"title": "Category:Qatar v Japan, 1 February 2019", "categoryinfo": {"files": 155}},
                "2": {"title": BEL_CAT, "categoryinfo": {"files": 36}}}}})
        raise AssertionError(str(req.url))
    wiki = WikiClient(httpx.Client(transport=httpx.MockTransport(handler)))
    d = F.discover(settings, wiki)
    assert len(d) == 2                                                     # FIBA(농구)는 빠짐
    allm = F.all_matches(settings)
    assert allm["bel2018"]["category"] == BEL_CAT and allm["bel2018"]["goals"]   # 벨기에전은 명경기 목록과 합쳐짐
    auto = [k for k, m in allm.items() if m.get("auto")]
    assert len(auto) == 1 and allm[auto[0]]["files"] == 155 and allm[auto[0]]["date"] == "2019-02-01"
    rows = F.scan(settings, wiki, keys=auto)
    assert rows[0]["ok"] and rows[0]["approx"]
