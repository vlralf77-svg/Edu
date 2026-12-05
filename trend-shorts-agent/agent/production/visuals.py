"""장면 비주얼 확보.

우선순위 (settings.production.visual_sources 순서):
  1. commons       — 장면의 실존 인물·기관·장소(visual_subject) 사진: Wikimedia Commons, 상업 이용 가능 라이선스만
  2. pexels_video  — 실제 촬영 스톡 영상 클립 (Pexels License, 무료 상업 이용)
  3. pixabay_video — 실제 촬영 스톡 영상 클립 (Pixabay Content License)
  4. pexels / pixabay — 스톡 사진
  마지막 대체: 그라디언트 + 키워드 타이포그래피 카드

라이선스·출처·작가는 메타로 저장해 영상 설명란 크레딧에 넣는다.
타인 YouTube 영상/썸네일·뉴스 방송 화면은 저작권 때문에 절대 사용하지 않는다.
"""
from __future__ import annotations

import hashlib
import html
import io
import shutil
import logging
import re
import textwrap
from pathlib import Path

import httpx
from PIL import Image, ImageDraw, ImageFilter
from tenacity import retry, stop_after_attempt, wait_exponential

from ..config import env
from .jatext import wrap
from .fonts import font

log = logging.getLogger(__name__)

# Wikimedia 정책상 식별 가능한 User-Agent 필요 (개인 정보는 넣지 않음)
USER_AGENT = "trend-shorts-agent/0.1 (automated short-form news tool; python-httpx)"
PALETTES = [((20, 24, 46), (72, 52, 160)), ((14, 40, 52), (16, 120, 130)), ((48, 18, 30), (170, 50, 70)),
            ((22, 22, 22), (90, 90, 100)), ((16, 36, 24), (40, 130, 80)), ((40, 30, 10), (190, 120, 30))]

# 상업 이용 + 수정(크롭) 가능한 라이선스만 허용
COMMONS_ALLOWED = re.compile(r"^(cc0|public domain|pd\b|pd-|cc[ -]by(-sa)?[ -]?\d|cc[ -]by(-sa)?$|attribution)", re.I)
COMMONS_FORBIDDEN = re.compile(r"(\bnc\b|\bnd\b|-nc|-nd|non-?commercial|no ?deriv|fair use)", re.I)
SKIP_TITLE = re.compile(r"(logo|icon|flag|map|coat.of.arms|signature|symbol|\.svg)", re.I)


def fit_font(text: str, max_w: int, size: int, font_path: str = "", min_size: int = 36):
    """text 가 max_w 안에 들어가도록 글자 크기를 줄인 폰트."""
    probe = ImageDraw.Draw(Image.new("RGB", (8, 8)))
    while size > min_size:
        f = font(size, font_path)
        if probe.textlength(text, font=f) <= max_w:
            return f
        size -= 4
    return font(min_size, font_path)


# ---------------------------------------------------------------- 이미지 가공
def crop_vertical(img: Image.Image, size: tuple[int, int]) -> Image.Image:
    w, h = size
    img = img.convert("RGB")
    scale = max(w / img.width, h / img.height)
    img = img.resize((round(img.width * scale), round(img.height * scale)), Image.LANCZOS)
    left, top = (img.width - w) // 2, (img.height - h) // 2
    return img.crop((left, top, left + w, top + h))


def fit_with_blur(img: Image.Image, size: tuple[int, int]) -> Image.Image:
    """가로 사진(인물 사진 등)을 얼굴이 잘리지 않게 세로 화면에 맞춤: 흐린 배경 + 가운데 원본."""
    w, h = size
    img = img.convert("RGB")
    if img.width / img.height <= w / h * 1.15:  # 이미 세로에 가까우면 그냥 크롭
        return crop_vertical(img, size)
    bg = crop_vertical(img, size).filter(ImageFilter.GaussianBlur(40))
    bg = Image.blend(bg, Image.new("RGB", size, (0, 0, 0)), 0.35)
    scale = w / img.width
    fg = img.resize((w, round(img.height * scale)), Image.LANCZOS)
    bg.paste(fg, (0, (h - fg.height) // 2))
    return bg


def typography_card(text: str, query: str, size: tuple[int, int], out: Path, font_path: str = "") -> dict:
    w, h = size
    seed = int(hashlib.md5((text + query).encode()).hexdigest(), 16)
    c1, c2 = PALETTES[seed % len(PALETTES)]
    img = Image.new("RGB", size, c1)
    grad = Image.linear_gradient("L").resize(size)
    img = Image.composite(Image.new("RGB", size, c2), img, grad)
    d = ImageDraw.Draw(img)
    for i in range(6):
        r = (seed >> (i * 4)) % 300 + 150
        cx, cy = (seed >> (i * 3)) % w, (seed >> (i * 5)) % h
        d.ellipse((cx - r, cy - r, cx + r, cy + r), outline=(255, 255, 255), width=2)
    img = img.filter(ImageFilter.GaussianBlur(2))
    d = ImageDraw.Draw(img)
    label = text or query
    f = font(130, font_path)
    lines = wrap(label, 7) or [label]
    y = h // 2 - len(lines) * 80
    for line in lines:
        tw = d.textlength(line, font=f)
        d.text(((w - tw) / 2, y), line, font=f, fill="white", stroke_width=4, stroke_fill=(0, 0, 0))
        y += 170
    img.save(out, quality=92)
    return {"source": "generated", "kind": "card", "license": "자체 생성", "query": query, "path": str(out)}


# ---------------------------------------------------------------- 검색 클라이언트
class _Client:
    def __init__(self, http: httpx.Client | None = None):
        self.http = http or httpx.Client(timeout=30, follow_redirects=True, headers={"User-Agent": USER_AGENT})

    def download(self, url: str, out: Path, max_mb: float = 80) -> Path:
        with self.http.stream("GET", url) as r:
            r.raise_for_status()
            size = 0
            with open(out, "wb") as f:
                for chunk in r.iter_bytes(1 << 16):
                    size += len(chunk)
                    if size > max_mb * 1024 * 1024:
                        raise ValueError(f"파일이 너무 큼 (> {max_mb}MB): {url}")
                    f.write(chunk)
        return out

    def download_image(self, url: str) -> Image.Image:
        r = self.http.get(url)
        r.raise_for_status()
        return Image.open(io.BytesIO(r.content))


class StockPhotoSearch(_Client):
    def __init__(self, provider: str, http: httpx.Client | None = None):
        super().__init__(http)
        self.provider = provider

    @retry(stop=stop_after_attempt(3), wait=wait_exponential(min=1, max=8), reraise=True)
    def search(self, query: str) -> list[dict]:
        if self.provider == "pexels" and (key := env("PEXELS_API_KEY")):
            r = self.http.get("https://api.pexels.com/v1/search", headers={"Authorization": key},
                              params={"query": query, "orientation": "portrait", "per_page": 10})
            r.raise_for_status()
            return [{"url": p["src"]["large2x"], "page": p["url"], "author": p.get("photographer", ""),
                     "license": "Pexels License (무료 상업적 이용)", "source": "pexels"}
                    for p in r.json().get("photos", [])]
        if self.provider in ("pixabay", "pixabay_illust", "pixabay_vector") and (key := env("PIXABAY_API_KEY")):
            r = self.http.get("https://pixabay.com/api/", params={
                "key": key, "q": query, "orientation": "vertical", "safesearch": "true", "per_page": 10,
                "image_type": {"pixabay_illust": "illustration", "pixabay_vector": "vector"}.get(self.provider, "photo")})
            r.raise_for_status()
            return [{"url": p["largeImageURL"], "page": p["pageURL"], "author": p.get("user", ""),
                     "license": "Pixabay Content License (무료 상업적 이용)", "source": "pixabay"}
                    for p in r.json().get("hits", [])]
        return []


# 하위 호환
StockSearch = StockPhotoSearch


def _pick_file(files: list[dict], target_h: int = 1920) -> dict | None:
    """세로 해상도가 목표에 가장 가깝고(너무 크지 않게) mp4 인 파일 선택."""
    cands = [f for f in files if f.get("link") or f.get("url")]
    cands = [f for f in cands if (f.get("file_type") or "video/mp4") == "video/mp4" and (f.get("height") or 0) >= 640]
    if not cands:
        return None
    return min(cands, key=lambda f: (abs(min(f["height"], f["width"]) - 1080), f["height"] * f["width"]))


class StockVideoSearch(_Client):
    def __init__(self, provider: str, http: httpx.Client | None = None):
        super().__init__(http)
        self.provider = provider

    @retry(stop=stop_after_attempt(3), wait=wait_exponential(min=1, max=8), reraise=True)
    def search(self, query: str, min_duration: float = 3) -> list[dict]:
        out = []
        if self.provider == "pexels_video" and (key := env("PEXELS_API_KEY")):
            r = self.http.get("https://api.pexels.com/videos/search", headers={"Authorization": key},
                              params={"query": query, "orientation": "portrait", "per_page": 10})
            r.raise_for_status()
            for v in r.json().get("videos", []):
                f = _pick_file(v.get("video_files", []))
                if f and v.get("duration", 0) >= min_duration:
                    out.append({"url": f["link"], "page": v.get("url", ""), "author": v.get("user", {}).get("name", ""),
                                "width": f["width"], "height": f["height"], "duration": v["duration"],
                                "license": "Pexels License (무료 상업적 이용)", "source": "pexels"})
        elif self.provider in ("pixabay_video", "pixabay_video_anim") and (key := env("PIXABAY_API_KEY")):
            params = {"key": key, "q": query, "safesearch": "true", "per_page": 10}
            if self.provider == "pixabay_video_anim":
                params["video_type"] = "animation"   # 만화·애니메이션 클립
            r = self.http.get("https://pixabay.com/api/videos/", params=params)
            r.raise_for_status()
            for v in r.json().get("hits", []):
                files = [{"url": x.get("url"), "link": x.get("url"), "width": x.get("width", 0),
                          "height": x.get("height", 0)} for x in v.get("videos", {}).values() if x.get("url")]
                f = _pick_file(files)
                if f and v.get("duration", 0) >= min_duration:
                    out.append({"url": f["link"], "page": v.get("pageURL", ""), "author": v.get("user", ""),
                                "width": f["width"], "height": f["height"], "duration": v["duration"],
                                "license": "Pixabay Content License (무료 상업적 이용)", "source": "pixabay"})
        # 세로 영상 우선
        out.sort(key=lambda c: 0 if c["height"] >= c["width"] else 1)
        return out


def _strip_html(s: str) -> str:
    return html.unescape(re.sub(r"<[^>]+>", "", s or "")).strip()


def commons_license_ok(short_name: str) -> bool:
    s = (short_name or "").strip()
    return bool(s) and bool(COMMONS_ALLOWED.search(s)) and not COMMONS_FORBIDDEN.search(s)


class CommonsSearch(_Client):
    """Wikimedia Commons: 실존 인물·기관·장소의 자유 라이선스 사진 (API 키 불필요)."""

    API = "https://commons.wikimedia.org/w/api.php"

    @retry(stop=stop_after_attempt(3), wait=wait_exponential(min=1, max=8), reraise=True)
    def search(self, subject: str) -> list[dict]:
        r = self.http.get(self.API, params={
            "action": "query", "format": "json", "generator": "search", "gsrnamespace": 6,
            "gsrsearch": f"{subject} filetype:bitmap", "gsrlimit": 15, "prop": "imageinfo",
            "iiprop": "url|extmetadata|size|mime", "iiurlwidth": 1600})
        r.raise_for_status()
        pages = sorted(r.json().get("query", {}).get("pages", {}).values(), key=lambda p: p.get("index", 0))
        out = []
        for p in pages:
            title = p.get("title", "")
            info = (p.get("imageinfo") or [{}])[0]
            meta = info.get("extmetadata", {})
            lic = meta.get("LicenseShortName", {}).get("value", "")
            if SKIP_TITLE.search(title) or info.get("mime") not in ("image/jpeg", "image/png"):
                continue
            if (info.get("width") or 0) < 600 or not commons_license_ok(lic):
                continue
            out.append({
                "url": info.get("thumburl") or info.get("url"), "page": info.get("descriptionurl", ""),
                "author": _strip_html(meta.get("Artist", {}).get("value", "")) or "unknown",
                "license": lic, "license_url": meta.get("LicenseUrl", {}).get("value", ""),
                "source": "wikimedia_commons", "title": title, "subject": subject,
                "note": "실존 인물 사진은 보도·해설 맥락에서만 사용 (초상권 주의)",
            })
        return out


class WikiLeadImage(_Client):
    """위키백과 문서의 대표 사진 = 그 인물·기관·장소의 '정확한' 사진.
    단, Wikimedia Commons 에 상업 이용 가능한 라이선스로 올라온 파일만 쓴다 (위키백과 자체에만 있는 비자유 이미지는 제외)."""

    def search(self, subject: str) -> list[dict]:
        out = []
        for lang in ("en", "ko"):
            try:
                r = self.http.get(f"https://{lang}.wikipedia.org/w/api.php", params={
                    "action": "query", "format": "json", "titles": subject, "redirects": 1,
                    "prop": "pageimages", "piprop": "name"})
                r.raise_for_status()
            except httpx.HTTPError:
                continue
            pages = r.json().get("query", {}).get("pages", {})
            names = [p.get("pageimage") for p in pages.values() if p.get("pageimage")]
            if not names:
                continue
            info = self._commons_info(names[0], subject)
            if info:
                out.append(info)
                break
        return out

    def _commons_info(self, filename: str, subject: str) -> dict | None:
        r = self.http.get(CommonsSearch.API, params={
            "action": "query", "format": "json", "titles": f"File:{filename}", "prop": "imageinfo",
            "iiprop": "url|extmetadata|size|mime", "iiurlwidth": 1600})
        r.raise_for_status()
        for p in r.json().get("query", {}).get("pages", {}).values():
            if "missing" in p or not p.get("imageinfo"):
                return None          # Commons 에 없음 = 위키백과 로컬 비자유 파일 → 사용 안 함
            info = p["imageinfo"][0]
            meta = info.get("extmetadata", {})
            lic = meta.get("LicenseShortName", {}).get("value", "")
            if not commons_license_ok(lic) or SKIP_TITLE.search(p.get("title", "")):
                return None
            return {"url": info.get("thumburl") or info.get("url"), "page": info.get("descriptionurl", ""),
                    "author": _strip_html(meta.get("Artist", {}).get("value", "")) or "unknown", "license": lic,
                    "source": "wikimedia_commons", "title": p.get("title", ""), "subject": subject,
                    "via": "wikipedia_lead", "note": "위키백과 대표 사진 (자유 라이선스)"}
        return None


# ---------------------------------------------------------------- 장면별 선택
class VisualFetcher:
    """한 영상 안에서 같은 소스 반복을 피하면서 장면별 비주얼을 확보한다."""

    def __init__(self, sources: list[str], size: tuple[int, int], font_path: str = "", clients: dict | None = None,
                 max_per_subject: int = 2, max_clip_mb: float = 80):
        self.sources = sources
        self.size = size
        self.font_path = font_path
        self.clients = clients or {}
        self.max_per_subject = max_per_subject
        self.max_clip_mb = max_clip_mb
        self.used: set[str] = set()
        self.subject_count: dict[str, int] = {}
        self.article_images: list[dict] = []   # producer 가 채움: [{url, article_url, publisher, license}]

    def client(self, name: str):
        if name not in self.clients:
            if name == "commons":
                self.clients[name] = CommonsSearch()
            elif name == "_article":
                self.clients[name] = _Client()
            elif name == "wiki_lead":
                self.clients[name] = WikiLeadImage()
            elif "_video" in name:
                self.clients[name] = StockVideoSearch(name)
            else:
                self.clients[name] = StockPhotoSearch(name)
        return self.clients[name]

    def _try(self, source: str, scene: dict, base: Path, duration: float) -> dict | None:
        query = scene.get("visual_query", "")
        subject = (scene.get("visual_subject") or "").strip()
        if source in ("commons", "wiki_lead"):
            if not subject or self.subject_count.get(subject, 0) >= self.max_per_subject:
                return None
            for c in self.client(source).search(subject):
                if c["url"] in self.used:
                    continue
                out = base.with_suffix(".jpg")
                fit_with_blur(self.client(source).download_image(c["url"]), self.size).save(out, quality=92)
                self.used.add(c["url"])
                self.subject_count[subject] = self.subject_count.get(subject, 0) + 1
                return {**c, "kind": "image", "path": str(out)}
            return None
        queries = [q.strip() for q in query.split("|") if q.strip()]  # 'a | b | c' → 구체적인 것부터 차례로
        for q in queries:
            got = self._try_query(source, q, base, duration)
            if got:
                return got
        return None

    def _try_query(self, source: str, query: str, base: Path, duration: float) -> dict | None:
        if "_video" in source:
            for c in self.client(source).search(query, min_duration=min(duration, 5)):
                if c["url"] in self.used:
                    continue
                out = base.with_suffix(".mp4")
                self.client(source).download(c["url"], out, self.max_clip_mb)
                self.used.add(c["url"])
                return {**c, "kind": "video", "query": query, "path": str(out),
                        "cartoon_native": source == "pixabay_video_anim"}
            return None
        for c in self.client(source).search(query):
            if c["url"] in self.used:
                continue
            out = base.with_suffix(".jpg")
            crop_vertical(self.client(source).download_image(c["url"]), self.size).save(out, quality=92)
            self.used.add(c["url"])
            return {**c, "kind": "image", "query": query, "path": str(out),
                    "cartoon_native": source == "pixabay_illust"}
        return None

    def fetch(self, scene: dict, base: Path, duration: float) -> dict:
        fixed = scene.get("fixed_visual")
        if fixed and Path(fixed.get("path", "")).exists():  # 🎨 명화·🎬 고전 영화: 미리 준비한 화면 (출처 정보 포함)
            out = base.with_suffix(Path(fixed["path"]).suffix)
            shutil.copyfile(fixed["path"], out)
            return {**fixed, "path": str(out)}
        user = scene.get("user_image")
        if user and Path(user).suffix.lower() in (".mp4", ".mov", ".webm", ".m4v") and Path(user).exists():
            out = base.with_suffix(Path(user).suffix.lower())
            shutil.copyfile(user, out)                      # 엑셀 asset_file 에 적은 직접 준비한 영상
            return {"source": "user", "kind": "video", "path": str(out), "license": "사용자 제공(권리 보유 확인)"}
        if user and Path(user).exists():  # 검토 화면에서 직접 올린 이미지 (권리 보유 확인)
            out = base.with_suffix(".jpg")
            fit_with_blur(Image.open(user), self.size).save(out, quality=92)
            return {"source": "user", "kind": "image", "path": str(out), "license": "사용자 제공(권리 보유 확인)"}
        if scene.get("card"):  # 엑셀 작업시트 text_card 등: 큰 자막 카드
            return typography_card(scene.get("on_screen_text", ""), scene.get("visual_query", ""), self.size,
                                   base.with_suffix(".jpg"), self.font_path)
        while self.article_images:  # 기사 사진은 장면 순서대로 먼저 사용
            a = self.article_images.pop(0)
            try:
                r = self.client("_article").http.get(a["url"], headers={"Referer": a["article_url"],
                                                                          "User-Agent": "Mozilla/5.0"})
                r.raise_for_status()
                img = Image.open(io.BytesIO(r.content))
                if min(img.size) < 360:
                    log.info("기사 사진이 너무 작아 건너뜀 (%s, %s)", img.size, a.get("url"))
                    continue
                out = base.with_suffix(".jpg")
                fit_with_blur(img, self.size).save(out, quality=92)
                kogl = a.get("license") == "kogl1"
                return {"source": "article", "kind": "image", "path": str(out), "url": a["url"],
                        "page": a["article_url"], "author": a.get("publisher", ""),
                        "license": "공공누리 제1유형(출처표시)" if kogl else "미리보기 전용 — 저작권 미확인",
                        "preview_only": not kogl}
            except Exception as e:  # noqa: BLE001
                log.warning("기사 사진 받기 실패 %s: %s", a.get("url"), e)
        for source in self.sources:
            if scene.get("photo_only") and "_video" in source:
                continue
            try:
                got = self._try(source, scene, base, duration)
            except Exception as e:  # 네트워크/쿼터/라이선스 문제 → 다음 소스
                log.warning("%s 실패(%s): %s", source, scene.get("visual_subject") or scene.get("visual_query"), e)
                continue
            if got:
                return got
        log.info("장면 %s: 쓸 수 있는 영상/사진 없음 → 타이포그래피 카드", scene.get("idx"))
        return typography_card(scene.get("on_screen_text", ""), scene.get("visual_query", ""), self.size,
                               base.with_suffix(".jpg"), self.font_path)


def fetch_visual(scene: dict, out: Path, size: tuple[int, int], provider: str, used: set[str],
                 search=None, font_path: str = "") -> dict:
    """사진 1장 확보 (단일 provider, 하위 호환용)."""
    fetcher = VisualFetcher([provider] if provider in ("pexels", "pixabay") else [], size, font_path,
                            clients={provider: search} if search else None)
    fetcher.used = used
    return fetcher.fetch(scene, out.with_suffix(""), 5.0)


def title_overlay(text: str, size: tuple[int, int], out: Path, font_path: str = "") -> None:
    """on_screen_text 상단 타이틀 (투명 PNG)."""
    w, h = size
    img = Image.new("RGBA", size, (0, 0, 0, 0))
    if text:
        d = ImageDraw.Draw(img)
        f = fit_font(text, w - 160, 92, font_path)
        tw = d.textlength(text, font=f)
        pad, y = 36, int(h * 0.12)
        d.rounded_rectangle(((w - tw) / 2 - pad, y - 20, (w + tw) / 2 + pad, y + 130), 28, fill=(0, 0, 0, 150))
        d.text(((w - tw) / 2, y), text, font=f, fill=(255, 225, 60), stroke_width=3, stroke_fill=(0, 0, 0))
    img.save(out)


def cta_overlay(overlay_path: Path, style: str, font_path: str = "", y_ratio: float = 0.60, lang: str = "ko") -> None:
    """마지막 장면 오버레이(상단 타이틀 PNG)에 [▶ 구독] [♥ 좋아요] 버튼 그래픽(또는 인사)을 합성."""
    img = Image.open(overlay_path).convert("RGBA")
    w, h = img.size
    d = ImageDraw.Draw(img)
    f = font(76, font_path)
    y = int(h * y_ratio)
    if style == "direct":
        names = ("▶ 登録", "♥ 高評価") if lang == "ja" else ("▶ 구독", "♥ 좋아요")
        buttons = [(names[0], (230, 33, 23), (255, 255, 255)), (names[1], (255, 255, 255), (30, 30, 30))]
        widths = [d.textlength(t, font=f) + 90 for t, _, _ in buttons]
        x = (w - sum(widths) - 40) / 2
        for (t, bg, fg), bw in zip(buttons, widths):
            d.rounded_rectangle((x + 6, y + 8, x + bw + 6, y + 128), 60, fill=(0, 0, 0, 90))  # 그림자
            d.rounded_rectangle((x, y, x + bw, y + 120), 60, fill=bg + (245,))
            d.text((x + 45, y + 16), t, font=f, fill=fg)
            x += bw + 40
    else:  # soft: 다정한 인사
        t = "またね！" if lang == "ja" else "또 만나요!~"
        tw = d.textlength(t, font=f)
        d.rounded_rectangle(((w - tw) / 2 - 50, y, (w + tw) / 2 + 50, y + 120), 60, fill=(255, 196, 0, 240))
        d.text(((w - tw) / 2, y + 16), t, font=f, fill=(40, 30, 0))
    img.save(overlay_path)


FRAME_BG = (15, 26, 43)            # 진한 남색
FRAME_BAND_Y, FRAME_BAND_H = 640, 608   # 가운데 16:9 영상 자리 (1080 폭 기준)
FRAME_YELLOW = (255, 196, 61)


def frame_background(video_title: str, label: str, size: tuple[int, int], out: Path, font_path: str = "") -> None:
    """액자형: 남색 배경 + 위 큰 제목·노란 밑줄 + 노란 장면 문구 + 영상 자리 위아래 점선. (영상은 composer 가 끼워 넣음)"""
    w, h = size
    sy = h / 1920
    img = Image.new("RGBA", size, FRAME_BG + (255,))
    d = ImageDraw.Draw(img)
    max_w = w - int(100 * sy)
    f = fit_font(video_title, max_w, int(80 * sy), font_path, min_size=int(66 * sy))
    if d.textlength(video_title, font=f) <= max_w:
        lines = [video_title]
    else:
        lines = wrap(video_title, max(len(video_title) // 2 + 2, 8))[:2]
        f = fit_font(max(lines, key=len), max_w, int(76 * sy), font_path)
    y = int(150 * sy) if len(lines) == 2 else int(200 * sy)
    bottom = y
    for line in lines:
        tw = d.textlength(line, font=f)
        d.text(((w - tw) / 2, y), line, font=f, fill=(255, 255, 255))
        bottom = d.textbbox(((w - tw) / 2, y), line, font=f)[3]
        y += int(98 * sy)
    uy = bottom + int(48 * sy)
    d.rectangle((w / 2 - 70, uy, w / 2 + 70, uy + int(8 * sy)), fill=FRAME_YELLOW)  # 짧은 노란 밑줄
    if label:
        fl = fit_font(label, w - int(80 * sy), int(58 * sy), font_path)
        tw = d.textlength(label, font=fl)
        d.text(((w - tw) / 2, int((FRAME_BAND_Y - 110) * sy)), label, font=fl, fill=FRAME_YELLOW)
    band_y, band_h = int(FRAME_BAND_Y * sy), int(FRAME_BAND_H * sy)
    for yy in (band_y - 8, band_y + band_h + 6):                                     # 위아래 점선
        for x in range(0, w, 28):
            d.rectangle((x, yy, x + 14, yy + 2), fill=(200, 210, 225, 200))
    img.save(out)


def style_overlay(style: str, video_title: str, text: str, size: tuple[int, int], out: Path, font_path: str = "",
                  show_card: bool = True) -> None:
    """스타일별 화면 위 그래픽.
    dynamic: 상단 검은 띠 + 큰 영상 제목(고정), 가운데 핵심 문구 카드(숫자·기록이 크게 '툭')
    cartoon: 상단 노란 말풍선 제목
    classic: 기존 상단 타이틀
    """
    if style == "classic":
        title_overlay(text if show_card else "", size, out, font_path)
        return
    if style == "frame":
        frame_background(video_title, text, size, out, font_path)
        return
    w, h = size
    img = Image.new("RGBA", size, (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    if style == "dynamic":
        band = int(h * 0.17)
        d.rectangle((0, 0, w, band), fill=(0, 0, 0, 235))
        f = font(78, font_path)
        lines = wrap(video_title, 13)[:2] or [""]
        y = (band - len(lines) * 96) // 2 + 6
        for line in lines:
            tw = d.textlength(line, font=f)
            d.text(((w - tw) / 2, y), line, font=f, fill=(255, 255, 255))
            y += 96
        d.rectangle((0, band - 10, w, band), fill=(255, 212, 0, 255))   # 노란 밑줄
        if text and show_card:
            fc = fit_font(text, w - 160, 118, font_path)
            tw = d.textlength(text, font=fc)
            cy = int(h * 0.40)
            pad = 44
            d.rounded_rectangle(((w - tw) / 2 - pad + 8, cy + 8, (w + tw) / 2 + pad + 8, cy + 170), 30,
                                fill=(0, 0, 0, 120))
            d.rounded_rectangle(((w - tw) / 2 - pad, cy, (w + tw) / 2 + pad, cy + 162), 30,
                                fill=(230, 33, 23, 245))
            d.text(((w - tw) / 2, cy + 18), text, font=fc, fill=(255, 255, 255))
    else:  # cartoon
        if text and show_card:
            f = fit_font(text, w - 180, 96, font_path)
            tw = d.textlength(text, font=f)
            y = int(h * 0.09)
            box = ((w - tw) / 2 - 50, y - 24, (w + tw) / 2 + 50, y + 140)
            d.rounded_rectangle((box[0] + 8, box[1] + 10, box[2] + 8, box[3] + 10), 70, fill=(40, 30, 20, 160))
            d.rounded_rectangle(box, 70, fill=(255, 230, 80, 250), outline=(40, 30, 20, 255), width=8)
            tail_x = w / 2 - 60
            d.polygon([(tail_x, box[3] - 4), (tail_x + 60, box[3] - 4), (tail_x + 10, box[3] + 60)],
                      fill=(255, 230, 80, 250), outline=(40, 30, 20, 255))
            d.text(((w - tw) / 2, y), text, font=f, fill=(40, 30, 20), stroke_width=2, stroke_fill=(255, 255, 255))
    img.save(out)


def source_credit(overlay_path: Path, text: str, font_path: str = "", y_ratio: float = 0.205,
                  left: bool = False) -> None:
    """장면 오버레이에 작은 출처 표기 (제목 아래, 오른쪽 정렬, 반투명 바탕)."""
    img = Image.open(overlay_path).convert("RGBA")
    w, h = img.size
    d = ImageDraw.Draw(img)
    f = font(40, font_path)
    tw = d.textlength(text, font=f)
    x, y = (48 if left else w - tw - 48), int(h * y_ratio)
    d.rounded_rectangle((x - 18, y - 8, x + tw + 18, y + 56), 18, fill=(0, 0, 0, 120))
    d.text((x, y), text, font=f, fill=(255, 255, 255, 235))
    img.save(overlay_path)


def preview_watermark(size: tuple[int, int], out: Path, font_path: str = "") -> None:
    """기사 사진 미리보기 영상 표시: 가운데 붉은 띠 '미리보기 · 업로드 금지'."""
    w, h = size
    img = Image.new("RGBA", size, (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    y = int(h * 0.48)
    d.rectangle((0, y, w, y + 150), fill=(200, 20, 20, 150))
    for text, yy, sz in (("미리보기 · 업로드 금지", y + 12, 64), ("기사 사진 저작권 미확인", y + 88, 44)):
        f = font(sz, font_path)
        tw = d.textlength(text, font=f)
        d.text(((w - tw) / 2, yy), text, font=f, fill=(255, 255, 255, 230))
    img.save(out)
