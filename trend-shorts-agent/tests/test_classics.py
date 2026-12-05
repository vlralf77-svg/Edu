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
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", "testsrc=size=320x240:rate=16:duration=40",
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
                         "position": i / 5} for i in range(1, 5)]}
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
    assert starts == sorted(starts) and starts[0] >= 1
    assert all(sc["fixed_visual"]["kind"] == "video" for sc in j["scenes"])
    assert (settings.data_dir / "classics" / "films" / "trip_moon.webm").exists()     # 다음엔 다시 안 받음
    prod = produce(res["script_id"], settings=settings)
    assert prod.status == "produced", prod.error
    from pathlib import Path
    meta = json.loads((Path(prod.video_path).parent / "meta.json").read_text(encoding="utf-8"))
    assert "Georges Méliès" in meta["description"] and "Wikimedia Commons" in meta["description"]
    assert meta["language"] == "ja"
