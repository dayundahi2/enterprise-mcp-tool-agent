import re
from html.parser import HTMLParser
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
HTML_PATH = ROOT / "src" / "api" / "static" / "index.html"


@pytest.fixture(scope="module")
def html() -> str:
    return HTML_PATH.read_text(encoding="utf-8")


@pytest.fixture(scope="module")
def script(html: str) -> str:
    m = re.search(r"<script>(.*)</script>", html, re.S)
    assert m, "inline script not found"
    return m.group(1)


class _Collector(HTMLParser):
    def __init__(self):
        super().__init__()
        self.ids = set()
        self.data_queries = []
        self.errors = []

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if "id" in attrs:
            self.ids.add(attrs["id"])
        if "data-query" in attrs:
            self.data_queries.append(attrs["data-query"])


def test_html_parses_and_has_required_ids(html):
    parser = _Collector()
    parser.feed(html)
    for required in [
        "queryInput",
        "runBtn",
        "resultPanel",
        "emptyState",
        "toolList",
        "badgePlanner",
        "metricsMini",
        "examples",
    ]:
        assert required in parser.ids
    assert len(parser.data_queries) == 6


def test_js_dollar_ids_all_exist_in_html(html, script):
    ids = set(re.findall(r'id="([^"]+)"', html))
    used = set(re.findall(r'\$\("([^"]+)"\)', script))
    assert used, "no $() id references found"
    assert used <= ids, f"missing ids referenced by JS: {sorted(used - ids)}"


def test_js_endpoints_match_api_and_key_render_functions_present(script, html):
    for endpoint in ["/health", "/tools", "/metrics", "/agent/run"]:
        assert endpoint in script
    for fn in ["renderResult", "renderTrace", "renderDraft", "renderMetricsEvidence", "renderCitations", "renderAnswer"]:
        assert f"function {fn}" in script
    for text in ["Tool 호출 트레이스", "지표 근거", "사람 승인 대기", "인용 근거", "최종 답변"]:
        assert text in html or text in script


def test_js_brackets_balanced(script):
    assert script.count("{") == script.count("}")
    assert script.count("(") == script.count(")")
    assert script.count("[") == script.count("]")


def test_example_queries_cover_answered_draft_abstained_blocked(orchestrator, html):
    queries = re.findall(r'data-query="([^"]+)"', html)
    statuses = []
    for q in queries:
        resp = orchestrator.run(q)
        statuses.append(resp["status"])
        if "롤백 초안" in q or "대응 초안" in q:
            assert resp["status"] == "answered"
            assert resp["action_draft"] is not None
            assert resp["action_draft"]["executed"] is False
    assert statuses.count("answered") == 4
    assert statuses.count("abstained") == 1
    assert statuses.count("blocked") == 1
