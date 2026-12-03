"""📰 수집한 뉴스 기사 출처 표기 + 원문 기사 기반 제작."""
import json

import httpx
import pytest
import numpy as np
from PIL import Image

from agent.analysis.research import NaverNewsSearch, enrich_with_articles, publisher_of, research_topic, resolve_provider
from agent.context import RunContext
from agent.llm import LLMResult
from agent.production.producer import build_description, credit_text
from agent.production.visuals import source_credit, title_overlay
from agent.writing.script_writer import source_details

from .conftest import FakeLLM


def test_naver_news_parse(monkeypatch):
    monkeypatch.setenv("NAVER_CLIENT_ID", "id")
    monkeypatch.setenv("NAVER_CLIENT_SECRET", "sec")

    def handler(req):
        assert req.headers["X-Naver-Client-Id"] == "id" and req.url.params["query"] == "반도체 수출"
        return httpx.Response(200, json={"items": [
            {"title": "<b>반도체</b> 수출 &quot;역대 최대&quot;", "originallink": "https://www.yna.co.kr/view/AKR1",
             "link": "https://n.news.naver.com/x", "description": "11월 <b>반도체</b> 수출이…",
             "pubDate": "Tue, 02 Dec 2026 09:00:00 +0900"},
            {"title": "다른 기사", "originallink": "", "link": "https://n.news.naver.com/y", "description": "", "pubDate": ""}]})
    res = NaverNewsSearch(http=httpx.Client(transport=httpx.MockTransport(handler))).search("반도체 수출")
    assert res[0]["url"] == "https://www.yna.co.kr/view/AKR1" and res[0]["title"] == '반도체 수출 "역대 최대"'
    assert res[0]["publisher"] == "연합뉴스" and res[1]["url"] == "https://n.news.naver.com/y"


def test_resolve_provider_prefers_naver(settings, monkeypatch):
    settings.research.provider = "auto"
    monkeypatch.delenv("NAVER_CLIENT_ID", raising=False)
    assert resolve_provider(settings) == "news"
    monkeypatch.setenv("NAVER_CLIENT_ID", "id")
    monkeypatch.setenv("NAVER_CLIENT_SECRET", "s")
    assert resolve_provider(settings) == "naver"


def test_publisher_of():
    assert publisher_of("https://m.kbs.co.kr/news/1") == "KBS" and publisher_of("https://news.unknown.kr/a") == "news.unknown.kr"


def test_enrich_reads_full_text_and_skips_google_links():
    results = [{"url": "https://news.google.com/rss/articles/A", "title": "g", "snippet": "s", "date": ""},
               {"url": "https://www.yna.co.kr/view/1", "title": "t1", "snippet": "짧음", "date": "", "publisher": "연합뉴스"},
               {"url": "https://paywall.example/2", "title": "t2", "snippet": "s", "date": ""}]

    def fetch(url):
        from agent.analysis.article import ArticleError
        if "paywall" in url:
            raise ArticleError("유료")
        return {"url": url, "title": "정확한 제목", "publisher": "연합뉴스", "published": "2026-12-02",
                "text": "본문 첫 줄\n본문 둘째 줄"}
    used = enrich_with_articles(results, 3, fetch)
    assert used == [{"url": "https://www.yna.co.kr/view/1", "title": "정확한 제목", "publisher": "연합뉴스",
                     "published": "2026-12-02", "images": [], "image_license": ""}]
    assert results[1]["snippet"] == "본문 첫 줄 / 본문 둘째 줄" and results[1]["fetched"] is True


class NewsLLM(FakeLLM):
    def complete_json(self, prompt, **kw):
        if "[검색 결과]" in prompt:
            assert "본문 전체 내용" in prompt            # 읽은 본문이 AI 에게 전달됨
            data = {"sources": [
                {"url": "https://www.yna.co.kr/view/1", "title": "AI 가 적은 제목", "publisher": "?", "published_date": "",
                 "facts": ["A"]},
                {"url": "https://news.kbs.co.kr/2", "title": "t", "publisher": "", "published_date": "", "facts": ["B"]}],
                "key_facts": ["A", "B"], "contradictions": [], "confidence": "high"}
            return data, LLMResult(text=json.dumps(data))
        return super().complete_json(prompt, **kw)


class FakeNaver:
    def search(self, q):
        return [{"url": "https://www.yna.co.kr/view/1", "title": "검색 제목1", "snippet": "s", "date": "", "publisher": "연합뉴스"},
                {"url": "https://news.kbs.co.kr/2", "title": "검색 제목2", "snippet": "s", "date": "", "publisher": "KBS"}]


def test_research_topic_uses_articles_and_real_publishers(settings):
    settings.research.provider = "naver"
    fetch = lambda url: {"url": url, "title": "원문 제목", "publisher": "연합뉴스", "published": "", "text": "본문 전체 내용"}  # noqa: E731
    with RunContext("2026-12-03", settings, llm=NewsLLM()) as ctx:
        data = research_topic(ctx, {"title": "반도체", "summary": "", "angle_ideas": []}, searcher=FakeNaver(), fetch=fetch)
    assert [s["publisher"] for s in data["sources"]] == ["연합뉴스", "KBS"]      # AI 값보다 검색 결과 우선
    assert data["sources"][0]["title"] == "원문 제목"
    assert [a["url"] for a in data["articles"]] == ["https://www.yna.co.kr/view/1", "https://news.kbs.co.kr/2"]


def test_source_details_description_and_credit():
    research = {"sources": [{"url": "https://www.yna.co.kr/view/1", "title": "반도체 수출 최대", "publisher": "연합뉴스"},
                            {"url": "https://news.kbs.co.kr/2", "title": "수출 호조", "publisher": "KBS"},
                            {"url": "https://hani.co.kr/3", "title": "전망", "publisher": "한겨레"}],
                "articles": [{"url": "https://news.kbs.co.kr/2"}]}
    script = {"title": "반도체", "sources": ["https://www.yna.co.kr/view/1", "https://news.kbs.co.kr/2", "https://hani.co.kr/3"],
              "hashtags": ["#경제"]}
    script["source_details"] = source_details(script, research)
    assert script["source_details"][0]["publisher"] == "KBS" and script["source_details"][0]["read_full"]
    desc = build_description(script, [], {})
    assert "📰 이 영상은 아래 기사를 참고해 제작했습니다" in desc
    assert "- 연합뉴스 「반도체 수출 최대」 https://www.yna.co.kr/view/1" in desc
    assert credit_text(script) == "자료: KBS·연합뉴스 외"
    assert credit_text({"source_details": []}) == ""


def test_source_credit_overlay(tmp_path):
    p = tmp_path / "o.png"
    title_overlay("제목", (1080, 1920), p)
    source_credit(p, "자료: 연합뉴스·KBS")
    a = np.array(Image.open(p))
    band = a[int(1920 * 0.205): int(1920 * 0.205) + 50, 600:]
    assert (band[..., 3] > 100).mean() > 0.2


# ---------------------------------------------------------------- 📷 기사 사진
ART_HTML = """<html><head><meta property="og:image" content="/photo/main.jpg"><meta property="og:title" content="정책 발표">
</head><body><div id="articleBody"><img src="/img/logo.png"><img data-src="https://cdn.korea.kr/p2.jpg" alt="현장">
<p>정부는 오늘 새 정책을 발표했다고 밝혔습니다. 자세한 내용은 다음과 같습니다.</p>
<img src="data:image/gif;base64,xx"><img src="/ico/share_kakao.png"></div>
<div class="license"><img src="/images/img_opentype01.png" alt="공공누리 제1유형"></div></body></html>"""


def test_extract_article_images_and_kogl():
    from agent.analysis.article import extract
    a = extract(ART_HTML, "https://www.korea.kr/news/1")
    assert a["images"] == ["https://www.korea.kr/photo/main.jpg", "https://cdn.korea.kr/p2.jpg"]
    assert a["image_license"] == "kogl1"
    b = extract(ART_HTML.replace("img_opentype01", "x").replace("공공누리 제1유형", ""), "https://news.x.kr/1")
    assert b["image_license"] == ""


def _row(research):
    from types import SimpleNamespace
    return SimpleNamespace(topic=SimpleNamespace(research=research))


def test_article_images_modes():
    from agent.production.producer import article_images
    research = {"articles": [{"url": "https://www.korea.kr/1", "publisher": "정책브리핑", "images": ["k1", "k2"],
                              "image_license": "kogl1"},
                             {"url": "https://www.yna.co.kr/2", "publisher": "연합뉴스", "images": ["y1"], "image_license": ""}]}
    assert [i["url"] for i in article_images(_row(research), "kogl_only")[0]] == ["k1", "k2"]
    assert [i["url"] for i in article_images(_row(research), "preview")[0]] == ["k1", "k2", "y1"]
    assert article_images(_row(research), "off")[0] == []
    # 공공누리 없는 기사만 → 이유 안내
    only_news = {"articles": [research["articles"][1]]}
    imgs, why = article_images(_row(only_news), "kogl_only")
    assert imgs == [] and "미리보기" in why
    # 구글 뉴스 주소만 → 네이버 키 안내
    imgs, why = article_images(_row({"sources": [{"url": "https://news.google.com/rss/articles/A"}]}), "preview")
    assert imgs == [] and "네이버" in why


def test_article_images_refetch_for_old_scripts():
    from agent.production.producer import article_images
    old = {"origin_article": "https://www.yna.co.kr/9", "sources": [{"url": "https://www.yna.co.kr/9"}]}  # 사진 정보 없는 예전 대본
    fetched = []

    def fetch(url):
        fetched.append(url)
        return {"images": ["https://img/a.jpg"], "image_license": "", "publisher": "연합뉴스"}
    imgs, why = article_images(_row(old), "preview", fetch=fetch)
    assert fetched == ["https://www.yna.co.kr/9"] and imgs[0]["url"] == "https://img/a.jpg" and why == ""


def _img_bytes(size=(1200, 800), color="orange"):
    import io
    b = io.BytesIO()
    Image.new("RGB", size, color).save(b, "JPEG")
    return b.getvalue()


def test_fetcher_uses_article_images_first(tmp_path):
    from agent.production.visuals import VisualFetcher, _Client
    referers = []

    def handler(req):
        referers.append(req.headers.get("referer"))
        return httpx.Response(200, content=_img_bytes((200, 200)) if "tiny" in str(req.url) else _img_bytes())
    f = VisualFetcher([], (1080, 1920), clients={"_article": _Client(http=httpx.Client(transport=httpx.MockTransport(handler)))})
    f.article_images = [{"url": "https://cdn/tiny.jpg", "article_url": "https://yna/1", "publisher": "연합뉴스", "license": ""},
                        {"url": "https://cdn/big.jpg", "article_url": "https://yna/1", "publisher": "연합뉴스", "license": ""},
                        {"url": "https://cdn/k.jpg", "article_url": "https://korea.kr/1", "publisher": "정책브리핑", "license": "kogl1"}]
    v1 = f.fetch({"idx": 1, "on_screen_text": "a"}, tmp_path / "s1", 3)
    v2 = f.fetch({"idx": 2, "on_screen_text": "b"}, tmp_path / "s2", 3)
    v3 = f.fetch({"idx": 3, "on_screen_text": "c"}, tmp_path / "s3", 3)
    assert v1["source"] == "article" and v1["preview_only"] is True and v1["url"] == "https://cdn/big.jpg"  # 작은 사진 건너뜀
    assert v2["source"] == "article" and v2["preview_only"] is False and "공공누리" in v2["license"]
    assert v3["kind"] == "card"                      # 기사 사진 다 쓰면 기존 방식
    assert referers[0] == "https://yna/1"


def test_preview_watermark_png(tmp_path):
    from agent.production.visuals import preview_watermark
    p = tmp_path / "w.png"
    preview_watermark((1080, 1920), p)
    a = np.array(Image.open(p))
    assert a[int(1920 * 0.48) + 5, 10][0] > 150 and a[100, 100][3] == 0


def test_publish_refuses_preview(settings, tmp_path, monkeypatch):
    from typer.testing import CliRunner
    from agent.__main__ import app
    from agent.models import Production, Script, Topic
    vid = tmp_path / "final.mp4"
    vid.write_bytes(b"x")
    (tmp_path / "meta.json").write_text('{"title": "t", "preview_only": true}', encoding="utf-8")
    with RunContext("2026-12-03", settings) as ctx:
        t = Topic(run_id=ctx.run.id, key="k", title="t")
        ctx.session.add(t)
        ctx.session.flush()
        s = Script(topic_id=t.id, json={}, approval_status="produced")
        ctx.session.add(s)
        ctx.session.flush()
        p = Production(script_id=s.id, status="produced", video_path=str(vid))
        ctx.session.add(p)
        ctx.session.commit()
        pid = p.id
    monkeypatch.setattr("agent.__main__.get_settings", lambda: settings)
    called = []
    monkeypatch.setattr("agent.publish.youtube_upload.upload", lambda *a, **k: called.append(1) or "X")
    res = CliRunner().invoke(app, ["publish", "--production-id", str(pid)])
    assert res.exit_code != 0 and "미리보기" in res.output and not called


@pytest.mark.slow
def test_preview_production_with_article_photos(settings, monkeypatch):
    import io
    from agent.models import Script, Topic
    from agent.pipeline import produce
    from agent.production.visuals import _Client
    from .test_phase5_production import _sample_script
    settings.production.tts_provider = "dummy"
    settings.production.visual_sources = []
    settings.production.article_images = "preview"
    monkeypatch.setattr("agent.context.RunContext.llm", FakeLLM())
    script = _sample_script(settings)
    research = {"sources": [], "articles": [{"url": "https://www.yna.co.kr/1", "publisher": "연합뉴스", "image_license": "",
                                             "images": ["https://img/1.jpg", "https://img/2.jpg"]}]}
    with RunContext("2026-12-03", settings) as ctx:
        t = Topic(run_id=ctx.run.id, key="k", title="t", research=research)
        ctx.session.add(t)
        ctx.session.flush()
        s = Script(topic_id=t.id, json=script, char_count=script["char_count"], est_seconds=script["estimated_seconds"],
                   approval_status="approved")
        ctx.session.add(s)
        ctx.session.commit()
        sid = s.id

    def handler(req):
        b = io.BytesIO()
        Image.new("RGB", (1600, 1000), "teal" if "1.jpg" in str(req.url) else "purple").save(b, "JPEG")
        return httpx.Response(200, content=b.getvalue())
    prod = produce(sid, settings=settings, stock_search={"_article": _Client(http=httpx.Client(transport=httpx.MockTransport(handler)))})
    assert prod.status == "produced", prod.error
    from pathlib import Path
    meta = json.loads((Path(prod.video_path).parent / "meta.json").read_text(encoding="utf-8"))
    assert meta["preview_only"] is True
    assert [v["source"] for v in meta["visuals"]][:2] == ["article", "article"]
    assert "사진: 연합뉴스" in meta["description"]
