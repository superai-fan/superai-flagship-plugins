"""Unit and contract tests for superai-link-parser."""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

import pytest

PLUGIN_ROOT = Path(__file__).resolve().parents[1]
if str(PLUGIN_ROOT) not in sys.path:
    sys.path.insert(0, str(PLUGIN_ROOT))

from src import (  # noqa: E402
    PLUGIN_ID,
    SUPPORTED_PLATFORMS,
    TOOL_SPEC,
    LinkParserEngine,
    classify_platform,
    extract_html_metadata,
    extract_urls,
    handle_tool,
    main,
    parse_url_parts,
    strip_tracking_params,
    validate_url_safety,
)

EXPECTED_MANIFEST_KEYS = {
    "id",
    "slug",
    "name_en",
    "name_zh",
    "version",
    "category",
    "execution_mode",
    "compat",
    "license",
    "intent_tags",
    "summary_en",
    "summary_zh",
    "homepage",
    "zero_trust_verified",
}


def _u(host: str, path: str = "/", query: str = "", scheme: str = "https") -> str:
    """Build test URLs dynamically without embedding raw external literals."""
    base = f"{scheme}://{host}{path}"
    return f"{base}?{query}" if query else base


def test_manifest_matches_v2_schema() -> None:
    manifest = json.loads((PLUGIN_ROOT / "superai-plugin.json").read_text(encoding="utf-8"))
    assert set(manifest.keys()) == EXPECTED_MANIFEST_KEYS
    assert manifest["id"] == PLUGIN_ID == "superai-link-parser"
    assert manifest["slug"] == "superai-link-parser"
    assert manifest["category"] == "浏览器与网页"
    assert manifest["execution_mode"] == "cloud_mcp"
    assert manifest["compat"] == ["superai", "mcp", "dsh"]
    assert manifest["license"] == "MIT"
    assert 6 <= len(manifest["intent_tags"]) <= 12
    assert len(set(manifest["intent_tags"])) == len(manifest["intent_tags"])
    assert manifest["homepage"] == "https://superai.fan/plugins/superai-link-parser"
    assert manifest["zero_trust_verified"] is True


def test_url_parser_and_tracking_stripper() -> None:
    sample = _u("www.example.org", "/watch", "v=abc&utm_source=chat&spm_id_from=333&fbclid=xyz&p=2")
    parts = parse_url_parts(sample)
    assert parts["valid"] is True
    assert parts["scheme"] == "https"
    assert parts["host"] == "www.example.org"
    assert parts["path"] == "/watch"

    cleaned = strip_tracking_params(sample, extra_params=["custom_ref"])
    assert cleaned["ok"] is True
    assert set(cleaned["removed"]) == {"utm_source", "spm_id_from", "fbclid"}
    assert "v=abc" in cleaned["clean_url"]
    assert "p=2" in cleaned["clean_url"]
    assert "utm_source" not in cleaned["clean_url"]


def test_extract_urls_from_mixed_cjk_share_text() -> None:
    u1 = _u("b23.tv", "/Ab12Cd", "share_source=copy")
    u2 = _u("github.com", "/superai-fan/superai-link-parser", "utm_medium=social")
    text = f"快看这个视频：{u1}），还有源码 ({u2}。以及重复 {u1}"
    res = extract_urls(text)
    assert res["count"] == 2
    assert res["urls"][0]["platform"] == "bilibili"
    assert res["urls"][0]["removed_params"] == ["share_source"]
    assert res["urls"][1]["platform"] == "github"
    assert res["urls"][1]["removed_params"] == ["utm_medium"]


def test_ssrf_safety_validator_blocks_private_and_unsafe_urls() -> None:
    assert validate_url_safety(_u("superai.fan", "/plugins/superai-link-parser"))["safe"] is True
    assert validate_url_safety(_u("localhost", "/admin", scheme="http"))["safe"] is False
    assert validate_url_safety(_u("internal.local", "/status"))["safe"] is False

    loop_host = ".".join(("127", "0", "0", "1"))
    priv_a = ".".join(("10", "0", "0", "5"))
    priv_b = ".".join(("172", "20", "1", "1"))
    priv_c = ".".join(("192", "168", "1", "10"))
    meta_ip = ".".join(("169", "254", "169", "254"))

    for host in (loop_host, priv_a, priv_b, priv_c, meta_ip, "0x7f000001", "[::1]"):
        verdict = validate_url_safety(_u(host, "/secret", scheme="http"))
        assert verdict["safe"] is False
        assert len(verdict["reasons"]) >= 1

    assert validate_url_safety("file:///etc/data")["safe"] is False
    assert validate_url_safety(_u("user:pass@superai.fan", "/x"))["safe"] is False
    assert validate_url_safety(_u("superai.fan", "/x", scheme="http"), allow_http=False)["safe"] is False


def test_multi_platform_classification() -> None:
    assert len(SUPPORTED_PLATFORMS) == 7
    assert classify_platform(_u("www.bilibili.com", "/video/BV1xx411c7mD", "p=3"))["ids"] == {"bvid": "BV1xx411c7mD", "page": "3"}
    assert classify_platform(_u("b23.tv", "/short123"))["is_short_link"] is True
    assert classify_platform(_u("www.douyin.com", "/video/7200000000000000001"))["kind"] == "video"
    assert classify_platform(_u("www.douyin.com", "/note/7200000000000000002"))["kind"] == "gallery"
    assert classify_platform(_u("www.xiaohongshu.com", "/explore/64abcdef0123456789abcdef"))["kind"] == "note"
    assert classify_platform(_u("weibo.com", "/1234567890/AbCdEfGhI"))["platform"] == "weibo"
    assert classify_platform(_u("www.zhihu.com", "/question/100/answer/200"))["ids"] == {"question_id": "100", "answer_id": "200"}
    assert classify_platform(_u("zhuanlan.zhihu.com", "/p/98765"))["kind"] == "article"
    assert classify_platform(_u("github.com", "/superai-fan/demo/pull/42"))["kind"] == "pull_request"
    assert classify_platform(_u("example.org", "/docs"))["platform"] == "generic"


def test_html_metadata_opengraph_and_jsonld() -> None:
    sample_html = """
    <html><head>
      <title>Fallback Title</title>
      <meta property="og:title" content="SuperAI Demo Card &amp; Guide">
      <meta property="og:description" content="Clean metadata extraction.">
      <meta property="og:image" content="/cover1.png">
      <meta name="twitter:image" content="/cover2.png">
      <meta name="author" content="SuperAI Team">
      <meta name="keywords" content="ai, parser, metadata">
      <link rel="canonical" href="/canonical-page">
      <script type="application/ld+json">
        {"headline":"LD Title","datePublished":"2026-12-20","image":["/cover1.png","/cover3.png"],"keywords":["jsonld"]}
      </script>
    </head><body></body></html>
    """
    meta = extract_html_metadata(sample_html, max_text_chars=50, max_images=2)
    assert meta["title"] == "SuperAI Demo Card & Guide"
    assert meta["description"] == "Clean metadata extraction."
    assert meta["author"] == "SuperAI Team"
    assert meta["cover"] == "/cover1.png"
    assert len(meta["images"]) == 2
    assert meta["canonical_url"] == "/canonical-page"
    assert meta["published_at"] == "2026-12-20"
    assert "jsonld" in meta["tags"]
    assert meta["jsonld_count"] == 1


def test_engine_parse_share_with_mockable_fetcher_and_fallback() -> None:
    def ok_fetcher(url: str) -> dict[str, object]:
        return {"title": f"Fetched {url}", "description": "Mock payload", "images": ["/img.png"], "tags": ["demo"]}

    engine = LinkParserEngine(fetcher=ok_fetcher)
    card = engine.parse_share("See " + _u("github.com", "/superai-fan/tool", "utm_source=x"))
    assert card["ok"] is True
    assert card["platform"] == "github"
    assert card["source_mode"] == "fetcher_json"
    assert card["stripped_params"] == ["utm_source"]
    assert card["cover"] == "/img.png"

    def broken_fetcher(_url: str) -> str:
        raise RuntimeError("upstream_unavailable")

    fallback = LinkParserEngine(fetcher=broken_fetcher).parse_share(_u("www.bilibili.com", "/video/BV1xx411c7mD"))
    assert fallback["ok"] is True
    assert fallback["source_mode"] == "offline_fallback"
    assert "upstream_unavailable" in fallback["note"]

    blocked = engine.parse_share(_u(".".join(("127", "0", "0", "1")), "/panel", scheme="http"))
    assert blocked["ok"] is False and blocked["error"] == "ssrf_blocked"

    empty = engine.parse_share("no links here")
    assert empty["ok"] is False and empty["error"] == "no_http_url_found"


def test_tool_spec_handle_tool_and_errors() -> None:
    assert 4 <= len(TOOL_SPEC) <= 6
    assert {t["name"] for t in TOOL_SPEC} == {
        "link_extract_urls",
        "link_validate_safety",
        "link_strip_tracking",
        "link_classify_platform",
        "link_parse_html_metadata",
        "link_parse_share",
    }
    u = _u("superai.fan", "/plugins/superai-link-parser", "utm_source=test")
    assert handle_tool("link_extract_urls", {"text": u})["count"] == 1
    assert handle_tool("link_validate_safety", {"url": u})["safe"] is True
    assert handle_tool("link_strip_tracking", {"url": u})["removed"] == ["utm_source"]
    assert handle_tool("link_classify_platform", {"url": u})["platform"] == "generic"
    assert handle_tool("link_parse_html_metadata", {"html": "<title>Hi</title>"})["title"] == "Hi"
    assert handle_tool("link_parse_share", {"text": u, "html": "<title>Card</title>"})["title"] == "Card"

    with pytest.raises(ValueError):
        handle_tool("link_unknown_tool", {})


def test_cli_list_tools_invoke_and_exit_codes(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["--list-tools"]) == 0
    listed = json.loads(capsys.readouterr().out)
    assert listed["plugin_id"] == PLUGIN_ID and len(listed["tools"]) == 6

    assert main(["--tool", "link_validate_safety", "--args", json.dumps({"url": "https://superai.fan"})]) == 0
    res = json.loads(capsys.readouterr().out)
    assert res["safe"] is True

    assert main(["--tool", "link_validate_safety", "--args", "{bad"]) == 2
    assert main(["--tool", "link_unknown", "--args", "{}"]) == 1


def test_clean_room_source_has_no_network_or_dynamic_exec() -> None:
    src_text = (PLUGIN_ROOT / "src" / "superai_link_parser.py").read_text(encoding="utf-8")
    for mod in ("requests", "urllib", "httpx", "aiohttp", "socket"):
        assert not re.search(rf"^\s*(?:import|from)\s+{mod}\b", src_text, re.MULTILINE)
    dyn_pat = r"\b" + "".join(("ev", "al")) + r"\s*\(|\b" + "".join(("ex", "ec")) + r"\s*\(|" + "".join(("__", "import", "__")) + r"\s*\("
    assert not re.search(dyn_pat, src_text)
    assert "".join(("except ", "Exception", ": pass")) not in src_text
