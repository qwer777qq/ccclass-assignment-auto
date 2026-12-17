"""네이버 블로그 본문 확보.

파이프라인: normalize_blog_url → (fetch: 부수효과) → parse_blog_post → judge_fetch_success.
실측(2026-12-16): m.blog.naver.com 글은 서버 렌더 HTML에 SmartEditor ONE 본문(.se-main-container)이 들어 있다.
"""
import re
import threading
import time
from dataclasses import dataclass
from urllib.parse import parse_qs, urlparse

from bs4 import BeautifulSoup

MIN_TEXT_BLOCKS = 3
MIN_BODY_CHARS = 200
ZERO_WIDTH = re.compile(r"[​‌‍﻿\xa0]")
OG_URL = re.compile(r"blog\.naver\.com/([^/?#\s]+)/(\d+)")


# ---------- 결과 타입 ----------
@dataclass(frozen=True)
class UnsupportedSource:
    url: str
    reason: str  # not_naver_blog | no_post_id


@dataclass(frozen=True)
class BodyFetchFailed:
    url: str
    reason: str  # unavailable | body_missing | title_missing | post_mismatch | fetch_error


@dataclass(frozen=True)
class Block:
    kind: str  # text | heading | quote | table | image | link
    text: str = ""
    src: str = ""


@dataclass(frozen=True)
class BlogPost:
    blog_id: str
    log_no: str
    title: str
    blocks: tuple[Block, ...]
    images: tuple[str, ...]
    links: tuple[str, ...]
    published: str = ""
    notices: tuple[str, ...] = ()  # 네이버가 본문 밖에 자동 표시하는 안내(쇼핑커넥트 수수료 배너 등)
    link_targets: tuple[tuple[str, str], ...] = ()  # (단축 주소, 링크 종류) — resolve_short_links가 채움

    @property
    def image_count(self) -> int:
        return len(self.images)

    @property
    def product_count(self) -> int:
        return sum(1 for b in self.blocks if b.kind == "product")

    @property
    def text_blocks(self) -> tuple[Block, ...]:
        return tuple(b for b in self.blocks if b.kind in ("text", "heading", "quote"))

    @property
    def first_lines(self) -> tuple[str, ...]:
        return tuple(b.text for b in self.text_blocks[:4])

    @property
    def body_text(self) -> str:
        return "\n".join(b.text for b in self.blocks if b.text)


# ---------- 1. URL 정규화 (순수) ----------
def normalize_blog_url(url: str) -> "str | UnsupportedSource":
    raw = (url or "").strip()
    u = urlparse(raw)
    host = (u.hostname or "").lower()
    if host not in ("blog.naver.com", "m.blog.naver.com"):
        return UnsupportedSource(raw, "not_naver_blog")
    parts = [p for p in u.path.split("/") if p]
    blog_id = log_no = None
    if parts and parts[0].lower().startswith("postview"):
        q = parse_qs(u.query)
        blog_id = (q.get("blogId") or [None])[0]
        log_no = (q.get("logNo") or [None])[0]
    elif len(parts) >= 2 and parts[1].isdigit():
        blog_id, log_no = parts[0], parts[1]
    if not blog_id or not log_no or not str(log_no).isdigit():
        return UnsupportedSource(raw, "no_post_id")
    return f"https://m.blog.naver.com/{blog_id}/{log_no}"


# ---------- 2. 파싱 (순수) ----------
def _clean(s: str) -> str:
    return re.sub(r"\s+", " ", ZERO_WIDTH.sub(" ", s or "")).strip()


def _img_src(img) -> str:
    return img.get("data-lazy-src") or img.get("src") or ""


def _parse_se_one(main) -> tuple[list[Block], list[str], list[str]]:
    blocks, images, links = [], [], []
    for comp in main.select(":scope > div.se-component"):
        cls = set(comp.get("class", []))
        paras = [_clean(p.get_text(" ")) for p in comp.select("p.se-text-paragraph")]
        paras = [p for p in paras if p]
        if "se-text" in cls:
            blocks += [Block("text", p) for p in paras]
        elif "se-sectionTitle" in cls:
            blocks += [Block("heading", p) for p in paras]
        elif "se-quotation" in cls:
            blocks += [Block("quote", p) for p in paras]
        elif "se-table" in cls:
            cells = [_clean(td.get_text(" ")) for td in comp.select("td, th")]
            blocks.append(Block("table", " | ".join(c for c in cells if c)))
        elif "se-image" in cls or "se-imageStrip" in cls or "se-imageGroup" in cls:
            for img in comp.select("img"):
                src = _img_src(img)
                images.append(src)
                blocks.append(Block("image", _clean(img.get("alt", "")), src))
        elif "se-shopping-connect" in cls:  # 쇼핑커넥트 상품 카드 (실측 2026-12-17)
            a = comp.select_one("a[href]")
            t = comp.select_one(".se-shopping-connect-title")
            if a:
                links.append(a["href"])
                blocks.append(Block("product", _clean(t.get_text(" ")) if t else "", a["href"]))
        elif "se-oglink" in cls:
            a = comp.select_one("a[href]")
            if a:
                links.append(a["href"])
                blocks.append(Block("link", "", a["href"]))
        else:
            blocks += [Block("text", p) for p in paras]
        for a in comp.select("a.se-link[href]"):
            links.append(a["href"])
    return blocks, images, links


def _parse_legacy(area) -> tuple[list[Block], list[str], list[str]]:
    blocks, images, links = [], [], []
    for img in area.select("img"):
        images.append(_img_src(img))
        blocks.append(Block("image", _clean(img.get("alt", "")), _img_src(img)))
    for a in area.select("a[href]"):
        links.append(a["href"])
    for p in area.select("p, div.se_textarea"):
        t = _clean(p.get_text(" "))
        if t:
            blocks.append(Block("text", t))
    if not any(b.kind == "text" for b in blocks):
        t = _clean(area.get_text(" "))
        if t:
            blocks.append(Block("text", t))
    return blocks, images, links


def parse_blog_post(html: str) -> BlogPost:
    soup = BeautifulSoup(html or "", "html.parser")
    og = soup.find("meta", attrs={"property": "og:url"})
    m = OG_URL.search(og.get("content", "")) if og else None
    blog_id, log_no = (m.group(1), m.group(2)) if m else ("", "")

    title_el = soup.select_one(".se-title-text, .se_title, h3.tit_h3")
    title = _clean(title_el.get_text(" ")) if title_el else ""

    main = soup.select_one("div.se-main-container")
    legacy = soup.select_one("#postViewArea, .post_ct #viewTypeSelector")
    if main is not None:
        blocks, images, links = _parse_se_one(main)
    elif legacy is not None:
        blocks, images, links = _parse_legacy(legacy)
    else:
        blocks, images, links = [], [], []

    date_el = soup.select_one(".blog_date, .se_publishDate")
    notices = tuple(dict.fromkeys(t for t in (_clean(el.get_text(" ")) for el in soup.select(".se-line-banner p")) if t))
    return BlogPost(blog_id, log_no, title, tuple(blocks), tuple(images), tuple(dict.fromkeys(links)),
                    _clean(date_el.get_text(" ")) if date_el else "", notices)


# ---------- 3. 성공 판정 (순수) ----------
def judge_fetch_success(post: BlogPost | None, url: str, http_status: int = 200) -> "BlogPost | BodyFetchFailed":
    if http_status in (404, 410) or post is None:
        return BodyFetchFailed(url, "unavailable")
    if not post.title and not post.blocks:
        return BodyFetchFailed(url, "unavailable")
    m = OG_URL.search(url)
    if m and post.log_no and post.log_no != m.group(2):
        return BodyFetchFailed(url, "post_mismatch")
    texts = post.text_blocks
    if len(texts) < MIN_TEXT_BLOCKS and sum(len(b.text) for b in texts) < MIN_BODY_CHARS:
        return BodyFetchFailed(url, "body_missing")
    if not post.title:
        return BodyFetchFailed(url, "title_missing")
    return post


# ---------- 오케스트레이션 (fetcher 주입) ----------
def fetch_blog_post(url: str, http_fetch, browser_fetch=None) -> "BlogPost | BodyFetchFailed | UnsupportedSource":
    mu = normalize_blog_url(url)
    if isinstance(mu, UnsupportedSource):
        return mu
    result = _try(mu, http_fetch)
    if isinstance(result, BodyFetchFailed) and result.reason in ("body_missing", "title_missing", "fetch_error") \
            and browser_fetch is not None:
        result = _try(mu, browser_fetch)
    return result


def _try(mu: str, fetcher) -> "BlogPost | BodyFetchFailed":
    try:
        status, html = fetcher(mu)
    except Exception:  # 네트워크 오류 원문은 로그에 남기지 않음
        return BodyFetchFailed(mu, "fetch_error")
    if status in (404, 410):
        return BodyFetchFailed(mu, "unavailable")
    return judge_fetch_success(parse_blog_post(html), mu, status)


# ---------- 부수효과 어댑터 ----------
MOBILE_UA = ("Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) AppleWebKit/605.1.15 "
             "(KHTML, like Gecko) Version/17.0 Mobile/15E148 Safari/604.1")
_MIN_INTERVAL = 1.0  # 초당 1회 이하
_last = [0.0]
_lock = threading.Lock()


def _throttle():
    with _lock:
        wait = _last[0] + _MIN_INTERVAL - time.monotonic()
        if wait > 0:
            time.sleep(wait)
        _last[0] = time.monotonic()


def requests_fetch(url: str) -> tuple[int, str]:
    import requests

    _throttle()
    r = requests.get(url, headers={"User-Agent": MOBILE_UA}, timeout=20)
    return r.status_code, r.text


def playwright_fetch(url: str) -> tuple[int, str]:
    from playwright.sync_api import sync_playwright

    _throttle()
    with sync_playwright() as p:
        b = p.chromium.launch()
        try:
            pg = b.new_page(user_agent=MOBILE_UA)
            resp = pg.goto(url, wait_until="networkidle", timeout=45000)
            return (resp.status if resp else 0), pg.content()
        finally:
            b.close()


# ---------- 링크 종류 (순수) + 단축 주소 풀기 (head_fn 주입) ----------
SHORT_LINK = re.compile(r"^https?://naver\.me/", re.I)


def classify_link(url: str) -> str:
    u = (url or "").lower()
    if "brandconnect.naver.com/affiliates" in u:
        return "쇼핑커넥트"
    if re.search(r"(smartstore|brand)\.naver\.com/[^/]+/products/", u):
        return "일반 스토어 상품"
    return "기타"


def resolve_short_links(post: BlogPost, head_fn) -> BlogPost:
    """naver.me 단축 주소의 목적지를 head_fn(url) → 목적지 URL|None 으로 얻어 링크 종류를 붙인다.

    요청 실패는 '확인 못 함'으로 남길 뿐 본문 확보 결과를 바꾸지 않는다.
    """
    targets = []
    for link in post.links:
        if not SHORT_LINK.match(link):
            continue
        try:
            dest = head_fn(link)
        except Exception:
            dest = None
        targets.append((link, classify_link(dest) if dest else "확인 못 함"))
    from dataclasses import replace as _replace
    return _replace(post, link_targets=tuple(targets))


def requests_head_location(url: str) -> str | None:
    """단축 주소의 이동 목적지(Location). 따라가지 않고 한 번만 묻는다."""
    import requests

    _throttle()
    r = requests.head(url, allow_redirects=False, timeout=10, headers={"User-Agent": MOBILE_UA})
    return r.headers.get("Location") if 300 <= r.status_code < 400 else None
