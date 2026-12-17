from __future__ import annotations

import json
import os
import re

os.environ.setdefault("PPTJET_SKIP_DB_STARTUP_TASKS", "1")
os.environ["DATABASE_URL"] = "sqlite:///:memory:"

import pytest

from app import create_app, db
from app.content_pages import LAST_UPDATED, iter_content_pages


@pytest.fixture(scope="module")
def client():
    app = create_app()
    with app.app_context():
        db.create_all()
    return app.test_client()


def _jsonld_types(html: str) -> set[str]:
    types = set()
    for block in re.findall(r'<script type="application/ld\+json">(.*?)</script>', html, re.S):
        data = json.loads(block)
        if isinstance(data, dict) and data.get("@type"):
            types.add(str(data["@type"]))
        elif isinstance(data, list):
            for item in data:
                if isinstance(item, dict) and item.get("@type"):
                    types.add(str(item["@type"]))
    return types


def test_content_pages_render_with_answer_lastmod_and_jsonld(client):
    failures = []
    for page in iter_content_pages():
        path = page["path"]
        resp = client.get(path)
        html = resp.get_data(as_text=True)
        h1_count = len(re.findall(r"<h1[\s>]", html))
        checks = {
            "status": resp.status_code == 200,
            "one_h1": h1_count == 1,
            "last_updated": ("Last updated" in html) if path != "/" else ("Last updated" not in html),
            "answer": '<p class="content-answer">' in html,
            "key_facts": "Key facts" in html,
            "speaker_notes": "Every PPTJet deck includes speaker notes on every slide" in html,
        }
        try:
            checks["jsonld"] = "WebPage" in _jsonld_types(html)
        except Exception as exc:  # noqa: BLE001
            checks["jsonld"] = False
            failures.append(f"{path}: invalid JSON-LD ({exc})")
        bad = [name for name, ok in checks.items() if not ok]
        if bad:
            failures.append(f"{path}: failed {', '.join(bad)}")
    assert not failures, "\n".join(failures[:20])


def test_new_content_pages_exist(client):
    for path in (
        "/how-to-make-a-presentation-from-a-topic-in-2-minutes",
        "/who-is-pptjet-for",
    ):
        resp = client.get(path)
        assert resp.status_code == 200, path
        html = resp.get_data(as_text=True)
        assert "HowTo" in _jsonld_types(html) or path.endswith("who-is-pptjet-for"), path


def test_robots_txt_allows_ai_crawlers(client):
    resp = client.get("/robots.txt")
    assert resp.status_code == 200
    text = resp.get_data(as_text=True)
    for agent in (
        "OAI-SearchBot",
        "GPTBot",
        "ChatGPT-User",
        "PerplexityBot",
        "ClaudeBot",
        "Google-Extended",
        "Bingbot",
        "Googlebot",
    ):
        assert f"User-agent: {agent}" in text
    assert "Sitemap:" in text


def test_llms_txt_exists(client):
    resp = client.get("/llms.txt")
    assert resp.status_code == 200
    text = resp.get_data(as_text=True)
    assert "# PPTJet" in text
    assert "https://pptjet.com/" in text


def test_sitemap_includes_content_pages_and_lastmod(client):
    resp = client.get("/sitemap.xml")
    assert resp.status_code == 200
    text = resp.get_data(as_text=True)
    assert "/how-to-make-a-presentation-from-a-topic-in-2-minutes" in text
    assert "/who-is-pptjet-for" in text
    assert LAST_UPDATED in text
