"""SQLite schema and helpers for Labor Law Posting Intelligence."""
import os
import sqlite3
from datetime import datetime
from urllib.parse import urlparse

BASE = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(BASE, "data")
DB_PATH = os.path.join(DATA, "llpi.db")
ARCHIVE = os.path.join(DATA, "archive")

DISCLAIMER = ("This is general information, not legal advice. "
              "Confirm with qualified counsel for your situation.")

SCHEMA = """
CREATE TABLE IF NOT EXISTS jurisdictions(
  code TEXT PRIMARY KEY, name TEXT, level TEXT, parent TEXT, zip_codes TEXT, country TEXT, owner TEXT);
CREATE TABLE IF NOT EXISTS agencies(
  id INTEGER PRIMARY KEY, name TEXT, jurisdiction TEXT, main_url TEXT, contact TEXT);
CREATE TABLE IF NOT EXISTS approved_domains(
  domain TEXT, jurisdiction TEXT, agency_id INTEGER, approved_by TEXT, approved_date TEXT,
  PRIMARY KEY(domain, jurisdiction));
CREATE TABLE IF NOT EXISTS postings(
  id INTEGER PRIMARY KEY, jurisdiction TEXT, name TEXT, item_type TEXT, form_number TEXT,
  statute TEXT, agency_id INTEGER, requirement TEXT, condition_reason TEXT, industry_tags TEXT,
  status TEXT, sku TEXT, section TEXT);
CREATE TABLE IF NOT EXISTS posting_sources(
  id INTEGER PRIMARY KEY, posting_id INTEGER, language TEXT, url TEXT, source_class TEXT,
  linked_from_official_url TEXT, link_health TEXT, last_checked TEXT, last_http_status TEXT,
  original_url TEXT);
CREATE TABLE IF NOT EXISTS versions(
  id INTEGER PRIMARY KEY, posting_id INTEGER, version_number INTEGER, url TEXT, file_path TEXT,
  content_hash TEXT, extracted_text TEXT, revision_date TEXT, revision_basis TEXT,
  effective_date TEXT, release_date TEXT, previous_version INTEGER, approval TEXT, created_at TEXT);
CREATE TABLE IF NOT EXISTS changes(
  id INTEGER PRIMARY KEY, version_id INTEGER, change_type TEXT, update_type TEXT, summary TEXT,
  details TEXT, explanation TEXT, ai_confidence REAL, ai_review TEXT, review_status TEXT,
  reviewer TEXT, reviewed_date TEXT, review_note TEXT);
CREATE TABLE IF NOT EXISTS applicability_rules(
  id INTEGER PRIMARY KEY, posting_id INTEGER, conditions TEXT, statute_basis TEXT,
  drafted_by TEXT, approved_by TEXT, status TEXT);
CREATE TABLE IF NOT EXISTS link_recovery_log(
  id INTEGER PRIMARY KEY, source_id INTEGER, ts TEXT, step TEXT, result TEXT, candidates TEXT,
  outcome TEXT);
CREATE TABLE IF NOT EXISTS upcoming_updates(
  id INTEGER PRIMARY KEY, jurisdiction TEXT, posting TEXT, reason TEXT, expected_release TEXT,
  actual_release TEXT, effective_date TEXT, status TEXT);
CREATE TABLE IF NOT EXISTS audits(
  id INTEGER PRIMARY KEY, jurisdiction TEXT, audit_date TEXT, auditor TEXT, findings TEXT);
CREATE TABLE IF NOT EXISTS agent_log(
  id INTEGER PRIMARY KEY, ts TEXT, tool TEXT, action TEXT, query TEXT, domains TEXT, result TEXT);
CREATE TABLE IF NOT EXISTS organizations(id INTEGER PRIMARY KEY, name TEXT);
CREATE TABLE IF NOT EXISTS locations(
  id INTEGER PRIMARY KEY, org_id INTEGER, name TEXT, address TEXT, city TEXT, state TEXT,
  zip TEXT, headcount INTEGER, industry TEXT, remote_workers INTEGER);
CREATE TABLE IF NOT EXISTS checklist_items(
  id INTEGER PRIMARY KEY, location_id INTEGER, posting_id INTEGER, version_id INTEGER,
  displayed INTEGER, date TEXT, confirmed_by TEXT);
CREATE TABLE IF NOT EXISTS customer_flags(
  id INTEGER PRIMARY KEY, location_id INTEGER, posting_id INTEGER, note TEXT, ts TEXT, status TEXT);
"""


def now():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def conn():
    os.makedirs(DATA, exist_ok=True)
    c = sqlite3.connect(DB_PATH, check_same_thread=False, timeout=30)
    c.row_factory = sqlite3.Row
    return c


def init():
    c = conn()
    c.executescript(SCHEMA)
    c.commit()
    return c


def q(sql, args=()):
    c = conn()
    rows = [dict(r) for r in c.execute(sql, args).fetchall()]
    c.close()
    return rows


def x(sql, args=()):
    c = conn()
    cur = c.execute(sql, args)
    c.commit()
    rid = cur.lastrowid
    c.close()
    return rid


def domain_of(url):
    try:
        d = urlparse(url).netloc.lower()
        return d[4:] if d.startswith("www.") else d
    except Exception:
        return ""


def approved_domains(jurisdiction=None):
    if jurisdiction:
        rows = q("SELECT domain FROM approved_domains WHERE jurisdiction=?", (jurisdiction,))
    else:
        rows = q("SELECT domain FROM approved_domains")
    return sorted({r["domain"] for r in rows})


def is_approved(url, jurisdiction=None):
    d = domain_of(url)
    if not d:
        return False
    for a in approved_domains(jurisdiction):
        if d == a or d.endswith("." + a):
            return True
    return False


def log_agent(tool, action, query="", domains="", result=""):
    x("INSERT INTO agent_log(ts,tool,action,query,domains,result) VALUES(?,?,?,?,?,?)",
      (now(), tool, action, str(query)[:500], str(domains)[:300], str(result)[:500]))


def log_human(action, item="", jurisdiction="", reviewer="", note=""):
    """Audit-trail entry for a person's review decision."""
    result = reviewer + (f": {note}" if note else "")
    log_agent("Human", action, item, jurisdiction, result)


def set_discontinued(posting_id, reviewer, note=""):
    x("UPDATE postings SET status='Discontinued' WHERE id=?", (posting_id,))
    x("UPDATE posting_sources SET link_health='Discontinued' WHERE posting_id=?", (posting_id,))
    p = q("SELECT name, jurisdiction FROM postings WHERE id=?", (posting_id,))
    if p:
        log_human("mark discontinued", p[0]["name"], p[0]["jurisdiction"], reviewer, note)


def approve_change(c, reviewer, note=""):
    """Human QC approval: publish the new version, point the source at it, and record who did it.
    `c` needs id, version_id, posting_id, url, name, jurisdiction and change_type."""
    x("UPDATE changes SET review_status='Approved', reviewer=?, reviewed_date=?, review_note=? WHERE id=?",
      (reviewer, now(), note, c["id"]))
    x("UPDATE versions SET approval='approved', release_date=? WHERE id=?", (now()[:10], c["version_id"]))
    x("UPDATE posting_sources SET url=?, link_health='Healthy', source_class='official' WHERE posting_id=?",
      (c["url"], c["posting_id"]))
    log_human("QC approve change", c["name"], c["jurisdiction"], reviewer, note)
    if (c.get("change_type") or "").lower() == "discontinued":
        set_discontinued(c["posting_id"], reviewer, "approved change says the posting is discontinued")


def log_recovery(source_id, step, result, candidates="", outcome=""):
    x("INSERT INTO link_recovery_log(source_id,ts,step,result,candidates,outcome) VALUES(?,?,?,?,?,?)",
      (source_id, now(), step, result[:1000], str(candidates)[:2000], outcome))


def current_version(posting_id, approved_only=True):
    sql = "SELECT * FROM versions WHERE posting_id=?"
    if approved_only:
        sql += " AND approval='approved'"
    sql += " ORDER BY version_number DESC LIMIT 1"
    r = q(sql, (posting_id,))
    return r[0] if r else None
