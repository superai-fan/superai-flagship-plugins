"""Pure-stdlib SuperAI Link Parser engine (offline share-link resolver & SSRF guard).

Clean-room Python 3.12 implementation with zero network imports:
- Pure string/regex URL parser (no external URL or HTTP modules).
- Share-text URL extraction with CJK/ASCII trailing punctuation cleanup.
- Tracking query-parameter stripper preserving meaningful resource identifiers.
- SSRF-safe scheme, userinfo, obfuscated-host, and private-range validator.
- Multi-platform classifier (Bilibili, Douyin, Xiaohongshu, Weibo, Zhihu, GitHub, generic).
- OpenGraph, Twitter Card, canonical link, and JSON-LD HTML metadata extractor.
- Normalized media-card envelope builder with mockable fetcher injection.
- MCP-style TOOL_SPEC, handle_tool(name, arguments), and CLI main(argv).
"""

from __future__ import annotations

import argparse
import html
import json
import re
import sys
from html.parser import HTMLParser
from typing import Any, Callable

PLUGIN_ID = "superai-link-parser"
PLUGIN_VERSION = "1.0.0"
DEFAULT_MAX_TEXT_CHARS = 1200
DEFAULT_MAX_IMAGES = 9

SUPPORTED_PLATFORMS: tuple[str, ...] = (
    "bilibili",
    "douyin",
    "xiaohongshu",
    "weibo",
    "zhihu",
    "github",
    "generic",
)

_URL_SCHEME_RE = re.compile(r"^(?P<scheme>[A-Za-z][A-Za-z0-9+.\-]*)://(?P<rest>.*)$")
_TEXT_URL_RE = re.compile(r"(?:https?://)[^\s<>\"'`）)】\]}，。！？、；：“”‘’]+", re.IGNORECASE)
_TRAILING_PUNCT = ".,;:!?)]}>\"'"
_HEX_OR_OCT_INT_HOST_RE = re.compile(r"^(?:0x[0-9a-fA-F]+|0[0-7]+|\d+)$")
_IPV4_PARTS_RE = re.compile(r"^(\d{1,3})\.(\d{1,3})\.(\d{1,3})\.(\d{1,3})$")

_TRACKING_EXACT: frozenset[str] = frozenset({
    "fbclid",
    "gclid",
    "dclid",
    "msclkid",
    "mc_cid",
    "mc_eid",
    "vd_source",
    "buvid",
    "buvid3",
    "buvid4",
    "from_source",
    "from_spmid",
    "is_story_h5",
    "mid",
    "refer_from",
    "ref",
    "ref_src",
    "ref_url",
    "session_id",
    "share_from",
    "share_medium",
    "share_plat",
    "share_session_id",
    "share_source",
    "share_tag",
    "share_times",
    "source_id",
    "spm_id_from",
    "spm",
    "timestamp",
    "unique_k",
    "xsec_source",
    "xsec_token",
    "u_code",
    "iid",
    "did",
})
_TRACKING_PREFIXES: tuple[str, ...] = ("utm_", "share_", "spm_", "xsec_", "ga_")

_BILI_BV_RE = re.compile(r"/video/(BV[0-9A-Za-z]+)", re.IGNORECASE)
_BILI_AV_RE = re.compile(r"/video/(av\d+)", re.IGNORECASE)
_BILI_BANGUMI_RE = re.compile(r"/bangumi/play/((?:ep|ss)\d+)", re.IGNORECASE)
_BILI_DYNAMIC_RE = re.compile(r"/(?:opus/)?(\d{15,22})(?:/|$|\?)")
_BILI_READ_RE = re.compile(r"/read/(cv\d+)", re.IGNORECASE)
_BILI_LIVE_RE = re.compile(r"^/(\d+)(?:/|$|\?)")

_DY_VIDEO_RE = re.compile(r"/video/(\d+)")
_DY_NOTE_RE = re.compile(r"/note/(\d+)")

_XHS_NOTE_RE = re.compile(r"/(?:explore|discovery/item)/([0-9a-fA-F]{16,32})")
_XHS_USER_RE = re.compile(r"/user/profile/([0-9a-fA-F]{16,32})")

_WEIBO_STATUS_RE = re.compile(r"/(?:detail|\d+)/([0-9A-Za-z]{6,20})")
_ZHIHU_Q_ANS_RE = re.compile(r"/question/(\d+)(?:/answer/(\d+))?")
_ZHIHU_POST_RE = re.compile(r"/p/(\d+)")

_GH_REPO_RE = re.compile(r"^/([A-Za-z0-9_.\-]+)/([A-Za-z0-9_.\-]+)(?:/(issues|pull|blob|tree|releases)(?:/([^/]+))?)?")
_GH_USER_RE = re.compile(r"^/([A-Za-z0-9_.\-]+)/?$")


def _percent_decode(text: str) -> str:
    """Decode simple UTF-8 percent-encoded sequences without external helpers."""
    out = bytearray()
    i = 0
    length = len(text)
    while i < length:
        ch = text[i]
        if ch == "+" :
            out.append(ord(" "))
            i += 1
        elif ch == "%" and i + 2 < length:
            hex_pair = text[i + 1 : i + 3]
            try:
                out.append(int(hex_pair, 16))
                i += 3
                continue
            except ValueError:
                out.extend(ch.encode("utf-8"))
                i += 1
        else:
            out.extend(ch.encode("utf-8"))
            i += 1
    return out.decode("utf-8", errors="replace")


def parse_url_parts(raw_url: str) -> dict[str, Any]:
    """Parse an HTTP/HTTPS (or other scheme) URL using pure stdlib string logic."""
    text = raw_url.strip()
    match = _URL_SCHEME_RE.match(text)
    if not match:
        return {
            "valid": False,
            "raw": raw_url,
            "scheme": "",
            "userinfo": "",
            "host": "",
            "port": None,
            "path": "",
            "query": "",
            "query_pairs": [],
            "fragment": "",
        }
    scheme = match.group("scheme").lower()
    rest = match.group("rest")

    fragment = ""
    if "#" in rest:
        rest, fragment = rest.split("#", 1)
    query = ""
    if "?" in rest:
        rest, query = rest.split("?", 1)
    if "/" in rest:
        authority, path_tail = rest.split("/", 1)
        path = "/" + path_tail
    else:
        authority = rest
        path = "/"

    userinfo = ""
    host_port = authority
    if "@" in authority:
        userinfo, host_port = authority.rsplit("@", 1)

    host = ""
    port: int | None = None
    if host_port.startswith("["):
        end_idx = host_port.find("]")
        if end_idx != -1:
            host = host_port[1:end_idx].lower()
            tail = host_port[end_idx + 1 :]
            if tail.startswith(":") and tail[1:].isdigit():
                port = int(tail[1:])
        else:
            host = host_port.lower()
    elif ":" in host_port:
        h_part, p_part = host_port.rsplit(":", 1)
        host = h_part.lower()
        if p_part.isdigit():
            port = int(p_part)
        else:
            return {
                "valid": False,
                "raw": raw_url,
                "scheme": scheme,
                "userinfo": userinfo,
                "host": host,
                "port": None,
                "path": path,
                "query": query,
                "query_pairs": [],
                "fragment": fragment,
            }
    else:
        host = host_port.lower()

    pairs: list[tuple[str, str]] = []
    if query:
        for item in query.split("&"):
            if not item:
                continue
            if "=" in item:
                k, v = item.split("=", 1)
                pairs.append((_percent_decode(k), _percent_decode(v)))
            else:
                pairs.append((_percent_decode(item), ""))

    return {
        "valid": bool(scheme and host),
        "raw": raw_url,
        "scheme": scheme,
        "userinfo": userinfo,
        "host": host,
        "port": port,
        "path": path,
        "query": query,
        "query_pairs": pairs,
        "fragment": fragment,
    }


def _rebuild_url(parts: dict[str, Any], pairs: list[tuple[str, str]]) -> str:
    """Reassemble a clean URL string from parsed parts and filtered query pairs."""
    authority = parts["host"]
    if ":" in authority and not authority.startswith("["):
        authority = f"[{authority}]"
    if parts["port"] is not None:
        default_port = 80 if parts["scheme"] == "http" else 443 if parts["scheme"] == "https" else None
        if parts["port"] != default_port:
            authority = f"{authority}:{parts['port']}"
    if parts["userinfo"]:
        authority = f"{parts['userinfo']}@{authority}"
    query = ""
    if pairs:
        query = "?" + "&".join(f"{k}={v}" if v != "" else k for k, v in pairs)
    frag = f"#{parts['fragment']}" if parts["fragment"] else ""
    return f"{parts['scheme']}://{authority}{parts['path']}{query}{frag}"


def _is_private_numeric_host(host: str) -> tuple[bool, str]:
    """Detect loopback, RFC1918, link-local, CGNAT, and obfuscated numeric hosts."""
    if _HEX_OR_OCT_INT_HOST_RE.match(host):
        return (True, "obfuscated_numeric_host")
    ipv4 = _IPV4_PARTS_RE.match(host)
    if ipv4:
        octets = [int(x) for x in ipv4.groups()]
        if any(o > 255 for o in octets):
            return (True, "invalid_numeric_host")
        a, b = octets[0], octets[1]
        if a == 0:
            return (True, "unspecified_range")
        if a == 127:
            return (True, "loopback_range")
        if a == 10:
            return (True, "private_class_a")
        if a == 172 and 16 <= b <= 31:
            return (True, "private_class_b")
        if a == 192 and b == 168:
            return (True, "private_class_c")
        if a == 169 and b == 254:
            return (True, "link_local_metadata")
        if a == 100 and 64 <= b <= 127:
            return (True, "carrier_grade_nat")
        if a >= 224:
            return (True, "multicast_or_reserved")
    if ":" in host:
        low = host.lower().strip("[]")
        if low in ("::1", "::") or low.startswith("fe80:") or low.startswith("fc") or low.startswith("fd"):
            return (True, "ipv6_local_or_loopback")
        if low.startswith("::ffff:"):
            tail = low[7:]
            return _is_private_numeric_host(tail)
    return (False, "")


def validate_url_safety(url: str, *, allow_http: bool = True) -> dict[str, Any]:
    """Validate a URL against SSRF and unsafe-scheme risks."""
    parts = parse_url_parts(url)
    reasons: list[str] = []
    if not parts["valid"]:
        return {"safe": False, "url": url, "host": parts["host"], "scheme": parts["scheme"], "reasons": ["malformed_url"]}

    scheme = parts["scheme"]
    allowed_schemes = ("https", "http") if allow_http else ("https",)
    if scheme not in allowed_schemes:
        reasons.append(f"disallowed_scheme:{scheme}")

    if parts["userinfo"]:
        reasons.append("embedded_userinfo")

    host = parts["host"].rstrip(".")
    if not host:
        reasons.append("empty_host")
    elif host == "localhost" or host.endswith(".localhost") or host.endswith(".local") or host.endswith(".internal"):
        reasons.append("local_hostname")
    elif host.endswith(".arpa"):
        reasons.append("reverse_lookup_host")
    else:
        blocked, why = _is_private_numeric_host(host)
        if blocked:
            reasons.append(why)

    return {
        "safe": len(reasons) == 0,
        "url": url,
        "host": host,
        "scheme": scheme,
        "port": parts["port"],
        "reasons": reasons,
    }


def strip_tracking_params(url: str, *, extra_params: list[str] | None = None) -> dict[str, Any]:
    """Remove known tracking query parameters while keeping functional parameters."""
    parts = parse_url_parts(url)
    if not parts["valid"]:
        return {"ok": False, "original_url": url, "clean_url": url, "removed": [], "kept": []}
    extra = {k.lower() for k in (extra_params or [])}
    kept: list[tuple[str, str]] = []
    removed: list[str] = []
    for k, v in parts["query_pairs"]:
        kl = k.lower()
        if kl in _TRACKING_EXACT or kl in extra or kl.startswith(_TRACKING_PREFIXES):
            removed.append(k)
        else:
            kept.append((k, v))
    clean_url = _rebuild_url(parts, kept)
    return {
        "ok": True,
        "original_url": url,
        "clean_url": clean_url,
        "removed": removed,
        "kept": [k for k, _v in kept],
    }


def extract_urls(text: str, *, strip_tracking: bool = True) -> dict[str, Any]:
    """Extract and deduplicate HTTP/HTTPS URLs from arbitrary chat share text."""
    seen: set[str] = set()
    items: list[dict[str, Any]] = []
    for match in _TEXT_URL_RE.finditer(text or ""):
        raw = match.group(0).rstrip(_TRAILING_PUNCT)
        if not raw or raw in seen:
            continue
        seen.add(raw)
        stripped = strip_tracking_params(raw) if strip_tracking else {"clean_url": raw, "removed": []}
        clean = stripped["clean_url"]
        safety = validate_url_safety(clean)
        classified = classify_platform(clean)
        items.append({
            "raw_url": raw,
            "clean_url": clean,
            "removed_params": stripped["removed"],
            "platform": classified["platform"],
            "kind": classified["kind"],
            "safe": safety["safe"],
            "safety_reasons": safety["reasons"],
        })
    return {"count": len(items), "urls": items}


def classify_platform(url: str) -> dict[str, Any]:
    """Classify URL platform, resource kind, and extracted identifiers."""
    parts = parse_url_parts(url)
    host = parts["host"].rstrip(".")
    path = parts["path"]
    qmap = {k.lower(): v for k, v in parts["query_pairs"]}

    if not parts["valid"]:
        return {"platform": "generic", "kind": "invalid", "host": host, "ids": {}, "is_short_link": False}

    # Bilibili
    if host == "b23.tv":
        return {"platform": "bilibili", "kind": "short_link", "host": host, "ids": {"code": path.strip("/")}, "is_short_link": True}
    if host == "bilibili.com" or host.endswith(".bilibili.com"):
        m = _BILI_BV_RE.search(path)
        if m:
            ids: dict[str, str] = {"bvid": m.group(1)}
            if "p" in qmap:
                ids["page"] = qmap["p"]
            return {"platform": "bilibili", "kind": "video", "host": host, "ids": ids, "is_short_link": False}
        m = _BILI_AV_RE.search(path)
        if m:
            return {"platform": "bilibili", "kind": "video", "host": host, "ids": {"aid": m.group(1)}, "is_short_link": False}
        m = _BILI_BANGUMI_RE.search(path)
        if m:
            return {"platform": "bilibili", "kind": "bangumi", "host": host, "ids": {"media_id": m.group(1)}, "is_short_link": False}
        m = _BILI_READ_RE.search(path)
        if m:
            return {"platform": "bilibili", "kind": "article", "host": host, "ids": {"cvid": m.group(1)}, "is_short_link": False}
        if host.startswith("t.") or "/opus/" in path:
            m = _BILI_DYNAMIC_RE.search(path)
            return {"platform": "bilibili", "kind": "dynamic", "host": host, "ids": {"dynamic_id": m.group(1)} if m else {}, "is_short_link": False}
        if host.startswith("live."):
            m = _BILI_LIVE_RE.search(path)
            return {"platform": "bilibili", "kind": "live", "host": host, "ids": {"room_id": m.group(1)} if m else {}, "is_short_link": False}
        return {"platform": "bilibili", "kind": "page", "host": host, "ids": {}, "is_short_link": False}

    # Douyin
    if host == "v.douyin.com":
        return {"platform": "douyin", "kind": "short_link", "host": host, "ids": {"code": path.strip("/")}, "is_short_link": True}
    if host == "douyin.com" or host.endswith(".douyin.com"):
        m = _DY_VIDEO_RE.search(path)
        if m:
            return {"platform": "douyin", "kind": "video", "host": host, "ids": {"aweme_id": m.group(1)}, "is_short_link": False}
        m = _DY_NOTE_RE.search(path)
        if m:
            return {"platform": "douyin", "kind": "gallery", "host": host, "ids": {"note_id": m.group(1)}, "is_short_link": False}
        return {"platform": "douyin", "kind": "page", "host": host, "ids": {}, "is_short_link": False}

    # Xiaohongshu
    if host == "xhslink.com":
        return {"platform": "xiaohongshu", "kind": "short_link", "host": host, "ids": {"code": path.strip("/")}, "is_short_link": True}
    if host == "xiaohongshu.com" or host.endswith(".xiaohongshu.com"):
        m = _XHS_NOTE_RE.search(path)
        if m:
            return {"platform": "xiaohongshu", "kind": "note", "host": host, "ids": {"note_id": m.group(1)}, "is_short_link": False}
        m = _XHS_USER_RE.search(path)
        if m:
            return {"platform": "xiaohongshu", "kind": "profile", "host": host, "ids": {"user_id": m.group(1)}, "is_short_link": False}
        return {"platform": "xiaohongshu", "kind": "page", "host": host, "ids": {}, "is_short_link": False}

    # Weibo
    if host == "weibo.com" or host.endswith(".weibo.com") or host == "weibo.cn":
        m = _WEIBO_STATUS_RE.search(path)
        if m:
            return {"platform": "weibo", "kind": "post", "host": host, "ids": {"post_id": m.group(1)}, "is_short_link": False}
        return {"platform": "weibo", "kind": "page", "host": host, "ids": {}, "is_short_link": False}

    # Zhihu
    if host == "zhihu.com" or host.endswith(".zhihu.com"):
        m = _ZHIHU_Q_ANS_RE.search(path)
        if m:
            ids = {"question_id": m.group(1)}
            if m.group(2):
                ids["answer_id"] = m.group(2)
                return {"platform": "zhihu", "kind": "answer", "host": host, "ids": ids, "is_short_link": False}
            return {"platform": "zhihu", "kind": "question", "host": host, "ids": ids, "is_short_link": False}
        if host.startswith("zhuanlan."):
            m = _ZHIHU_POST_RE.search(path)
            if m:
                return {"platform": "zhihu", "kind": "article", "host": host, "ids": {"article_id": m.group(1)}, "is_short_link": False}
        return {"platform": "zhihu", "kind": "page", "host": host, "ids": {}, "is_short_link": False}

    # GitHub
    if host == "github.com":
        m = _GH_REPO_RE.match(path)
        if m and m.group(1) not in ("features", "explore", "topics", "settings", "orgs", "marketplace"):
            owner, repo, sub, sub_id = m.group(1), m.group(2), m.group(3), m.group(4)
            ids = {"owner": owner, "repo": repo}
            if sub == "issues" and sub_id:
                ids["issue"] = sub_id
                return {"platform": "github", "kind": "issue", "host": host, "ids": ids, "is_short_link": False}
            if sub == "pull" and sub_id:
                ids["pull"] = sub_id
                return {"platform": "github", "kind": "pull_request", "host": host, "ids": ids, "is_short_link": False}
            return {"platform": "github", "kind": "repository", "host": host, "ids": ids, "is_short_link": False}
        m = _GH_USER_RE.match(path)
        if m and m.group(1):
            return {"platform": "github", "kind": "profile", "host": host, "ids": {"username": m.group(1)}, "is_short_link": False}
        return {"platform": "github", "kind": "page", "host": host, "ids": {}, "is_short_link": False}

    return {"platform": "generic", "kind": "web", "host": host, "ids": {}, "is_short_link": False}


class _MetaHTMLParser(HTMLParser):
    """Minimal HTML metadata collector (meta tags, title, canonical link, JSON-LD)."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.meta: dict[str, list[str]] = {}
        self.canonical: str = ""
        self.title_parts: list[str] = []
        self.ld_json_blocks: list[str] = []
        self._in_title = False
        self._in_ld_json = False
        self._ld_buf: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        low = tag.lower()
        attr_map = {k.lower(): (v or "") for k, v in attrs}
        if low == "title":
            self._in_title = True
        elif low == "meta":
            key = (attr_map.get("property") or attr_map.get("name") or "").strip().lower()
            content = attr_map.get("content", "").strip()
            if key and content:
                self.meta.setdefault(key, []).append(content)
        elif low == "link":
            rel = attr_map.get("rel", "").lower()
            href = attr_map.get("href", "").strip()
            if "canonical" in rel and href and not self.canonical:
                self.canonical = href
        elif low == "script":
            stype = attr_map.get("type", "").lower()
            if "ld+json" in stype:
                self._in_ld_json = True
                self._ld_buf = []

    def handle_endtag(self, tag: str) -> None:
        low = tag.lower()
        if low == "title":
            self._in_title = False
        elif low == "script" and self._in_ld_json:
            self._in_ld_json = False
            raw = "".join(self._ld_buf).strip()
            if raw:
                self.ld_json_blocks.append(raw)
            self._ld_buf = []

    def handle_data(self, data: str) -> None:
        if self._in_title:
            self.title_parts.append(data)
        if self._in_ld_json:
            self._ld_buf.append(data)


def _extract_from_jsonld(blocks: list[str]) -> dict[str, Any]:
    """Extract normalized hints from JSON-LD script blocks."""
    out: dict[str, Any] = {"images": [], "tags": []}
    for raw in blocks:
        try:
            obj = json.loads(raw)
        except json.JSONDecodeError:
            continue
        candidates = obj if isinstance(obj, list) else [obj]
        for node in candidates:
            if not isinstance(node, dict):
                continue
            if not out.get("title"):
                out["title"] = str(node.get("headline") or node.get("name") or "").strip()
            if not out.get("description"):
                out["description"] = str(node.get("description") or "").strip()
            if not out.get("published_at"):
                out["published_at"] = str(node.get("datePublished") or node.get("uploadDate") or "").strip()
            if not out.get("author"):
                author = node.get("author")
                if isinstance(author, dict):
                    out["author"] = str(author.get("name") or "").strip()
                elif isinstance(author, str):
                    out["author"] = author.strip()
            img = node.get("image")
            if isinstance(img, str) and img.strip():
                out["images"].append(img.strip())
            elif isinstance(img, list):
                out["images"].extend(str(x).strip() for x in img if isinstance(x, str) and x.strip())
            kw = node.get("keywords")
            if isinstance(kw, str):
                out["tags"].extend(t.strip() for t in kw.split(",") if t.strip())
            elif isinstance(kw, list):
                out["tags"].extend(str(t).strip() for t in kw if isinstance(t, str) and t.strip())
    return out


def extract_html_metadata(
    html_text: str,
    *,
    max_text_chars: int = DEFAULT_MAX_TEXT_CHARS,
    max_images: int = DEFAULT_MAX_IMAGES,
) -> dict[str, Any]:
    """Extract OpenGraph, Twitter Card, HTML meta, canonical URL, and JSON-LD."""
    parser = _MetaHTMLParser()
    parser.feed(html_text or "")
    parser.close()

    def _first(*keys: str) -> str:
        for k in keys:
            vals = parser.meta.get(k)
            if vals:
                return html.unescape(vals[0]).strip()
        return ""

    ld = _extract_from_jsonld(parser.ld_json_blocks)
    raw_title = _first("og:title", "twitter:title") or ld.get("title", "") or html.unescape("".join(parser.title_parts)).strip()
    raw_desc = _first("og:description", "twitter:description", "description") or ld.get("description", "")
    author = _first("author", "article:author", "twitter:creator") or ld.get("author", "")
    site_name = _first("og:site_name")
    og_type = _first("og:type")
    published = _first("article:published_time", "publish_date") or ld.get("published_at", "")

    images: list[str] = []
    for k in ("og:image", "twitter:image", "twitter:image:src"):
        images.extend(parser.meta.get(k, []))
    images.extend(ld.get("images", []))
    dedup_images: list[str] = []
    for img in images:
        if img and img not in dedup_images:
            dedup_images.append(img)

    tags: list[str] = []
    for kw in parser.meta.get("keywords", []):
        tags.extend(t.strip() for t in kw.split(",") if t.strip())
    tags.extend(ld.get("tags", []))
    dedup_tags = list(dict.fromkeys(tags))

    return {
        "title": raw_title[:300],
        "description": raw_desc[:max_text_chars],
        "author": author,
        "site_name": site_name,
        "og_type": og_type,
        "canonical_url": parser.canonical,
        "published_at": published,
        "cover": dedup_images[0] if dedup_images else "",
        "images": dedup_images[:max_images],
        "tags": dedup_tags[:20],
        "jsonld_count": len(parser.ld_json_blocks),
    }


FetcherFn = Callable[[str], str | dict[str, Any]]


class LinkParserEngine:
    """Offline share-link resolver with SSRF gate and injectable mockable fetcher."""

    def __init__(
        self,
        *,
        fetcher: FetcherFn | None = None,
        max_text_chars: int = DEFAULT_MAX_TEXT_CHARS,
        max_images: int = DEFAULT_MAX_IMAGES,
    ) -> None:
        self._fetcher = fetcher
        self._max_text_chars = max_text_chars
        self._max_images = max_images

    def parse_share(
        self,
        raw_input: str,
        *,
        html_content: str = "",
        strip_tracking: bool = True,
    ) -> dict[str, Any]:
        """Parse a URL or share-text snippet into a normalized media-card envelope."""
        extracted = extract_urls(raw_input, strip_tracking=strip_tracking)
        if extracted["count"] == 0:
            candidate = raw_input.strip()
            safety = validate_url_safety(candidate)
            return {
                "ok": False,
                "error": "no_http_url_found",
                "safety": safety,
                "platform": "generic",
                "kind": "invalid",
            }

        first = extracted["urls"][0]
        clean_url = first["clean_url"]
        safety = validate_url_safety(clean_url)
        classified = classify_platform(clean_url)

        if not safety["safe"]:
            return {
                "ok": False,
                "error": "ssrf_blocked",
                "url": first["raw_url"],
                "clean_url": clean_url,
                "platform": classified["platform"],
                "kind": classified["kind"],
                "safety": safety,
                "stripped_params": first["removed_params"],
            }

        card: dict[str, Any] = {
            "ok": True,
            "platform": classified["platform"],
            "kind": classified["kind"],
            "url": first["raw_url"],
            "clean_url": clean_url,
            "canonical_url": clean_url,
            "ids": classified["ids"],
            "is_short_link": classified["is_short_link"],
            "title": "",
            "author": "",
            "description": "",
            "site_name": classified["platform"],
            "cover": "",
            "images": [],
            "tags": [],
            "published_at": "",
            "stripped_params": first["removed_params"],
            "safety": safety,
            "source_mode": "offline_classify",
            "note": "",
            "extra_urls": [u["clean_url"] for u in extracted["urls"][1:]],
        }

        # Use explicit HTML snapshot when supplied
        if html_content:
            meta = extract_html_metadata(html_content, max_text_chars=self._max_text_chars, max_images=self._max_images)
            self._merge_meta(card, meta)
            card["source_mode"] = "html_snapshot"
            return card

        # Otherwise invoke optional mockable fetcher
        if self._fetcher is not None:
            try:
                fetched = self._fetcher(clean_url)
                if isinstance(fetched, str):
                    meta = extract_html_metadata(fetched, max_text_chars=self._max_text_chars, max_images=self._max_images)
                    self._merge_meta(card, meta)
                    card["source_mode"] = "fetcher_html"
                elif isinstance(fetched, dict):
                    self._merge_meta(card, fetched)
                    card["source_mode"] = "fetcher_json"
                else:
                    card["note"] = "unsupported_fetcher_payload"
            except (RuntimeError, ValueError, KeyError, OSError) as exc:
                card["note"] = f"fetcher_fallback:{exc}"
                card["source_mode"] = "offline_fallback"

        return card

    def _merge_meta(self, card: dict[str, Any], meta: dict[str, Any]) -> None:
        for field in ("title", "author", "published_at", "cover", "site_name", "canonical_url"):
            val = meta.get(field)
            if isinstance(val, str) and val.strip():
                card[field] = val.strip()[:300] if field == "title" else val.strip()
        desc = meta.get("description")
        if isinstance(desc, str) and desc.strip():
            card["description"] = desc.strip()[: self._max_text_chars]
        imgs = meta.get("images")
        if isinstance(imgs, list):
            card["images"] = [str(x).strip() for x in imgs if isinstance(x, str) and str(x).strip()][: self._max_images]
            if not card["cover"] and card["images"]:
                card["cover"] = card["images"][0]
        tags = meta.get("tags")
        if isinstance(tags, list):
            card["tags"] = [str(x).strip() for x in tags if isinstance(x, str) and str(x).strip()][:20]


TOOL_SPEC: list[dict[str, Any]] = [
    {
        "name": "link_extract_urls",
        "description": "Extract, deduplicate, strip tracking params, and classify URLs from share text.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "text": {"type": "string"},
                "strip_tracking": {"type": "boolean", "default": True},
            },
            "required": ["text"],
            "additionalProperties": False,
        },
    },
    {
        "name": "link_validate_safety",
        "description": "Validate a URL against SSRF, private-network, obfuscated-host, and disallowed-scheme risks.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "url": {"type": "string"},
                "allow_http": {"type": "boolean", "default": True},
            },
            "required": ["url"],
            "additionalProperties": False,
        },
    },
    {
        "name": "link_strip_tracking",
        "description": "Strip tracking query parameters from a URL while preserving functional identifiers.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "url": {"type": "string"},
                "extra_params": {"type": "array", "items": {"type": "string"}},
            },
            "required": ["url"],
            "additionalProperties": False,
        },
    },
    {
        "name": "link_classify_platform",
        "description": "Classify URL platform (Bilibili, Douyin, Xiaohongshu, Weibo, Zhihu, GitHub, generic) and extract IDs.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "url": {"type": "string"},
            },
            "required": ["url"],
            "additionalProperties": False,
        },
    },
    {
        "name": "link_parse_html_metadata",
        "description": "Extract OpenGraph, Twitter Card, canonical link, and JSON-LD metadata from raw HTML.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "html": {"type": "string"},
                "max_text_chars": {"type": "integer", "minimum": 1, "maximum": 10000, "default": DEFAULT_MAX_TEXT_CHARS},
                "max_images": {"type": "integer", "minimum": 1, "maximum": 50, "default": DEFAULT_MAX_IMAGES},
            },
            "required": ["html"],
            "additionalProperties": False,
        },
    },
    {
        "name": "link_parse_share",
        "description": "Parse a share-text snippet or URL into a normalized media-card envelope with SSRF validation.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "text": {"type": "string"},
                "html": {"type": "string", "default": ""},
                "strip_tracking": {"type": "boolean", "default": True},
            },
            "required": ["text"],
            "additionalProperties": False,
        },
    },
]

_DEFAULT_ENGINE = LinkParserEngine()


def handle_tool(name: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
    """Dispatch an MCP tool call to the link parser engine."""
    args = arguments if isinstance(arguments, dict) else {}
    if name == "link_extract_urls":
        return extract_urls(
            str(args.get("text", "")),
            strip_tracking=bool(args.get("strip_tracking", True)),
        )
    if name == "link_validate_safety":
        return validate_url_safety(
            str(args.get("url", "")),
            allow_http=bool(args.get("allow_http", True)),
        )
    if name == "link_strip_tracking":
        extra = args.get("extra_params")
        return strip_tracking_params(
            str(args.get("url", "")),
            extra_params=list(extra) if isinstance(extra, list) else None,
        )
    if name == "link_classify_platform":
        return classify_platform(str(args.get("url", "")))
    if name == "link_parse_html_metadata":
        return extract_html_metadata(
            str(args.get("html", "")),
            max_text_chars=int(args.get("max_text_chars", DEFAULT_MAX_TEXT_CHARS)),
            max_images=int(args.get("max_images", DEFAULT_MAX_IMAGES)),
        )
    if name == "link_parse_share":
        return _DEFAULT_ENGINE.parse_share(
            str(args.get("text", "")),
            html_content=str(args.get("html", "")),
            strip_tracking=bool(args.get("strip_tracking", True)),
        )
    raise ValueError(f"Unknown tool '{name}'.")


def main(argv: list[str] | None = None) -> int:
    """CLI entrypoint supporting --list-tools, --tool <name>, and --args '<json>'."""
    parser = argparse.ArgumentParser(prog=PLUGIN_ID, description="SuperAI Link Parser CLI")
    parser.add_argument("--list-tools", action="store_true", help="Print MCP TOOL_SPEC as JSON")
    parser.add_argument("--tool", type=str, default="", help="Tool name to invoke")
    parser.add_argument("--args", type=str, default="{}", help="JSON object of tool arguments")
    parsed = parser.parse_args(argv)

    if parsed.list_tools:
        print(json.dumps({"plugin_id": PLUGIN_ID, "version": PLUGIN_VERSION, "tools": TOOL_SPEC}, ensure_ascii=False, indent=2))
        return 0
    if not parsed.tool:
        parser.print_help(sys.stderr)
        return 2
    try:
        args_obj = json.loads(parsed.args)
    except json.JSONDecodeError as exc:
        print(json.dumps({"error": f"invalid_json_args: {exc}"}, ensure_ascii=False), file=sys.stderr)
        return 2
    if not isinstance(args_obj, dict):
        print(json.dumps({"error": "args_must_be_json_object"}, ensure_ascii=False), file=sys.stderr)
        return 2
    try:
        result = handle_tool(parsed.tool, args_obj)
    except (KeyError, ValueError) as exc:
        print(json.dumps({"error": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 1
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
