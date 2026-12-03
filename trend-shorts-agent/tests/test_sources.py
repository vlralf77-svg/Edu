"""📰 수집한 뉴스 기사 출처 표기 + 원문 기사 기반 제작."""
import json

import httpx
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
                     "published": "2026-12-02"}]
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
