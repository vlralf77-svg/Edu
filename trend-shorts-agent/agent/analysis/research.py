"""Step 3. 웹 조사. provider: claude(web search 서버 툴) | tavily | serper."""
from __future__ import annotations

import logging
from typing import Any
from urllib.parse import urlparse

import httpx
from sqlalchemy import select
from tenacity import retry, stop_after_attempt, wait_exponential

from ..config import env, load_prompt
from ..models import Topic

log = logging.getLogger(__name__)

RESEARCH_SCHEMA = {
    "type": "object",
    "properties": {
        "sources": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "url": {"type": "string"},
                    "title": {"type": "string"},
                    "publisher": {"type": "string"},
                    "published_date": {"type": "string"},
                    "facts": {"type": "array", "items": {"type": "string"}},
                },
                "required": ["url", "title", "publisher", "published_date", "facts"],
                "additionalProperties": False,
            },
        },
        "key_facts": {"type": "array", "items": {"type": "string"}},
        "contradictions": {"type": "array", "items": {"type": "string"}},
        "confidence": {"type": "string", "enum": ["high", "medium", "low"]},
    },
    "required": ["sources", "key_facts", "contradictions", "confidence"],
    "additionalProperties": False,
}

BLOCKED_HOSTS = ("youtube.com", "youtu.be", "tiktok.com", "instagram.com")


def _searched_urls(content: list[Any]) -> set[str]:
    """web_search_tool_result 블록에 실제로 등장한 URL 집합 (모델이 지어낸 URL 걸러내기용)."""
    urls: set[str] = set()
    for b in content:
        if getattr(b, "type", "") == "web_search_tool_result" and isinstance(getattr(b, "content", None), list):
            for r in b.content:
                if getattr(r, "url", None):
                    urls.add(r.url)
    return urls


def finalize(data: dict, min_sources: int, allowed_urls: set[str] | None = None) -> dict:
    sources = []
    seen = set()
    for src in data.get("sources", []):
        url = src.get("url", "")
        host = urlparse(url).netloc.lower()
        if not url.startswith("http") or url in seen or any(h in host for h in BLOCKED_HOSTS):
            continue
        if allowed_urls is not None and url not in allowed_urls:
            log.debug("검색 결과에 없는 URL 제거: %s", url)
            continue
        seen.add(url)
        sources.append(src)
    data["sources"] = sources
    # 구글 뉴스 링크는 모두 news.google.com 이라 언론사 이름으로 출처 개수를 센다
    distinct_hosts = {(s.get("publisher") or urlparse(s["url"]).netloc) if "news.google.com" in s["url"]
                      else urlparse(s["url"]).netloc for s in sources}
    if len(distinct_hosts) < min_sources or data.get("contradictions"):
        data["confidence"] = "low"
    data.setdefault("confidence", "medium")
    return data


class _HTTPSearch:
    def search(self, query: str) -> list[dict]:  # -> [{url,title,snippet,date}]
        raise NotImplementedError


class TavilySearch(_HTTPSearch):
    @retry(stop=stop_after_attempt(3), wait=wait_exponential(min=1, max=10), reraise=True)
    def search(self, query: str) -> list[dict]:
        r = httpx.post("https://api.tavily.com/search", timeout=30, json={
            "api_key": env("TAVILY_API_KEY"), "query": query, "topic": "news", "max_results": 6, "days": 3})
        r.raise_for_status()
        return [{"url": x["url"], "title": x.get("title", ""), "snippet": x.get("content", "")[:500],
                 "date": x.get("published_date", "")} for x in r.json().get("results", [])]


class SerperSearch(_HTTPSearch):
    @retry(stop=stop_after_attempt(3), wait=wait_exponential(min=1, max=10), reraise=True)
    def search(self, query: str) -> list[dict]:
        r = httpx.post("https://google.serper.dev/news", timeout=30, headers={"X-API-KEY": env("SERPER_API_KEY")},
                       json={"q": query, "gl": "kr", "hl": "ko", "num": 8})
        r.raise_for_status()
        return [{"url": x["link"], "title": x.get("title", ""), "snippet": x.get("snippet", ""),
                 "date": x.get("date", "")} for x in r.json().get("news", [])]


class NewsRSSSearch(_HTTPSearch):
    """구글 뉴스 RSS (무료, 키 불필요). 최근 며칠 한국어 기사 제목·언론사·요약."""

    LOCALE = {"ko": ("ko", "KR", "KR:ko"), "ja": ("ja", "JP", "JP:ja")}

    def __init__(self, days: int = 3, http: httpx.Client | None = None, lang: str = "ko"):
        self.days = days
        self.hl, self.gl, self.ceid = self.LOCALE.get(lang, self.LOCALE["ko"])
        self.http = http or httpx.Client(timeout=20, follow_redirects=True,
                                         headers={"User-Agent": "Mozilla/5.0 trend-shorts-agent"})

    @retry(stop=stop_after_attempt(3), wait=wait_exponential(min=1, max=10), reraise=True)
    def search(self, query: str) -> list[dict]:
        import html as _html
        import re as _re
        import xml.etree.ElementTree as ET
        r = self.http.get("https://news.google.com/rss/search",
                          params={"q": f"{query} when:{self.days}d", "hl": self.hl, "gl": self.gl, "ceid": self.ceid})
        r.raise_for_status()
        out = []
        for item in ET.fromstring(r.content).iter("item"):
            src = item.find("source")
            desc = _html.unescape(_re.sub(r"<[^>]+>", " ", item.findtext("description", "")))
            out.append({"url": item.findtext("link", ""), "title": item.findtext("title", ""),
                        "snippet": " ".join(desc.split())[:300], "date": item.findtext("pubDate", ""),
                        "publisher": src.text if src is not None else "",
                        "publisher_url": src.get("url", "") if src is not None else ""})
        return out[:8]


PUBLISHERS = {
    "yna.co.kr": "연합뉴스", "yonhapnewstv.co.kr": "연합뉴스TV", "kbs.co.kr": "KBS", "imbc.com": "MBC",
    "sbs.co.kr": "SBS", "jtbc.co.kr": "JTBC", "ytn.co.kr": "YTN", "chosun.com": "조선일보", "joongang.co.kr": "중앙일보",
    "donga.com": "동아일보", "hani.co.kr": "한겨레", "khan.co.kr": "경향신문", "hankookilbo.com": "한국일보",
    "mk.co.kr": "매일경제", "hankyung.com": "한국경제", "sedaily.com": "서울경제", "mt.co.kr": "머니투데이",
    "newsis.com": "뉴시스", "news1.kr": "뉴스1", "edaily.co.kr": "이데일리", "etnews.com": "전자신문",
    "zdnet.co.kr": "지디넷코리아", "korea.kr": "정책브리핑", "nocutnews.co.kr": "노컷뉴스", "ohmynews.com": "오마이뉴스",
    "sportschosun.com": "스포츠조선", "sports.khan.co.kr": "스포츠경향", "osen.co.kr": "OSEN", "xportsnews.com": "엑스포츠뉴스",
    "news.naver.com": "네이버뉴스",
}


def publisher_of(url: str) -> str:
    host = urlparse(url).netloc.lower().removeprefix("www.").removeprefix("m.")
    for dom, name in PUBLISHERS.items():
        if host == dom or host.endswith("." + dom):
            return name
    return host


class NaverNewsSearch(_HTTPSearch):
    """네이버 뉴스 검색 API (무료, 하루 25,000회) — 언론사 '원문 기사 주소'를 바로 준다.
    키 발급: https://developers.naver.com/apps → 애플리케이션 등록 → 사용 API '검색' → Client ID / Secret"""

    def __init__(self, http: httpx.Client | None = None):
        self.http = http or httpx.Client(timeout=20)

    @retry(stop=stop_after_attempt(3), wait=wait_exponential(min=1, max=10), reraise=True)
    def search(self, query: str) -> list[dict]:
        import html as _html
        import re as _re
        r = self.http.get("https://openapi.naver.com/v1/search/news.json",
                          params={"query": query, "display": 10, "sort": "sim"},
                          headers={"X-Naver-Client-Id": env("NAVER_CLIENT_ID"),
                                   "X-Naver-Client-Secret": env("NAVER_CLIENT_SECRET")})
        r.raise_for_status()
        out = []
        for it in r.json().get("items", []):
            url = it.get("originallink") or it.get("link", "")
            clean = lambda t: _html.unescape(_re.sub(r"<[^>]+>", "", t or ""))  # noqa: E731
            out.append({"url": url, "title": clean(it.get("title")), "snippet": clean(it.get("description"))[:300],
                        "date": it.get("pubDate", ""), "publisher": publisher_of(url),
                        "naver_link": it.get("link", "")})
        return out


def make_searcher(provider: str, settings) -> _HTTPSearch:
    cls = {"tavily": TavilySearch, "serper": SerperSearch, "naver": NaverNewsSearch}.get(provider)
    return cls() if cls else NewsRSSSearch(lang=settings.script.language)


def resolve_provider(settings) -> str:
    p = settings.research.provider
    if settings.script.language != "ko" and p in ("auto", "naver"):   # 네이버 뉴스는 한국 기사만
        return "llm" if settings.llm.provider == "claude" else "news"
    if p == "auto":
        if env("NAVER_CLIENT_ID") and env("NAVER_CLIENT_SECRET"):
            return "naver"          # 원문 기사 주소를 바로 주는 네이버 뉴스 우선
        # Gemini 무료 등급은 구글 검색 한도가 매우 작아 구글 뉴스 RSS 사용
        return "llm" if settings.llm.provider == "claude" else "news"
    return p


def enrich_with_articles(results: list[dict], n: int = 3, fetch=None) -> list[dict]:
    """상위 기사 n건은 본문 전체를 읽어 사실을 풍부하게 + 정확한 제목·언론사 확보. 성공한 기사 목록 반환."""
    from .article import ArticleError, fetch_article
    fetch = fetch or fetch_article
    used = []
    for r in results:
        if len(used) >= n:
            break
        if "news.google.com" in r["url"]:  # 구글 뉴스 중계 주소는 본문을 읽을 수 없음
            continue
        try:
            art = fetch(r["url"])
        except (ArticleError, httpx.HTTPError, ValueError) as e:
            log.debug("기사 본문 읽기 실패 %s: %s", r["url"], e)
            continue
        r["snippet"] = (art.get("text") or r.get("snippet", ""))[:1500].replace("\n", " / ")
        r["title"] = art.get("title") or r["title"]
        r["publisher"] = r.get("publisher") if r.get("publisher") and "." not in r.get("publisher", "") \
            else (art.get("publisher") or r.get("publisher", ""))
        r["date"] = art.get("published") or r.get("date", "")
        r["fetched"] = True
        used.append({"url": r["url"], "title": r["title"], "publisher": r["publisher"], "published": r["date"],
                     "images": art.get("images", [])[:6], "image_license": art.get("image_license", "")})
    return used


def research_topic(ctx, topic: dict, searcher: _HTTPSearch | None = None, fetch=None) -> dict:
    s = ctx.settings
    titles = "\n".join(f"- {v.title}" for v in topic.get("_videos", [])) or "-"
    provider = resolve_provider(s)
    if provider in ("llm", "claude"):  # 선택한 LLM 의 내장 웹 검색 (Claude web search / Gemini Google 검색)
        prompt = load_prompt("research", topic=topic["title"], summary=topic["summary"],
                             searches=s.research.searches_per_topic, video_titles=titles)
        tool = ctx.llm.web_search_tool(max_uses=s.research.searches_per_topic + 1)
        try:
            data, res = ctx.llm.complete_json(prompt, tools=[tool])
            return finalize(data, s.research.min_sources, _searched_urls(res.content) or None)
        except Exception as e:  # noqa: BLE001
            from ..costs import BudgetExceeded
            if isinstance(e, BudgetExceeded) or s.llm.provider == "claude":
                raise
            log.warning("Gemini 구글 검색 실패(%s) → 구글 뉴스 RSS 로 조사", str(e)[:120])
            provider = "news"

    if searcher is None:
        searcher = make_searcher(provider, s)
    queries = [topic["title"]] + [f"{topic['title']} {a}" for a in topic.get("angle_ideas", [])]
    if provider in ("tavily", "serper"):
        queries.insert(1, f"{topic['title']} {'公式発表' if s.script.language == 'ja' else '공식 발표'}")
    results: list[dict] = []
    seen: set[str] = set()
    for q in queries[: s.research.searches_per_topic]:
        for r in searcher.search(q):
            if r["url"] not in seen:
                seen.add(r["url"])
                results.append(r)
        ctx.tracker.add(f"search_calls:{provider}", 1)
    results = results[:15]
    if not results:
        return finalize({"sources": [], "key_facts": [], "contradictions": [], "confidence": "low"},
                        s.research.min_sources, set())
    articles = enrich_with_articles(results, s.research.read_full_articles, fetch)
    results.sort(key=lambda r: not r.get("fetched"))   # 본문을 읽은 기사를 앞에
    urls = {r["url"] for r in results}
    lines = "\n".join(f"- [{r['date']}] {r.get('publisher', '')} | {r['title']} ({r['url']}): {r['snippet']}"
                      for r in results)
    prompt = load_prompt("research_summarize", topic=topic["title"], summary=topic["summary"], results=lines)
    data, _ = ctx.llm.complete_json(prompt, schema=RESEARCH_SCHEMA)
    data = finalize(data, s.research.min_sources, urls)
    data["articles"] = articles
    return attach_publishers(data, results)


def attach_publishers(data: dict, results: list[dict]) -> dict:
    """출처마다 언론사·제목을 검색 결과 기준으로 정확히 채움 (AI 가 적은 값보다 우선)."""
    by_url = {r["url"]: r for r in results}
    for src in data.get("sources", []):
        r = by_url.get(src["url"])
        if r:
            src["publisher"] = r.get("publisher") or src.get("publisher", "")
            src["title"] = r.get("title") or src.get("title", "")
    return data


def research(ctx, limit: int | None = None) -> dict[str, dict]:
    s = ctx.settings
    limit = limit or s.topics.max_topics_per_day
    rows = list(ctx.session.scalars(select(Topic).where(Topic.run_id == ctx.run.id).order_by(Topic.score.desc())))
    out: dict[str, dict] = {}
    for row in rows[:limit]:
        if row.research and row.status != "clustered":  # 조사 끝난 주제(뒤 단계에서 실패했어도)는 다시 조사 안 함
            out[row.key] = row.research
            continue
        topic = {"title": row.title, "summary": row.summary, "angle_ideas": row.angle_ideas, "_videos": row.videos}
        try:
            data = research_topic(ctx, topic)
        except Exception as e:  # 한 주제 실패가 전체를 멈추지 않게
            from ..costs import BudgetExceeded
            if isinstance(e, BudgetExceeded):
                raise
            log.exception("조사 실패: %s", row.title)
            row.status = "failed"
            continue
        data["topic_id"] = row.key
        row.research, row.confidence, row.status = data, data["confidence"], "researched"
        ctx.write_json(f"research/{row.key}.json", data)
        ctx.save()
        out[row.key] = data
        log.info("조사 완료: %s (출처 %d, 신뢰도 %s)", row.title, len(data["sources"]), data["confidence"])
    ctx.set_status("researched")
    return out


def research_from_article(ctx, art: dict, searcher: _HTTPSearch | None = None) -> dict:
    """기사 1건을 1차 출처로, 같은 소식의 다른 기사로 교차 확인해 사실 목록을 만든다."""
    s = ctx.settings
    results = [{"url": art["url"], "title": art["title"], "date": art.get("published", ""),
                "publisher": art.get("publisher", ""),
                "snippet": (art.get("description", "") + " / " + art.get("text", "")).replace("\n", " / ")[:3500]}]
    provider = resolve_provider(s)
    if searcher is None:
        searcher = make_searcher(provider, s)
    try:
        for r in searcher.search(art["title"][:60]):
            if r["url"] != art["url"] and len(results) < 9:
                results.append(r)
        ctx.tracker.add("search_calls:news", 1)
    except Exception as e:  # noqa: BLE001  교차 확인 실패해도 원문 기사만으로 진행
        log.warning("관련 기사 검색 실패(%s) → 원문 기사만으로 진행", e)
    lines = "\n".join(f"- [{r.get('date', '')}] {r.get('publisher', '')} | {r['title']} ({r['url']}): {r.get('snippet', '')}"
                      for r in results)
    prompt = load_prompt("research_summarize", topic=art["title"], summary=art.get("description", ""), results=lines)
    data, _ = ctx.llm.complete_json(prompt, schema=RESEARCH_SCHEMA)
    data = finalize(data, s.research.min_sources, {r["url"] for r in results})
    if not any(src["url"] == art["url"] for src in data["sources"]):  # 원문은 항상 출처에 남김
        data["sources"].insert(0, {"url": art["url"], "title": art["title"], "publisher": art.get("publisher", ""),
                                   "published_date": art.get("published", ""), "facts": data.get("key_facts", [])[:3]})
    data["origin_article"] = art["url"]
    data["articles"] = [{"url": art["url"], "title": art["title"], "publisher": art.get("publisher", ""),
                         "published": art.get("published", ""), "images": art.get("images", [])[:6],
                         "image_license": art.get("image_license", "")}]
    return attach_publishers(data, results)
