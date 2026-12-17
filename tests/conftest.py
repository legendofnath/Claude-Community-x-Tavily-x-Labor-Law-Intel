import hashlib
import json
import os
import sys
from types import SimpleNamespace

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import agents  # noqa: E402
import db  # noqa: E402

OLD_PDF = b"%PDF-1.4 old minimum wage poster $16.00"
NEW_PDF = b"%PDF-1.4 new minimum wage poster $16.50"
OLD_URL = "https://www.dir.ca.gov/wp/MW-2025.pdf"
NEW_URL = "https://www.dir.ca.gov/wp/MW-2026.pdf"


@pytest.fixture
def tmpdb(tmp_path, monkeypatch):
    """A fresh SQLite database with one California posting and an approved v0."""
    monkeypatch.setattr(db, "DATA", str(tmp_path))
    monkeypatch.setattr(db, "DB_PATH", str(tmp_path / "test.db"))
    monkeypatch.setattr(db, "ARCHIVE", str(tmp_path / "archive"))
    db.init()
    db.x("INSERT INTO jurisdictions(code,name,level,parent,country) VALUES('US-CA','California','state','US-FED','US')")
    db.x("INSERT INTO approved_domains VALUES('dir.ca.gov','US-CA',NULL,'test','2026-12-01')")
    pid = db.x("""INSERT INTO postings(jurisdiction,name,requirement,status,section)
                  VALUES('US-CA','Minimum Wage','required','Working','posters')""")
    sid = db.x("""INSERT INTO posting_sources(posting_id,language,url,source_class,link_health,original_url)
                  VALUES(?,?,?,?,?,?)""", (pid, "EN", OLD_URL, "official", "Not checked", OLD_URL))
    db.x("""INSERT INTO versions(posting_id,version_number,url,content_hash,extracted_text,approval,created_at)
            VALUES(?,?,?,?,?,?,?)""",
         (pid, 0, OLD_URL, hashlib.sha256(OLD_PDF).hexdigest(), "old minimum wage poster $16.00", "approved", db.now()))
    return SimpleNamespace(posting_id=pid, source_id=sid)


def http(status=200, content=b"", url=None, ctype="application/pdf"):
    return dict(status=status, final_url=url, content=content, ctype=ctype, error="" if status == 200 else "blocked")


class FakeClaude:
    """Stands in for anthropic.Anthropic(). Returns queued replies and records each request."""

    def __init__(self, replies):
        self.replies = list(replies)
        self.calls = []
        self.messages = self

    def create(self, **kw):
        self.calls.append(kw)
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        text = reply if isinstance(reply, str) else json.dumps(reply)
        return SimpleNamespace(content=[SimpleNamespace(type="text", text=text)], stop_reason="end_turn")


@pytest.fixture
def fake_claude(monkeypatch):
    def install(replies):
        fc = FakeClaude(replies)
        monkeypatch.setattr(agents, "_claude", fc)
        return fc
    return install
