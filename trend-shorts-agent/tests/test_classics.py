"""🎨 명화 · 🎬 고전 영화 하이라이트."""
import io
import json
import subprocess

import httpx
import pytest
from PIL import Image

from agent.classics import WikiClient, crop_focus, make_classic, pick_starts
from agent.llm import LLMResult
from agent.models import Script, session_scope

from .conftest import FakeLLM


def _painting() -> bytes:
    img = Image.new("RGB", (1200, 1800), (30, 60, 120))
    img.paste((240, 200, 40), (100, 100, 400, 400))       # 왼쪽 위 노란 부분
    buf = io.BytesIO()
    img.save(buf, "JPEG")
    return buf.getvalue()


@pytest.fixture(scope="module")
def film_bytes(tmp_path_factory):
    p = tmp_path_factory.mktemp("f") / "film.webm"
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", "testsrc=size=320x240:rate=16:duration=120",
                    "-g", "32", "-c:v", "libvpx", "-b:v", "200k", str(p)], check=True)
    return p.read_bytes()


def wiki_transport(film: bytes = b"", license_name="Public domain"):
    def handler(req):
        u, q = str(req.url), dict(req.url.params)
        if "wikipedia.org/w/api.php" in u:
            lang = req.url.host.split(".")[0]
            return httpx.Response(200, json={"query": {"pages": {"1": {
                "title": q["titles"], "fullurl": f"https://{lang}.wikipedia.org/wiki/X", "pageimage": "Painting.jpg",
                "extract": "1889年に描かれた。糸杉と月が描かれている。" if lang == "ja" else "Painted in 1889."}}}})
        if "commons.wikimedia.org/w/api.php" in u and q.get("prop") == "imageinfo":
            return httpx.Response(200, json={"query": {"pages": {"5": {"title": "File:Painting.jpg", "imageinfo": [{
                "thumburl": "https://upload.wikimedia.org/p.jpg", "url": "https://upload.wikimedia.org/p.jpg",
                "descriptionurl": "https://commons.wikimedia.org/wiki/File:Painting.jpg",
                "extmetadata": {"LicenseShortName": {"value": license_name}, "Artist": {"value": "Vincent van Gogh"}}}]}}}})
        if "commons.wikimedia.org/w/api.php" in u:
            return httpx.Response(200, json={"query": {"pages": {
                "7": {"title": "File:Le Voyage dans la Lune (1902).webm", "videoinfo": [{
                    "url": "https://upload.wikimedia.org/full.webm", "duration": 40, "size": 10,
                    "descriptionurl": "https://commons.wikimedia.org/wiki/File:Moon.webm",
                    "derivatives": [{"src": "https://upload.wikimedia.org/360.webm", "type": "video/webm", "height": 360}],
                    "extmetadata": {"LicenseShortName": {"value": "Public domain"},
                                    "Artist": {"value": "Georges Méliès"}}}]},
                "8": {"title": "File:Trailer.webm", "videoinfo": [{"url": "https://x/t.webm", "duration": 99,
                      "extmetadata": {"LicenseShortName": {"value": "Public domain"}}}]},
                "9": {"title": "File:NASA's Artemis II Crew Launches To The Moon (Official Broadcast).webm",
                      "videoinfo": [{"url": "https://x/nasa.webm", "duration": 9999,
                                     "extmetadata": {"LicenseShortName": {"value": "Public domain"}}}]}}}})
        if u.endswith("p.jpg"):
            return httpx.Response(200, content=_painting())
        if u.endswith(".webm"):
            assert u.endswith("360.webm")            # 가벼운 360p 파일
            return httpx.Response(200, content=film)
        raise AssertionError(u)
    return httpx.MockTransport(handler)


class PlanLLM(FakeLLM):
    def complete_json(self, prompt, **kw):
        if "하이라이트 해설 영상 대본" in prompt:
            self.calls.append("classic")
            self.prompt = prompt
            data = {"title": "ゴッホ『星月夜』の秘密", "title_ko": "고흐 별이 빛나는 밤의 비밀", "summary_ko": "요약",
                    "hashtags": ["名画", "#美術"], "scenes": [
                        {"idx": i, "narration": f"これは{i}番目の場面の説明です。糸杉と月が描かれています。",
                         "on_screen_text": f"場面{i}", "focus_x": .2, "focus_y": .15, "zoom": 2.2,
                         "position": (0.9 if i == 1 else i / 6), "visual_reason": f"장면{i}: 그림이 문장을 보여 줌"}
                        for i in range(1, 5)]}
            return data, LLMResult(text=json.dumps(data))
        return super().complete_json(prompt, **kw)


def test_crop_focus_zooms_on_region():
    img = Image.open(io.BytesIO(_painting()))
    whole = crop_focus(img, .5, .5, 1, (1920, 1080))
    assert whole.size == (1920, 1080)
    part = crop_focus(img, .2, .15, 2.5, (1920, 1080))
    r, g, b = part.getpixel((960, 540))
    assert r > 200 and g > 150                                  # 노란 부분 확대


def test_pick_starts_snaps_and_avoids_overlap():
    starts = pick_starts([.2, .21, .8], [6, 6, 6], 100, [10, 19.5, 30, 41, 79])
    assert starts[0] == 19.5 and starts[1] not in (19.5,) and abs(starts[2] - 79) < 1
    assert all(b - a >= 6 or a - b >= 6 for a, b in zip(starts, starts[1:]))
    short = pick_starts([.1, .5, .9], [8, 8, 8], 12, [])          # 아주 짧은 영화
    assert all(0 <= s <= 4 for s in short)


def test_make_art_highlight(settings, monkeypatch):
    llm = PlanLLM()
    monkeypatch.setattr("agent.context.RunContext.llm", llm)
    res = make_classic("art", "starry_night", "ja", settings=settings,
                       wiki=WikiClient(httpx.Client(transport=wiki_transport())))
    assert res["approved"] and res["run"].endswith("-japan-art")
    assert "日本語" not in llm.prompt and "일본어" in llm.prompt and "糸杉" in llm.prompt
    j = session_scope(settings.db_url).get(Script, res["script_id"]).json
    assert len(j["scenes"]) == 4 and j["title_ko"].startswith("고흐")
    v = j["scenes"][1]["fixed_visual"]
    assert v["source"] == "wikimedia_commons" and v["license"] == "Public domain" and v["kind"] == "image"
    assert Image.open(v["path"]).size == (1920, 1080)
    assert j["scenes"][-1]["narration"].endswith("チャンネル登録お願いします！")
    assert [d["publisher"] for d in j["source_details"]] == ["Wikipedia", "Wikipedia"]
    res2 = make_classic("art", "", "ja", settings=settings, wiki=WikiClient(httpx.Client(transport=wiki_transport())),
                        produce_now=False)
    assert "starry" not in res2["work"] and not res2["approved"]         # 추천은 아직 안 만든 작품


def test_non_free_painting_refused(settings, monkeypatch):
    monkeypatch.setattr("agent.context.RunContext.llm", PlanLLM())
    with pytest.raises(RuntimeError, match="퍼블릭 도메인"):
        make_classic("art", "mona_lisa", "ja", settings=settings,
                     wiki=WikiClient(httpx.Client(transport=wiki_transport(license_name="CC BY-NC 4.0"))))


@pytest.mark.slow
def test_make_film_highlight_and_produce(settings, monkeypatch, film_bytes):
    from agent.pipeline import produce
    monkeypatch.setattr("agent.context.RunContext.llm", PlanLLM())
    settings.production.tts_provider = "dummy"
    res = make_classic("film", "trip_moon", "ja", settings=settings,
                       wiki=WikiClient(httpx.Client(transport=wiki_transport(film_bytes))))
    j = session_scope(settings.db_url).get(Script, res["script_id"]).json
    starts = [sc["fixed_visual"]["clip_start"] for sc in j["scenes"]]
    assert starts[0] > starts[1] and starts[1:] == sorted(starts[1:])     # 훅은 가장 강렬한 장면(뒤쪽), 본문은 순서대로
    intro = j["scenes"][0]["fixed_visual"]
    assert len(intro["shots"]) >= 3 and len(set(intro["inner_transitions"])) >= 3   # 인트로: 짧은 샷 + 전환 3종
    body = j["scenes"][1]["fixed_visual"]
    assert set(body["inner_transitions"]) <= {"cut"}                       # 본문 샷 사이는 컷
    assert all(sc["visual_reason"] for sc in j["scenes"])
    assert j["edit"]["transitions"] and j["edit"]["loudness"] == -15.0
    assert all(sc["fixed_visual"]["kind"] == "video" for sc in j["scenes"])
    assert [f.name for f in (settings.data_dir / "classics" / "films").glob("trip_moon-*.webm")]  # 다음엔 다시 안 받음
    assert "nasa" not in j["scenes"][0]["fixed_visual"]["url"]          # 관계없는 긴 영상(NASA 중계)은 제외
    prod = produce(res["script_id"], settings=settings)
    assert prod.status == "produced", prod.error
    from pathlib import Path
    meta = json.loads((Path(prod.video_path).parent / "meta.json").read_text(encoding="utf-8"))
    assert "Georges Méliès" in meta["description"] and "Wikimedia Commons" in meta["description"]
    assert meta["language"] == "ja"
    notes = (Path(prod.video_path).parent / "편집노트.md").read_text(encoding="utf-8")
    assert "## 장면표" in notes and "## 자막표" in notes and "장면2: 그림이 문장을 보여 줌" in notes
    assert "두 장면에 걸친 자막: 0개" in notes and "같은 전환이 연달아 나온 곳: 0개" in notes
    assert "인트로(첫 5초) 전환: " in notes and "LUFS" in notes
    import re as _re
    lufs = float(_re.search(r"최종 음량: (-?[\d.]+) LUFS", notes).group(1))
    assert -17 <= lufs <= -13


def test_transitions_vary_and_never_repeat():
    from agent.production.composer import pick_transitions
    t = pick_transitions(12, seed=3)
    assert all(a != b for a, b in zip(t, t[1:])) and len(set(t[:5])) == 5


def test_subtitles_stay_in_scene_and_no_fragment_screens():
    from agent.production.subtitles import build_cues
    from agent.production.tts.base import Word
    ws = [Word(x, i * .4, i * .4 + .4) for i, x in enumerate(
        ["月に", "ロケットが", "刺さりま", "した。", "1902年の", "映画です。"])]
    cues = build_cues(ws, 14, breaks=[1.6])
    assert [c.text for c in cues] == ["月にロケットが刺さりました。", "1902年の映画です。"]    # 'した。' 단독 화면 없음
    assert all(not (c.start < 1.6 < c.end) for c in cues)                                       # 장면에 걸치지 않음


@pytest.mark.slow
def test_xfade_keeps_total_length_and_sync(tmp_path):
    from agent.production.composer import probe, xfade_concat
    clips = []
    for i, L in enumerate([2.0, 3.4, 2.4]):
        p = tmp_path / f"c{i}.mp4"
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i",
                        f"color=c={['red', 'green', 'blue'][i]}:s=320x240:r=30:d={L}", "-pix_fmt", "yuv420p", str(p)],
                       check=True)
        clips.append(p)
    out = tmp_path / "o.mp4"
    times = xfade_concat(clips, [2.0, 3.4, 2.4], ["fade", "slideleft"], 0.4, out)
    assert times == [1.6, 4.6]                       # 다음 장면 음성 시작(2.0, 5.0) 0.4초 전에 전환 시작
    assert abs(probe(out)["duration"] - 7.0) < 0.1   # 전체 길이 = 원래 장면 길이 합 (음성과 싱크)


def test_edit_notes_contrast_values():
    from agent.production.edit_notes import contrast, text_contrasts, tone_mismatches
    assert contrast((255, 255, 255), (0, 0, 0)) == 21.0
    assert all(v >= 4.5 for _, v in text_contrasts("frame"))
    assert tone_mismatches([{"narration": "1902年の映画です。月に刺さった。"}], "ja") == ["月に刺さった。"]
    assert tone_mismatches([{"narration": "달에 박혀요. 1902년 영화다."}], "ko") == ["1902년 영화다."]


def test_plan_shots_intro_and_film_end():
    from agent.classics import plan_shots
    intro = plan_shots(24, 5.4, [], 120, intro=True)
    assert len(intro) == 4 and all(b[0] >= a[0] + a[1] for a, b in zip(intro, intro[1:]))   # 겹치지 않고 건너뜀
    near_end = plan_shots(36, 5.4, [], 40, intro=True)
    assert len({s for s, _ in near_end}) == len(near_end)                                   # 같은 샷 반복 없음
    assert abs(sum(L for _, L in near_end) - 5.4) < 0.01                                    # 장면 길이는 그대로
    assert plan_shots(10, 8, [16, 22, 30], 120) == [(10, 2.667), (16, 2.667), (22, 2.667)]  # 장면 전환점에서 샷 시작


def test_film_download_resumes_after_disconnect(tmp_path):
    """서버가 중간에 연결을 끊어도(RemoteProtocolError) 받은 곳부터 이어 받는다."""
    data = bytes(range(256)) * 4000            # 약 1MB
    calls = []

    class Cut(httpx.SyncByteStream):
        def __init__(self, body):
            self.body = body

        def __iter__(self):
            yield self.body[: len(self.body) // 3]
            raise httpx.RemoteProtocolError("peer closed connection without sending complete message body")

    def handler(req):
        rng = req.headers.get("range")
        start = int(rng.split("=")[1].rstrip("-")) if rng else 0
        calls.append(start)
        body = data[start:]
        headers = {"content-length": str(len(body))}
        if rng:
            headers["content-range"] = f"bytes {start}-{len(data) - 1}/{len(data)}"
        stream = Cut(body) if len(calls) <= 2 else httpx.ByteStream(body)
        return httpx.Response(206 if rng else 200, headers=headers, stream=stream)
    wiki = WikiClient(httpx.Client(transport=httpx.MockTransport(handler)))
    part = tmp_path / "film.webm.part"
    wiki.download_resumable("https://upload.wikimedia.org/x.webm", part, 10, wait=lambda s: None)
    assert part.read_bytes() == data
    assert calls[0] == 0 and calls[1] > 0 and calls[2] > calls[1]       # 처음 → 이어서 → 이어서


def test_film_title_match_rejects_unrelated_videos():
    from agent.classics import FILMS, film_names, title_matches
    names = film_names(FILMS["trip_moon"])
    assert title_matches("File:Le Voyage dans la lune (1902) - Georges Méliès.webm", names)
    assert title_matches("File:A Trip to the Moon (1902).ogv", names)
    assert not title_matches("File:NASA's Artemis II Crew Launches To The Moon (Official Broadcast) (2).webm", names)
    assert title_matches("File:L'Arrivee d'un train en gare de La Ciotat.webm", film_names(FILMS["train_arrival"]))
    assert title_matches("File:The Gold Rush (1925).webm", film_names(FILMS["gold_rush"]))
    assert not title_matches("File:Gold mining in Alaska.webm", film_names(FILMS["gold_rush"]))


def test_film_list_shuffle_gives_other_films(settings):
    import random as _r
    from agent.classics import DEFAULT_FILM_LIST, FILMS, film_list, shuffle_film_list
    assert len(FILMS) >= 40 and len(set(FILMS)) == len(FILMS)
    assert all(len(w) == 7 and w[2] and w[4] for w in FILMS.values())
    first = film_list(settings)
    assert first == DEFAULT_FILM_LIST
    new = shuffle_film_list(settings, rng=_r.Random(1))
    assert len(new) == 12 and not set(new) & set(first)           # 완전히 다른 영화로
    assert film_list(settings) == new                               # 다시 열어도 바뀐 목록 유지
    again = shuffle_film_list(settings, rng=_r.Random(2))
    assert not set(again) & set(new)


def test_recommend_picks_from_current_film_list(settings, monkeypatch):
    from agent import classics
    seen = {}

    def fake_choice(seq):
        seen["pool"] = list(seq)
        raise SystemExit
    classics.shuffle_film_list(settings)
    monkeypatch.setattr(classics.random, "choice", fake_choice)
    import pytest as _pt
    with _pt.raises(SystemExit):
        classics.make_classic("film", "", "ja", settings=settings, wiki=object())
    assert set(seen["pool"]) <= set(classics.film_list(settings))



def test_old_anime_group_in_pool():
    from agent.classics import ANIME_FILMS, FILMS, film_names
    assert len(ANIME_FILMS) >= 10 and all(k in FILMS for k in ANIME_FILMS)
    assert all(film_names(FILMS[k]) for k in ANIME_FILMS)


def test_jidai_group_in_pool():
    from agent.classics import FILMS, JIDAI_FILMS, film_names, title_matches
    assert len(JIDAI_FILMS) >= 5 and all(k in FILMS for k in JIDAI_FILMS)
    assert all(film_names(FILMS[k]) for k in JIDAI_FILMS)
    # Commons 실제 파일 이름이 작품 이름 확인을 통과해야 한다
    files = {"ninjo_kamifusen": "File:Humanity and Paper Balloons (1937) by Sadao Yamanaka.webm",
             "hyakuman_ryo": "File:The Million Ryo Pot (1935).webm",
             "kochiyama": "File:Priest of Darkness (1936).webm",
             "jitsuroku_chushingura": "File:Chūkon giretsu Jitsuroku Chūshingura (1928).webm",
             "genroku_chushingura": "File:The 47 Ronin (1941).webm",
             "zangiku": "File:The Story of the Last Chrysanthemum (1939) by Kenji Mizoguchi.webm"}
    for k, f in files.items():
        assert title_matches(f, film_names(FILMS[k])), k
    assert not title_matches("File:Kurama Tengu (1942).webm", film_names(FILMS["genroku_chushingura"]))


def test_commons_videos_retries_429():
    from agent.classics import WikiClient

    class R:
        def __init__(self, code, data=None):
            self.status_code, self._d, self.headers = code, data or {}, {"retry-after": "1"}

        def json(self):
            return self._d

        def raise_for_status(self):
            if self.status_code >= 400:
                raise RuntimeError(self.status_code)

    page = {"title": "File:The Million Ryo Pot (1935).webm", "videoinfo": [{
        "url": "https://upload.wikimedia.org/x.webm", "duration": 5510, "size": 1,
        "extmetadata": {"LicenseShortName": {"value": "Public domain"}}, "derivatives": [
            {"src": "https://u/x.240p.vp9.webm", "type": 'video/webm; codecs="vp9, opus"', "height": 240},
            {"src": "https://u/x.360p.mpeg4.mov", "type": 'video/quicktime; codecs="mp4v"', "height": 360},
            {"src": "https://u/x.480p.vp9.webm", "type": 'video/webm; codecs="vp9, opus"', "height": 480}]}]}
    calls = []

    class H:
        def get(self, url, params=None):
            calls.append(1)
            return R(429) if len(calls) == 1 else R(200, {"query": {"pages": {"1": page}}})

    w = WikiClient.__new__(WikiClient)
    w.http, w.retry_scale = H(), 0
    vids = w.commons_videos("The Million Ryo Pot 1935", ["The Million Ryo Pot"])
    assert len(calls) == 2 and vids and vids[0]["duration"] == 5510
    assert vids[0]["url"].endswith("480p.vp9.webm")      # 큰 mov 대신 webm


class LoopLLM(FakeLLM):
    def complete_json(self, prompt, **kw):
        if "반복 루프 쇼츠 규칙" in prompt:
            self.prompt = prompt
            narr = ["なぜ男は観客に銃を向けるのでしょう？", "この映画は1903年に作られました。", "当時の観客は本物だと思ったそうです。",
                    "答えは、驚かせるためです。"]
            data = {"title": "観客を撃つ男の謎", "title_ko": "관객을 쏘는 남자의 비밀", "summary_ko": "요약",
                    "hashtags": ["#映画"], "question": "なぜ観客を撃つ？", "answer": "驚かせるため",
                    "scenes": [{"idx": i, "narration": n, "on_screen_text": "消える文字", "focus_x": .5, "focus_y": .5,
                                "zoom": 1 if i in (1, 4) else 2, "position": .6 if i in (1, 4) else i / 5,
                                "visual_reason": f"장면{i}"} for i, n in enumerate(narr, 1)]}
            return data, LLMResult(text=json.dumps(data))
        return super().complete_json(prompt, **kw)


def _frame(path, t, size=(108, 192)):
    raw = subprocess.run(["ffmpeg", "-loglevel", "error", "-ss", str(t), "-i", str(path), "-frames:v", "1", "-s",
                          f"{size[0]}x{size[1]}", "-f", "rawvideo", "-pix_fmt", "gray", "-"],
                         capture_output=True, check=True).stdout
    return Image.frombytes("L", size, raw)


@pytest.mark.slow
def test_loop_short_film_seamless(settings, monkeypatch, film_bytes):
    """🔁 루프: 0초에 실제 장면 · 질문 한 줄 · 구독 문구 없음 · 30초 이하 · 끝 화면이 첫 화면으로 이어짐."""
    from pathlib import Path

    from PIL import ImageChops, ImageStat

    from agent.pipeline import produce
    llm = LoopLLM()
    monkeypatch.setattr("agent.context.RunContext.llm", llm)
    settings.production.tts_provider = "dummy"
    res = make_classic("film", "trip_moon", "ja", settings=settings, loop=True,
                       wiki=WikiClient(httpx.Client(transport=wiki_transport(film_bytes))))
    assert res["format"] == "loop" and res["question"] == "なぜ観客を撃つ？"
    assert "질문 하나, 답 하나만" in llm.prompt and "2초" in llm.prompt
    j = session_scope(settings.db_url).get(Script, res["script_id"]).json
    assert j["loop"]["question"] == "なぜ観客を撃つ？" and not j["edit"]["transitions"]
    assert j["scenes"][-1]["narration"] == "答えは、驚かせるためです。"             # 구독 부탁이 붙지 않음
    assert all(sc["on_screen_text"] == "" for sc in j["scenes"])
    first, last = j["scenes"][0]["fixed_visual"], j["scenes"][-1]["fixed_visual"]
    assert abs(last["clip_start"] + last["shots"][0][1] - first["clip_start"]) < 0.05   # 끝 구간 → 첫 구간 바로 이어짐
    assert len(first["shots"]) == 1 and last["loop_into_first"]
    prod = produce(res["script_id"], settings=settings)
    assert prod.status == "produced", prod.error
    assert prod.duration <= 30
    meta = json.loads((Path(prod.video_path).parent / "meta.json").read_text(encoding="utf-8"))
    assert meta["style"] == "loop" and meta["loop"]["question"]
    f0 = _frame(prod.video_path, 0.05)
    top, mid, bottom = f0.crop((0, 0, 108, 28)), f0.crop((0, 40, 108, 150)), f0.crop((0, 166, 108, 192))
    assert ImageStat.Stat(mid).stddev[0] > 20              # 0초부터 영화 장면이 화면 대부분
    assert ImageStat.Stat(top).extrema[0][1] > 150         # 위에 질문 글자
    assert ImageStat.Stat(bottom).extrema[0][1] < 40       # 아래는 비어 있음 (자막 없음)
    # 마지막 화면 ≈ 첫 화면 (반복 재생 이음매), 가운데 화면과는 다름
    end = _frame(prod.video_path, prod.duration - 0.06)
    seam = ImageStat.Stat(ImageChops.difference(end.crop((0, 40, 108, 150)), mid)).mean[0]
    other = ImageStat.Stat(ImageChops.difference(_frame(prod.video_path, prod.duration / 2).crop((0, 40, 108, 150)),
                                                 mid)).mean[0]
    assert seam < other


def test_loop_art_ends_on_whole_painting(settings, monkeypatch):
    monkeypatch.setattr("agent.context.RunContext.llm", LoopLLM())
    res = make_classic("art", "starry_night", "ja", settings=settings, loop=True, produce_now=False,
                       wiki=WikiClient(httpx.Client(transport=wiki_transport())))
    j = session_scope(settings.db_url).get(Script, res["script_id"]).json
    first = Image.open(j["scenes"][0]["fixed_visual"]["path"])
    last = Image.open(j["scenes"][-1]["fixed_visual"]["path"])
    assert first.size == (720, 880) and first.tobytes() == last.tobytes()   # 끝 = 처음 (그림 전체)
