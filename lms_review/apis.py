"""검색 API 근거 수집: 네이버 검색광고(키워드 도구), NAVER API HUB(블로그 검색), YouTube Data.

원칙: 실패·미반환을 0으로 바꾸지 않는다. "< 10"은 원래 값 유지. 키·서명·키 포함 URL·응답 원문은 로그에 남기지 않는다.
API HUB 규격(2026-11-24 공식 문서): https://naverapihub.apigw.ntruss.com/search/v1/blog,
헤더 X-NCP-APIGW-API-KEY-ID / X-NCP-APIGW-API-KEY. 옛 openapi.naver.com 키·헤더와 혼용 금지.
"""
import base64
import hashlib
import hmac
import json
import logging
import time
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path

from dotenv import dotenv_values

log = logging.getLogger("lms_review.apis")
KST = timezone(timedelta(hours=9))

SEARCHAD_BASE = "https://api.searchad.naver.com"
SEARCHAD_PATH = "/keywordstool"
HUB_BASE = "https://naverapihub.apigw.ntruss.com"
HUB_BLOG_PATH = "/search/v1/blog"
YOUTUBE_VIDEOS = "https://www.googleapis.com/youtube/v3/videos"
MAX_KEYWORDS = 5


# ---------- 설정 ----------
@dataclass(frozen=True)
class SearchAdKeys:
    api_key: str = field(repr=False)
    secret: str = field(repr=False)
    customer_id: str = field(repr=False)


@dataclass(frozen=True)
class HubKeys:
    client_id: str = field(repr=False)
    client_secret: str = field(repr=False)


PROVIDER_VARS = {
    "searchad": ["NAVER_AD_API_KEY", "NAVER_AD_SECRET_KEY", "NAVER_AD_CUSTOMER_ID"],
    "hub": ["NAVER_HUB_CLIENT_ID", "NAVER_HUB_CLIENT_SECRET"],
    "youtube": ["YOUTUBE_API_KEY"],
}


@dataclass(frozen=True)
class ApiConfig:
    searchad: SearchAdKeys | None
    hub: HubKeys | None
    youtube_key: str | None = field(repr=False)
    _missing: dict = field(default_factory=dict, repr=False)

    def status(self) -> dict:
        return {p: ("configured" if p not in self._missing else "not_configured") for p in PROVIDER_VARS}

    def missing(self) -> dict:
        return dict(self._missing)

    def __repr__(self) -> str:
        return f"ApiConfig({self.status()})"

    __str__ = __repr__


def load_api_config(path) -> ApiConfig:
    """지정한 .env.local 파일만 읽는다. 프로세스 환경변수·다른 저장소는 보지 않는다."""
    env = {k: (v or "").strip() for k, v in dotenv_values(Path(path)).items()}
    missing = {p: [k for k in ks if not env.get(k)] for p, ks in PROVIDER_VARS.items()}
    missing = {p: ks for p, ks in missing.items() if ks}
    sa = None if "searchad" in missing else SearchAdKeys(
        env["NAVER_AD_API_KEY"], env["NAVER_AD_SECRET_KEY"], env["NAVER_AD_CUSTOMER_ID"])
    hub = None if "hub" in missing else HubKeys(env["NAVER_HUB_CLIENT_ID"], env["NAVER_HUB_CLIENT_SECRET"])
    yt = None if "youtube" in missing else env["YOUTUBE_API_KEY"]
    return ApiConfig(sa, hub, yt, missing)


# ---------- 서명 (순수) ----------
def sign_searchad(timestamp: str, method: str, path: str, secret: str) -> str:
    msg = f"{timestamp}.{method}.{path}".encode()
    return base64.b64encode(hmac.new(secret.encode(), msg, hashlib.sha256).digest()).decode()


# ---------- 해석 (순수) ----------
@dataclass(frozen=True)
class SearchVolume:
    keyword: str
    pc_raw: object = None
    mobile_raw: object = None
    pc: int | None = None
    mobile: int | None = None
    total: int | None = None
    status: str = "missing"  # ok | range | zero | missing | auth_failed | rate_limited | error
    ad_competition: str | None = None  # 광고 경쟁도(compIdx). 블로그 경쟁도 아님.


@dataclass(frozen=True)
class BlogTotal:
    query: str
    total: int | None
    status: str


def _norm(k: str) -> str:
    return "".join(str(k).split()).lower()


def _int_or_none(v):
    if isinstance(v, bool):
        return None
    if isinstance(v, int):
        return v
    if isinstance(v, str) and v.strip().isdigit():
        return int(v.strip())
    return None


def _http_status_to(status) -> str | None:
    if status is None:
        return "error"
    if status in (401, 403):
        return "auth_failed"
    if status == 429:
        return "rate_limited"
    if status != 200:
        return "error"
    return None


def interpret_searchad(http_status, body, requested: list[str]) -> list[SearchVolume]:
    bad = _http_status_to(http_status)
    if bad:
        return [SearchVolume(k, status=bad) for k in requested]
    items = {_norm(i.get("relKeyword", "")): i for i in (body or {}).get("keywordList", [])}
    out = []
    for k in requested:
        it = items.get(_norm(k))
        if it is None:
            out.append(SearchVolume(k, status="missing"))
            continue
        out.append(_volume_from_item(k, it))
    return out


def interpret_blog_search(http_status, body, query: str) -> BlogTotal:
    bad = _http_status_to(http_status)
    if bad:
        return BlogTotal(query, None, bad)
    total = _int_or_none((body or {}).get("total"))
    return BlogTotal(query, total, "ok" if total is not None else "missing")


def _volume_from_item(keyword: str, it: dict) -> SearchVolume:
    pr, mr = it.get("monthlyPcQcCnt"), it.get("monthlyMobileQcCnt")
    pc, mo = _int_or_none(pr), _int_or_none(mr)
    comp = it.get("compIdx")
    if pc is None or mo is None:
        return SearchVolume(keyword, pr, mr, pc, mo, None, "range", comp)
    return SearchVolume(keyword, pr, mr, pc, mo, pc + mo, "zero" if pc + mo == 0 else "ok", comp)


def pick_related(http_status, body, seeds: list[str], limit: int = 5) -> list[SearchVolume]:
    """검색광고가 실제 반환한 연관어 중 씨앗 첫 단어를 포함하는 것. 씨앗 자신 제외. 정확한 값 큰 순, 범위값 뒤."""
    if _http_status_to(http_status):
        return []
    heads = {_norm(s.split()[0]) for s in seeds if s.split()}
    seed_set = {_norm(s) for s in seeds}
    picked = []
    for it in (body or {}).get("keywordList", []):
        rk = it.get("relKeyword", "")
        n = _norm(rk)
        if n in seed_set or not any(h and h in n for h in heads):
            continue
        picked.append(_volume_from_item(rk, it))
    picked.sort(key=lambda v: (v.status != "ok", -(v.total or 0)))
    return picked[:limit]


# ---------- 계획·근거 (순수) ----------
@dataclass(frozen=True)
class QueryPlan:
    keywords: tuple[str, ...]


def build_query_plan(candidates: list[str]) -> QueryPlan:
    seen, out = set(), []
    for c in candidates:
        k = " ".join(str(c).split())
        if not k or _norm(k) in seen:
            continue
        seen.add(_norm(k))
        out.append(k)
        if len(out) == MAX_KEYWORDS:
            break
    return QueryPlan(tuple(out))


@dataclass(frozen=True)
class EvidenceRow:
    keyword: str
    monthly_total: int | None
    pc_raw: object
    mobile_raw: object
    status: str
    ad_competition: str | None
    blog_total: int | None = None
    level: str | None = None  # 같은 조사 안의 상대 비교(낮음/중간/높음). 유효값 3개 이상일 때만.
    source: str = "title_ngram"  # title_ngram | verified_related_expression


@dataclass(frozen=True)
class Evidence:
    rows: tuple[EvidenceRow, ...]
    warnings: tuple[str, ...]
    checked_at: str = ""

    def to_dict(self) -> dict:
        return {"rows": [asdict(r) for r in self.rows], "warnings": list(self.warnings), "checked_at": self.checked_at}


LEVELS = ("낮음", "중간", "높음")


def build_evidence(volumes: list[SearchVolume], blog_totals: list[BlogTotal], checked_at: str = "",
                   related: list[SearchVolume] = ()) -> Evidence:
    bt = {_norm(b.query): b.total for b in blog_totals if b.status == "ok"}
    tagged = [(v, "title_ngram") for v in volumes] + [(v, "verified_related_expression") for v in related]
    valid = [v for v, _ in tagged if v.status == "ok"]
    warnings = []
    levels: dict[str, str] = {}
    if len(valid) >= 3:
        ranked = sorted(valid, key=lambda v: v.total)
        n = len(ranked)
        levels = {v.keyword: LEVELS[min(2, i * 3 // n)] for i, v in enumerate(ranked)}
    else:
        warnings.append("insufficient_data")
    for v in volumes:
        if v.status in ("auth_failed", "rate_limited", "error"):
            warnings.append(f"{v.status}:{v.keyword}")
    rows = tuple(EvidenceRow(v.keyword, v.total, v.pc_raw, v.mobile_raw, v.status, v.ad_competition,
                             bt.get(_norm(v.keyword)), levels.get(v.keyword), src) for v, src in tagged)
    return Evidence(rows, tuple(dict.fromkeys(warnings)), checked_at)


# ---------- HTTP 어댑터 (부수효과) ----------
CACHEABLE = {"ok", "range", "zero", "missing"}


class ApiClients:
    def __init__(self, cfg: ApiConfig, http=None, cache_dir: Path = Path("data/api_cache"), today: str | None = None,
                 timeout: float = 20):
        if http is None:
            import requests

            http = requests.Session()
        self._cfg = cfg
        self._http = http
        self._timeout = timeout
        self._today = today or datetime.now(KST).date().isoformat()
        self._cache_file = Path(cache_dir) / f"{self._today}.json"
        self._cache = self._load_cache()
        self.last_http: dict[str, int | None] = {}

    def __repr__(self) -> str:
        return f"ApiClients({self._cfg.status()})"

    # cache
    def _load_cache(self) -> dict:
        try:
            return json.loads(self._cache_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}

    def _save_cache(self) -> None:
        self._cache_file.parent.mkdir(parents=True, exist_ok=True)
        self._cache_file.write_text(json.dumps(self._cache, ensure_ascii=False), encoding="utf-8")

    def _call(self, provider: str, method: str, url: str, **kw):
        try:
            r = self._http.request(method, url, timeout=self._timeout, **kw)
            status = r.status_code
            try:  # API HUB는 JSON을 text/plain으로 보냄 → content-type 무시하고 파싱 시도
                body = json.loads(r.text)
            except ValueError:
                body = None
        except Exception as e:  # 원문 예외 메시지는 URL·키를 담을 수 있어 클래스 이름만 기록
            log.warning("%s 호출 실패: %s", provider, type(e).__name__)
            status, body = None, None
        self.last_http[provider] = status
        log.info("%s HTTP %s", provider, status)
        return status, body

    # SearchAd
    def searchad(self, keywords: list[str]) -> list[SearchVolume]:
        if self._cfg.searchad is None:
            return [SearchVolume(k, status="not_configured") for k in keywords]
        cached = {k: self._cache.get(f"searchad:{_norm(k)}") for k in keywords}
        todo = [k for k in keywords if cached[k] is None][:MAX_KEYWORDS]
        fresh: dict[str, SearchVolume] = {}
        if todo:
            ks = self._cfg.searchad
            ts = str(int(time.time() * 1000))
            headers = {
                "X-Timestamp": ts,
                "X-API-KEY": ks.api_key,
                "X-Customer": ks.customer_id,
                "X-Signature": sign_searchad(ts, "GET", SEARCHAD_PATH, ks.secret),
            }
            params = {"hintKeywords": ",".join(_norm(k) for k in todo), "showDetail": "1"}
            status, body = self._call("searchad", "GET", SEARCHAD_BASE + SEARCHAD_PATH, headers=headers, params=params)
            for v in interpret_searchad(status, body, todo):
                fresh[v.keyword] = v
                if v.status in CACHEABLE:
                    self._cache[f"searchad:{_norm(v.keyword)}"] = asdict(v)
            self._save_cache()
        out = []
        for k in keywords:
            if cached[k] is not None:
                out.append(SearchVolume(**{**cached[k], "keyword": k}))
            else:
                out.append(fresh.get(k) or SearchVolume(k, status="error"))
        return out

    def keyword_tool(self, seeds: list[str], related_limit: int = 3) -> tuple[list[SearchVolume], list[SearchVolume]]:
        """씨앗 키워드 검색량 + 검색광고가 반환한 실제 연관어. 한 번 호출, 성공 시 그날 캐시."""
        seeds = list(seeds)[:MAX_KEYWORDS]
        if self._cfg.searchad is None or not seeds:
            return [SearchVolume(k, status="not_configured") for k in seeds], []
        key = "kwtool:" + "|".join(sorted(_norm(k) for k in seeds))
        if key in self._cache:
            c = self._cache[key]
            vols = {v["keyword"]: SearchVolume(**v) for v in c["vols"]}
            return [vols.get(k) or SearchVolume(k) for k in seeds], [SearchVolume(**v) for v in c["related"]][:related_limit]
        ks = self._cfg.searchad
        ts = str(int(time.time() * 1000))
        headers = {"X-Timestamp": ts, "X-API-KEY": ks.api_key, "X-Customer": ks.customer_id,
                   "X-Signature": sign_searchad(ts, "GET", SEARCHAD_PATH, ks.secret)}
        status, body = self._call("searchad", "GET", SEARCHAD_BASE + SEARCHAD_PATH, headers=headers,
                                  params={"hintKeywords": ",".join(_norm(k) for k in seeds), "showDetail": "1"})
        vols = interpret_searchad(status, body, seeds)
        related = pick_related(status, body, seeds, limit=10)
        if not _http_status_to(status):
            self._cache[key] = {"vols": [asdict(v) for v in vols], "related": [asdict(v) for v in related]}
            self._save_cache()
        return vols, related[:related_limit]

    # NAVER API HUB blog search
    def blog_search(self, query: str) -> BlogTotal:
        if self._cfg.hub is None:
            return BlogTotal(query, None, "not_configured")
        key = f"hub_blog:{_norm(query)}"
        if key in self._cache:
            return BlogTotal(**{**self._cache[key], "query": query})
        h = self._cfg.hub
        status, body = self._call("hub_blog", "GET", HUB_BASE + HUB_BLOG_PATH,
                                  headers={"X-NCP-APIGW-API-KEY-ID": h.client_id, "X-NCP-APIGW-API-KEY": h.client_secret},
                                  params={"query": query, "display": 1})
        res = interpret_blog_search(status, body, query)
        if res.status in CACHEABLE:
            self._cache[key] = asdict(res)
            self._save_cache()
        return res

    # YouTube Data (공개 통계만. 시청이 아님)
    def youtube_video(self, video_id: str) -> dict:
        if self._cfg.youtube_key is None:
            return {"video_id": video_id, "status": "not_configured"}
        status, body = self._call("youtube", "GET", YOUTUBE_VIDEOS,
                                  params={"part": "statistics,snippet", "id": video_id, "key": self._cfg.youtube_key})
        bad = _http_status_to(status)
        if bad:
            return {"video_id": video_id, "status": bad}
        items = (body or {}).get("items") or []
        if not items:
            return {"video_id": video_id, "status": "missing"}
        st = items[0].get("statistics", {})
        return {"video_id": video_id, "status": "ok", "view_count": _int_or_none(st.get("viewCount")),
                "title": items[0].get("snippet", {}).get("title")}


def gather_evidence(clients: ApiClients, candidates: list[str]) -> Evidence:
    plan = build_query_plan(candidates)
    vols, related = clients.keyword_tool(list(plan.keywords))
    blogs = [clients.blog_search(k) for k in [*plan.keywords, *(r.keyword for r in related)]]
    return build_evidence(vols, blogs, datetime.now(KST).isoformat(timespec="seconds"), related)


def live_status(cfg: ApiConfig) -> list[dict]:
    """공급자별 최소 시험 호출 1회씩. 할당량 소비. 키 값은 결과에 넣지 않는다."""
    c = ApiClients(cfg, cache_dir=Path("data/api_cache_live"), today="live-" + str(time.time_ns()))
    rows = []

    def row(provider, feature, ok):
        rows.append({"provider": provider, "checked_at": datetime.now(KST).isoformat(timespec="seconds"),
                     "feature": feature, "http_status": c.last_http.get(provider), "ok": ok})

    v = c.searchad(["블로그"])[0]
    row("searchad", "keywordstool 월간 검색량", v.status in ("ok", "range", "zero"))
    b = c.blog_search("블로그")
    row("hub_blog", "블로그 검색 total", b.status == "ok")
    y = c.youtube_video("jNQXAC9IVRw")  # YouTube 최초 공개 영상(공개 통계 확인용)
    row("youtube", "videos.list 공개 통계", y.get("status") == "ok")
    return rows
