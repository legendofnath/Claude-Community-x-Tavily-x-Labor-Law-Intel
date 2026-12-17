"""Tests for the Build Day fixes in agents.py. No network: HTTP, Tavily and Claude are all faked."""
import agents
import db
from conftest import NEW_PDF, NEW_URL, OLD_PDF, OLD_URL, http

ANALYSIS = {"change_type": "wage or rate change", "update_type": "M", "summary": "New $16.50 rate", "clauses": [],
            "explanation": "Post the new version.", "revision_date": None, "revision_basis": "unknown",
            "effective_date": None, "statute": None, "confidence": 0.9}


def _plain_text(monkeypatch):
    monkeypatch.setattr(agents, "text_of", lambda content, ctype="", url="": content.decode()[9:] if content else "")


def _fake_web(monkeypatch, pages):
    monkeypatch.setattr(agents, "fetch", lambda url, timeout=25: pages.get(url, http(404, b"", url)))
    monkeypatch.setattr(agents, "t_extract", lambda urls, purpose="": {})


def _fake_analysis(monkeypatch):
    monkeypatch.setattr(agents, "analyze_change", lambda *a: dict(ANALYSIS))
    monkeypatch.setattr(agents, "ai_review", lambda *a: {"confidence": 0.9, "checks": []})


# ------------------------------------------------------------ bug 1: duplicate pending change
def test_check_twice_creates_one_pending_change(tmpdb, monkeypatch):
    _plain_text(monkeypatch)
    _fake_analysis(monkeypatch)
    _fake_web(monkeypatch, {OLD_URL: http(200, OLD_PDF, OLD_URL), NEW_URL: http(200, NEW_PDF, NEW_URL)})
    monkeypatch.setattr(agents, "find_newer_edition", lambda pid: NEW_URL)

    first = agents.detect_change(tmpdb.posting_id)
    second = agents.detect_change(tmpdb.posting_id)

    assert first["status"] == "new version"
    assert second["status"] in ("already pending", "unchanged")
    assert len(db.q("SELECT id FROM versions WHERE approval='pending'")) == 1
    assert len(db.q("SELECT id FROM changes")) == 1


def test_same_new_file_again_reports_already_pending(tmpdb, monkeypatch):
    _plain_text(monkeypatch)
    _fake_analysis(monkeypatch)
    _fake_web(monkeypatch, {NEW_URL: http(200, NEW_PDF, NEW_URL)})

    first = agents.detect_change(tmpdb.posting_id, candidate_url=NEW_URL)
    db.x("UPDATE versions SET content_hash=NULL WHERE id=?", (first["version_id"],))  # e.g. read via Tavily
    second = agents.detect_change(tmpdb.posting_id, candidate_url=NEW_URL)

    assert second["status"] == "already pending"
    assert second["change_id"] == first["change_id"]
    assert len(db.q("SELECT id FROM changes")) == 1


def test_rejected_version_is_not_the_baseline(tmpdb, monkeypatch):
    _plain_text(monkeypatch)
    _fake_analysis(monkeypatch)
    _fake_web(monkeypatch, {NEW_URL: http(200, NEW_PDF, NEW_URL)})
    first = agents.detect_change(tmpdb.posting_id, candidate_url=NEW_URL)
    db.x("UPDATE versions SET approval='rejected' WHERE id=?", (first["version_id"],))

    again = agents.detect_change(tmpdb.posting_id, candidate_url=NEW_URL)

    assert again["status"] == "new version"
    nums = [v["version_number"] for v in db.q("SELECT version_number FROM versions ORDER BY id")]
    assert nums == [0, 1, 2]       # no version number reused


# ------------------------------------------------------------ bug 2: structured output
def test_ask_json_sends_schema_and_returns_dict(fake_claude, tmpdb):
    fc = fake_claude([{"i": 2, "reason": "newest"}])
    out = agents.ask_json("pick", agents.PICK_SCHEMA)
    assert out == {"i": 2, "reason": "newest"}
    fmt = fc.calls[0]["output_config"]["format"]
    assert fmt["type"] == "json_schema" and fmt["schema"] is agents.PICK_SCHEMA


def test_ask_json_retries_when_fields_missing(fake_claude, tmpdb):
    fc = fake_claude([{"i": 1}, {"i": 1, "reason": "ok"}])
    assert agents.ask_json("pick", agents.PICK_SCHEMA) == {"i": 1, "reason": "ok"}
    assert len(fc.calls) == 2
    assert "missing" in db.q("SELECT result FROM agent_log ORDER BY id LIMIT 1")[0]["result"]


def test_ask_json_gives_default_after_retries(fake_claude, tmpdb):
    fake_claude(["not json", "still not json"])
    assert agents.ask_json("pick", agents.PICK_SCHEMA) == {}


def test_ask_json_falls_back_on_older_sdk(fake_claude, tmpdb):
    fake_claude([TypeError("unexpected keyword 'output_config'"), 'Here you go: {"i": 0, "reason": "x"}'])
    assert agents.ask_json("pick", agents.PICK_SCHEMA) == {"i": 0, "reason": "x"}


def test_schemas_are_strict_objects():
    def walk(s):
        if s.get("type") == "object":
            assert s["additionalProperties"] is False
            assert set(s["required"]) == set(s["properties"])
            for v in s["properties"].values():
                walk(v)
        if "items" in s:
            walk(s["items"])
    for schema in (agents.SCORES_SCHEMA, agents.PICK_SCHEMA, agents.ANALYSIS_SCHEMA, agents.SECOND_SCHEMA,
                   agents.RULE_SCHEMA, agents.ANSWER_SCHEMA):
        walk(schema)


# ------------------------------------------------------------ bug 3: blocked gov sites
def _sequence(monkeypatch, responses):
    calls = []

    def fake_fetch(url, timeout=25):
        calls.append(url)
        return responses[min(len(calls), len(responses)) - 1]
    monkeypatch.setattr(agents, "fetch", fake_fetch)
    monkeypatch.setattr(agents, "_sleep", lambda s: None)
    return calls


def test_check_link_retries_then_succeeds(tmpdb, monkeypatch):
    calls = _sequence(monkeypatch, [http(503, b"", OLD_URL), http(200, b"<title>Minimum Wage</title>", OLD_URL, "text/html")])
    assert agents.check_link(tmpdb.source_id) == "Healthy"
    assert len(calls) == 2


def test_blocked_site_falls_back_to_tavily_extract(tmpdb, monkeypatch):
    calls = _sequence(monkeypatch, [http(403, b"", OLD_URL)])
    monkeypatch.setattr(agents, "keys_ok", lambda: (True, True))
    monkeypatch.setattr(agents, "t_extract", lambda urls, purpose="": {OLD_URL: "California Minimum Wage poster"})

    assert agents.check_link(tmpdb.source_id) == "Healthy"
    assert len(calls) == len(agents.RETRY_DELAYS) + 1
    log = db.q("SELECT result FROM link_recovery_log ORDER BY id DESC LIMIT 1")[0]["result"]
    assert "Tavily Extract" in log


def test_blocked_site_without_readable_text_is_unreachable(tmpdb, monkeypatch):
    _sequence(monkeypatch, [http(403, b"", OLD_URL)])
    monkeypatch.setattr(agents, "keys_ok", lambda: (True, True))
    monkeypatch.setattr(agents, "t_extract", lambda urls, purpose="": {})
    assert agents.check_link(tmpdb.source_id) == "Unreachable"


def test_not_found_is_not_retried(tmpdb, monkeypatch):
    calls = _sequence(monkeypatch, [http(404, b"", OLD_URL)])
    assert agents.check_link(tmpdb.source_id) == "Broken"
    assert len(calls) == 1
