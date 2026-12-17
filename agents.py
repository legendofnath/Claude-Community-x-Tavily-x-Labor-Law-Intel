"""Tavily (live web) + Claude (reasoning) agents: link health, recovery,
change detection, AI review, rule drafting and Q&A. Every call is logged."""
import difflib
import hashlib
import io
import json
import os
import re
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime

import requests
from dotenv import load_dotenv

import db

load_dotenv(os.path.join(db.BASE, ".env"))

LARGE = os.getenv("CLAUDE_MODEL_LARGE", "claude-sonnet-5-5")
SMALL = os.getenv("CLAUDE_MODEL_SMALL", "claude-haiku-5-5")
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                    "(KHTML, like Gecko) Chrome/124.0 Safari/537.36 LaborLawPostingIntel/0.1"}
STOP = set("the and for all with under that this your from are new act law notice poster posters "
           "employees employee employers employer required private state federal of to in on a an is "
           "california virginia ontario".split())

_tavily = None
_claude = None


def keys_ok():
    return bool(os.getenv("TAVILY_API_KEY")), bool(os.getenv("ANTHROPIC_API_KEY"))


def tavily():
    global _tavily
    if _tavily is None:
        from tavily import TavilyClient
        _tavily = TavilyClient(api_key=os.environ["TAVILY_API_KEY"])
    return _tavily


def claude_client():
    global _claude
    if _claude is None:
        import anthropic
        _claude = anthropic.Anthropic()
    return _claude


# ---------------------------------------------------------------- wrappers
def t_search(query, include_domains=None, max_results=8, purpose="search"):
    kw = dict(query=query, search_depth="advanced", max_results=max_results)
    if include_domains:
        kw["include_domains"] = include_domains
    try:
        r = tavily().search(**kw)
        res = r.get("results", [])
        db.log_agent("Tavily", f"search ({purpose})", query, ",".join(include_domains or ["open web"]),
                     f"{len(res)} results: " + " | ".join(x["url"] for x in res[:4]))
        return res
    except Exception as e:
        db.log_agent("Tavily", f"search ({purpose})", query, ",".join(include_domains or []), f"ERROR {e}")
        return []


def t_extract(urls, purpose="extract"):
    urls = [u for u in urls if u][:10]
    if not urls:
        return {}
    try:
        r = tavily().extract(urls=urls, extract_depth="advanced")
        out = {x["url"]: x.get("raw_content") or "" for x in r.get("results", [])}
        db.log_agent("Tavily", f"extract ({purpose})", "", ",".join(db.domain_of(u) for u in urls),
                     f"{len(out)}/{len(urls)} extracted")
        return out
    except Exception as e:
        db.log_agent("Tavily", f"extract ({purpose})", "", ",".join(urls), f"ERROR {e}")
        return {}


def t_map(url, instructions, purpose="map"):
    try:
        r = tavily().map(url=url, max_depth=2, max_breadth=40, limit=200, instructions=instructions)
        res = r.get("results", [])
        db.log_agent("Tavily", f"map ({purpose})", instructions, db.domain_of(url), f"{len(res)} URLs mapped")
        return res
    except Exception as e:
        db.log_agent("Tavily", f"map ({purpose})", instructions, db.domain_of(url), f"ERROR {e}")
        return []


def ask_claude(prompt, system="", model=None, max_tokens=1500, purpose="reason"):
    model = model or SMALL
    try:
        msg = claude_client().messages.create(
            model=model, max_tokens=max_tokens, system=system or "You are a careful labor-law posting compliance analyst.",
            messages=[{"role": "user", "content": prompt}])
        text = "".join(b.text for b in msg.content if getattr(b, "type", "") == "text")
        db.log_agent("Claude", f"{purpose} [{model}]", prompt[:160], "", text[:300])
        return text
    except Exception as e:
        db.log_agent("Claude", f"{purpose} [{model}]", prompt[:160], "", f"ERROR {e}")
        return ""


def _missing(data, schema):
    """Names of required top-level fields missing from a parsed answer."""
    if not isinstance(data, dict):
        return ["<object>"]
    return [k for k in schema.get("required", []) if k not in data]


def ask_json(prompt, schema, system="", model=None, max_tokens=4000, purpose="reason", default=None, retries=1):
    """Ask Claude for JSON that matches `schema` (structured outputs). Retries when required fields are
    missing, and falls back to free-text parsing if structured outputs are unavailable."""
    model = model or SMALL
    default = {} if default is None else default
    sys_prompt = system or "You are a careful labor-law posting compliance analyst."
    for attempt in range(retries + 1):
        try:
            msg = claude_client().messages.create(
                model=model, max_tokens=max_tokens, system=sys_prompt,
                messages=[{"role": "user", "content": prompt}],
                output_config={"format": {"type": "json_schema", "schema": schema}})
        except TypeError:
            # Older anthropic SDK without output_config: free text + best-effort parse.
            return as_json(ask_claude(prompt, system, model, max_tokens, purpose), default) or default
        except Exception as e:
            db.log_agent("Claude", f"{purpose} [{model}]", prompt[:160], "", f"ERROR {e}")
            return default
        if getattr(msg, "stop_reason", "") == "refusal":
            db.log_agent("Claude", f"{purpose} [{model}]", prompt[:160], "", "declined (refusal)")
            return default
        text = "".join(b.text for b in msg.content if getattr(b, "type", "") == "text")
        try:
            data = json.loads(text)
        except Exception:
            data = as_json(text, None)
        missing = _missing(data, schema)
        db.log_agent("Claude", f"{purpose} [{model}]", prompt[:160], "",
                     (text[:300] if not missing else f"attempt {attempt + 1}: missing {missing}"))
        if not missing:
            return data
    return default


def as_json(text, default=None):
    if not text:
        return default
    m = re.search(r"```(?:json)?\s*(.*?)```", text, re.S)
    s = m.group(1) if m else text
    for opener, closer in (("{", "}"), ("[", "]")):
        i, j = s.find(opener), s.rfind(closer)
        if i != -1 and j > i:
            try:
                return json.loads(s[i:j + 1])
            except Exception:
                continue
    return default


def _obj(props, required=None):
    return {"type": "object", "properties": props, "required": list(required or props),
            "additionalProperties": False}


STR, NUM, INT, BOOL = {"type": "string"}, {"type": "number"}, {"type": "integer"}, {"type": "boolean"}
NSTR = {"type": ["string", "null"]}
CHANGE_TYPES = ["new posting", "amended content", "wage or rate change", "effective date change",
                "translation released", "formatting or QR only", "discontinued"]
SCORES_SCHEMA = _obj({"scores": {"type": "array", "items": _obj(
    {"i": INT, "confidence": NUM, "is_file": BOOL, "reason": STR})}})
PICK_SCHEMA = _obj({"i": INT, "reason": STR})
ANALYSIS_SCHEMA = _obj({
    "change_type": {"type": "string", "enum": CHANGE_TYPES},
    "update_type": {"type": "string", "enum": ["M", "Non"]},
    "summary": STR,
    "clauses": {"type": "array", "items": _obj({"clause": STR, "old": STR, "new": STR})},
    "explanation": STR, "revision_date": NSTR,
    "revision_basis": {"type": "string", "enum": ["printed", "effective", "url_inferred", "unknown"]},
    "effective_date": NSTR, "statute": NSTR, "confidence": NUM})
SECOND_SCHEMA = _obj({"change_type": {"type": "string", "enum": CHANGE_TYPES},
                      "update_type": {"type": "string", "enum": ["M", "Non"]},
                      "one_line": STR, "open_questions": {"type": "array", "items": STR}})
RULE_SCHEMA = _obj({
    "min_employees": {"type": ["integer", "null"]},
    "industries": {"type": ["array", "null"], "items": STR},
    "sector": NSTR,
    "federal_contractor_only": BOOL, "remote_workers": NSTR, "statute_basis": NSTR,
    "source_url": NSTR, "reasoning": STR})
ANSWER_SCHEMA = _obj({"sufficient": BOOL, "answer": STR, "cited_ids": {"type": "array", "items": INT}})


# ---------------------------------------------------------------- http + text
def fetch(url, timeout=25):
    """Direct HTTP (no Tavily credits). Returns dict(status, final_url, content, ctype, error)."""
    try:
        r = requests.get(url, headers=UA, timeout=timeout, allow_redirects=True)
        return dict(status=r.status_code, final_url=r.url, content=r.content[:20_000_000],
                    ctype=r.headers.get("content-type", ""), error="")
    except requests.Timeout:
        return dict(status="timeout", final_url=url, content=b"", ctype="", error="timeout")
    except Exception as e:
        return dict(status="error", final_url=url, content=b"", ctype="", error=str(e)[:200])


def text_of(content, ctype="", url=""):
    if not content:
        return ""
    if b"%PDF" in content[:1024] or "pdf" in ctype:
        try:
            from pypdf import PdfReader
            rd = PdfReader(io.BytesIO(content))
            return "\n".join((p.extract_text() or "") for p in rd.pages[:6])
        except Exception:
            return ""
    try:
        html = content.decode("utf-8", errors="ignore")
    except Exception:
        return ""
    html = re.sub(r"(?is)<(script|style).*?</\1>", " ", html)
    title = re.search(r"(?is)<title>(.*?)</title>", html)
    body = re.sub(r"(?s)<[^>]+>", " ", html)
    body = re.sub(r"\s+", " ", body)
    return ((title.group(1).strip() + "\n") if title else "") + body[:30000]


def tokens(s):
    return {w for w in re.findall(r"[a-z0-9]+", (s or "").lower()) if len(w) > 2 and w not in STOP}


def overlap(name, text):
    t = tokens(name)
    if not t:
        return 0.0
    body = (text or "").lower()
    return sum(1 for w in t if w in body) / len(t)


def domains_for(juris):
    doms = set(db.approved_domains(juris))
    j = db.q("SELECT parent FROM jurisdictions WHERE code=?", (juris,))
    if j and j[0]["parent"]:
        doms |= set(db.approved_domains(j[0]["parent"]))
    return sorted(doms)


def approved_for(url, juris):
    d = db.domain_of(url)
    return any(d == a or d.endswith("." + a) for a in domains_for(juris))


def archive(posting_id, version_number, content, url):
    if not content:
        return None, None
    h = hashlib.sha256(content).hexdigest()
    ext = ".pdf" if (b"%PDF" in content[:1024]) else ".html"
    folder = os.path.join(db.ARCHIVE, str(posting_id))
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, f"v{version_number}_{h[:10]}{ext}")
    if not os.path.exists(path):           # archive rule: never overwrite
        with open(path, "wb") as f:
            f.write(content)
    return path, h


def posting_ctx(source_id):
    r = db.q("""SELECT s.*, p.name, p.jurisdiction, p.form_number, p.agency_id, p.id AS pid, j.name AS jname
                FROM posting_sources s JOIN postings p ON p.id=s.posting_id
                JOIN jurisdictions j ON j.code=p.jurisdiction WHERE s.id=?""", (source_id,))
    return r[0] if r else None


def set_health(source_id, health, status="", url=None, cls=None):
    sets, args = ["link_health=?", "last_checked=?", "last_http_status=?"], [health, db.now(), str(status)]
    if url:
        sets.append("url=?"); args.append(url)
    if cls:
        sets.append("source_class=?"); args.append(cls)
    db.x(f"UPDATE posting_sources SET {','.join(sets)} WHERE id=?", (*args, source_id))


# ---------------------------------------------------------------- step 1-2
RETRY_DELAYS = [float(x) for x in os.getenv("LINK_RETRY_DELAYS", "2,6").split(",") if x.strip()]
_sleep = time.sleep          # swapped out in tests


def transient(status):
    return status in ("timeout", "error", 403, 429) or (isinstance(status, int) and status >= 500)


def fetch_with_retry(url, delays=None):
    """fetch() with backoff for blocks, rate limits, timeouts and server errors."""
    delays = RETRY_DELAYS if delays is None else delays
    r = fetch(url)
    for wait in delays:
        if not transient(r["status"]):
            break
        _sleep(wait)
        r = fetch(url)
    return r


def check_link(source_id):
    s = posting_ctx(source_id)
    if not s["url"]:
        set_health(source_id, "Broken", "no url")
        db.log_recovery(source_id, "1 Check", "No source URL on file", outcome="needs recovery")
        return "Broken"
    r = fetch_with_retry(s["url"])
    st = r["status"]
    if transient(st):
        # Many government sites block scripts. Ask Tavily Extract to read the page before giving up.
        txt = t_extract([s["url"]], "blocked link check").get(s["url"], "") if keys_ok()[0] else ""
        score = overlap(s["name"], txt + " " + s["url"])
        if txt and score >= 0.5 and approved_for(s["url"], s["jurisdiction"]):
            set_health(source_id, "Healthy", st, cls="official")
            db.log_recovery(source_id, "1 Check", f"HTTP {st} on direct request after {len(RETRY_DELAYS) + 1} tries, "
                            f"but Tavily Extract read the page; title match {score:.0%}", outcome="Healthy")
            return "Healthy"
        set_health(source_id, "Unreachable", st)
        db.log_recovery(source_id, "1 Check", f"HTTP {st} {r['error']} after {len(RETRY_DELAYS) + 1} tries and "
                        f"{'an unreadable' if keys_ok()[0] else 'no'} Tavily Extract fallback - treated as Unreachable",
                        outcome="Unreachable")
        return "Unreachable"
    if st != 200:
        set_health(source_id, "Broken", st)
        db.log_recovery(source_id, "1 Check", f"HTTP {st} at {s['url']}", outcome="needs recovery")
        return "Broken"
    txt = text_of(r["content"], r["ctype"], r["final_url"])
    score = overlap(s["name"], txt + " " + r["final_url"])
    on_domain = approved_for(r["final_url"], s["jurisdiction"])
    moved = r["final_url"].rstrip("/") != s["url"].rstrip("/")
    if on_domain and score >= 0.5:
        if moved:
            set_health(source_id, "Healthy (moved)", st, url=r["final_url"], cls="official")
            db.log_recovery(source_id, "2 Redirect", f"Redirected to approved {db.domain_of(r['final_url'])}; content matches ({score:.0%})", r["final_url"], "Healthy (moved)")
            return "Healthy (moved)"
        set_health(source_id, "Healthy", st, cls="official")
        db.log_recovery(source_id, "1 Check", f"200 OK on approved domain; title match {score:.0%}", outcome="Healthy")
        return "Healthy"
    why = ("redirected off approved domains to " + db.domain_of(r["final_url"])) if not on_domain else \
          f"page loads but content does not match posting ({score:.0%}) - landed on {r['final_url']}"
    set_health(source_id, "Broken", st)
    db.log_recovery(source_id, "2 Redirect" if moved else "1 Check", why, r["final_url"], "needs recovery")
    return "Broken"


def check_many(source_ids, workers=10):
    with ThreadPoolExecutor(workers) as ex:
        return list(ex.map(check_link, source_ids))


# ---------------------------------------------------------------- steps 3-8
def wayback_text(url):
    if not url:
        return ""
    r = fetch(f"https://archive.org/wayback/available?url={url}", timeout=15)
    try:
        snap = json.loads(r["content"]).get("archived_snapshots", {}).get("closest", {})
    except Exception:
        snap = {}
    if not snap.get("available"):
        return ""
    raw = re.sub(r"/web/(\d+)/", r"/web/\1id_/", snap["url"])
    s = fetch(raw, timeout=25)
    return text_of(s["content"], s["ctype"], url)[:4000]


def recover(source_id):
    s = posting_ctx(source_id)
    name, juris = s["name"], s["jurisdiction"]
    doms = domains_for(juris)
    agency = db.q("SELECT * FROM agencies WHERE id=?", (s["agency_id"],))
    agency = agency[0] if agency else None
    cands = {}

    def add(url, how, snippet=""):
        if url and url not in cands:
            cands[url] = {"url": url, "found_by": how, "snippet": snippet[:400],
                          "approved": approved_for(url, juris)}

    # 3 Map the agency site
    if agency and agency.get("main_url"):
        mapped = t_map(agency["main_url"], f"Find the '{name}' employer poster or notice (PDF)", "link recovery")
        scored = sorted(((overlap(name, u.replace("-", " ").replace("_", " ")), u) for u in mapped), reverse=True)
        hits = [u for sc, u in scored if sc >= 0.34 and approved_for(u, juris)][:5]
        for u in hits:
            add(u, "3 map")
        db.log_recovery(source_id, "3 Map agency site", f"Mapped {agency['main_url']}: {len(mapped)} URLs, {len(hits)} name matches", hits)
    else:
        db.log_recovery(source_id, "3 Map agency site", "No agency main page on file - skipped")

    # 4 Search within official domains
    q4 = f"{name} {s['jname']} required workplace poster"
    res = t_search(q4, include_domains=doms, purpose="official-domain recovery")
    for x in res:
        if approved_for(x["url"], juris):
            add(x["url"], "4 official search", x.get("content", ""))
    db.log_recovery(source_id, "4 Official-domain search", f"'{q4}' in {', '.join(doms)}: {len(res)} results", [x["url"] for x in res[:6]])

    # 5 Open search for leads (third-party never stored as source)
    res5 = t_search(f"{s['jname']} '{name}' poster new link official", max_results=8, purpose="lead search")
    leads, followed = [], []
    for x in res5:
        if approved_for(x["url"], juris):
            add(x["url"], "5 lead (official)", x.get("content", ""))
            followed.append(x["url"])
        else:
            leads.append(x["url"])
            for u in re.findall(r"https?://[^\s\)\]\"'<>]+", x.get("content", "")):
                if approved_for(u, juris):
                    add(u.rstrip(".,"), "5 official link found on third-party lead")
                    followed.append(u)
    db.log_recovery(source_id, "5 Lead search", f"{len(leads)} third-party leads (reference only), {len(followed)} official links followed", followed[:6])

    # 6 Wayback confirm of the old file
    old = (db.q("SELECT extracted_text FROM versions WHERE posting_id=? AND extracted_text IS NOT NULL ORDER BY version_number DESC LIMIT 1", (s["pid"],)) or [{}])[0].get("extracted_text") or ""
    if not old and s["original_url"]:
        old = wayback_text(s["original_url"])
        db.log_recovery(source_id, "6 Wayback snapshot", f"{'Recovered ' + str(len(old)) + ' chars of the old file' if old else 'No usable snapshot'} for {s['original_url']}")
    else:
        db.log_recovery(source_id, "6 Wayback snapshot", "Old text already archived" if old else "No original URL to check")

    if not cands:
        set_health(source_id, "Needs human action")
        db.log_recovery(source_id, "8 Nothing found", "No official candidate found", outcome="Needs human action")
        return "Needs human action", None

    # 7 Score candidates with Claude
    top = sorted(cands.values(), key=lambda c: (not c["approved"], -overlap(name, c["url"] + " " + c["snippet"])))[:6]
    texts = t_extract([c["url"] for c in top], "candidate text")
    for c in top:
        c["text"] = (texts.get(c["url"]) or c["snippet"] or "")[:2000]
    prompt = f"""A required workplace posting's official link is dead. Score each candidate URL as the
replacement for this exact posting.

POSTING: {name}
JURISDICTION: {s['jname']}
ISSUING AGENCY: {agency['name'] if agency else 'unknown'}
OLD FILE TEXT (may be empty): {old[:1500]}

CANDIDATES:
""" + "\n\n".join(f"[{i}] URL: {c['url']}\nTEXT: {c['text']}" for i, c in enumerate(top)) + """

Rules: the best candidate is the poster/notice file itself (PDF preferred) or the agency page that hosts it,
for the SAME subject and posting. A generic home page or a different poster scores low.
Give each candidate a confidence from 0.0 to 1.0."""
    out = ask_json(prompt, SCORES_SCHEMA, purpose="link-match scoring")
    scores = out.get("scores", []) if isinstance(out, dict) else []
    for sc in scores:
        try:
            top[int(sc["i"])]["confidence"] = float(sc.get("confidence", 0))
            top[int(sc["i"])]["reason"] = sc.get("reason", "")
        except Exception:
            pass
    ranked = sorted(top, key=lambda c: -c.get("confidence", 0))
    summary = [{"url": c["url"], "confidence": c.get("confidence", 0), "approved_domain": c["approved"],
                "found_by": c["found_by"], "reason": c.get("reason", "")} for c in ranked]
    best = ranked[0]
    db.log_recovery(source_id, "7 Claude match scoring",
                    f"Best: {best['url']} ({best.get('confidence', 0):.0%}) - {best.get('reason', '')}", json.dumps(summary))
    if best.get("confidence", 0) >= 0.8 and best["approved"]:
        set_health(source_id, "Auto-updated, pending QC", "", url=best["url"], cls="official")
        db.log_recovery(source_id, "7 Result", "High confidence on approved domain", best["url"], "Auto-updated, pending QC")
        return "Auto-updated, pending QC", best["url"]
    set_health(source_id, "Needs human action")
    db.log_recovery(source_id, "7 Result", "Confidence below 80% or off-domain host", json.dumps(summary[:3]), "Needs human action")
    return "Needs human action", best["url"]


# ---------------------------------------------------------------- change detection
def ensure_version_text(v):
    """Fill archive file + hash + text for a version that only has a URL (seed version 0)."""
    if v.get("extracted_text"):
        return v
    r = fetch(v["url"])
    content = r["content"] if r["status"] == 200 else b""
    txt = text_of(content, r["ctype"], v["url"]) if content else ""
    if not txt:
        txt = t_extract([v["url"]], "archive old version").get(v["url"], "")
    if not txt:
        txt = wayback_text(v["url"])
    path, h = archive(v["posting_id"], v["version_number"], content, v["url"])
    db.x("UPDATE versions SET file_path=?, content_hash=?, extracted_text=? WHERE id=?",
         (path, h or (hashlib.sha256(txt.encode()).hexdigest() if txt else None), txt, v["id"]))
    v.update(file_path=path, content_hash=h, extracted_text=txt)
    return v


def find_newer_edition(posting_id):
    p = db.q("""SELECT p.*, j.name AS jname FROM postings p JOIN jurisdictions j ON j.code=p.jurisdiction
                WHERE p.id=?""", (posting_id,))[0]
    doms = domains_for(p["jurisdiction"])
    yr = datetime.now().year
    cur = db.current_version(posting_id, approved_only=False)
    # 1) Same official file name with a newer year (direct HTTP, no credits). Accepted only if the
    #    official server actually returns a file.
    if cur and cur.get("url"):
        m = list(re.finditer(r"(19|20)\d{2}", cur["url"].rsplit("/", 1)[-1]))
        if m:
            old_year = int(m[-1].group(0))
            name = cur["url"].rsplit("/", 1)[-1]
            for y in range(yr + 1, old_year, -1):
                cand = cur["url"][: -len(name)] + name[: m[-1].start()] + str(y) + name[m[-1].end():]
                r = fetch(cand, timeout=15)
                ok = r["status"] == 200 and (b"%PDF" in r["content"][:1024] or "pdf" in r["ctype"])
                db.log_agent("App", "official file-name check", cand, db.domain_of(cand), f"HTTP {r['status']}{' - found' if ok else ''}")
                if ok and approved_for(r["final_url"], p["jurisdiction"]):
                    return r["final_url"]
    res = t_search(f"{p['jname']} {p['name']} poster pdf {yr} {yr + 1}", include_domains=doms,
                   purpose="proactive change discovery")
    res = [x for x in res if approved_for(x["url"], p["jurisdiction"])]
    if not res:
        return None
    listing = "\n".join(f"[{i}] {x['url']}\n{x.get('content', '')[:300]}" for i, x in enumerate(res[:8]))
    out = ask_json(f"""Current stored version of '{p['name']}' ({p['jname']}) is at {cur['url'] if cur else 'none'}
(revision {cur['revision_date'] if cur else '?'}). From these official search results, pick the URL of the NEWEST
edition of this same poster file (prefer a direct PDF). If none is newer, return -1.
{listing}
Set i to the index, or -1 if none is newer.""", PICK_SCHEMA, purpose="pick newest edition")
    i = out.get("i", -1) if isinstance(out, dict) else -1
    try:
        i = int(i)
    except Exception:
        i = -1
    return res[i]["url"] if 0 <= i < len(res) else None


def _norm(t):
    return re.sub(r"\s+", " ", t or "").strip()


def known_version(posting_id, content_hash, text):
    """A stored, non-rejected version with the same file or the same text, if any."""
    text_hash = hashlib.sha256(text.encode()).hexdigest() if text else None
    rows = db.q("""SELECT * FROM versions WHERE posting_id=? AND COALESCE(approval,'') != 'rejected'
                   ORDER BY version_number DESC""", (posting_id,))
    flat = _norm(text)
    for v in rows:
        if v.get("content_hash") and v["content_hash"] in (content_hash, text_hash):
            return v
        if flat and _norm(v.get("extracted_text")) == flat:
            return v
    return None


def detect_change(posting_id, candidate_url=None):
    """Fingerprint -> extract -> compare. Creates a pending version + change if text changed."""
    prev = db.q("""SELECT * FROM versions WHERE posting_id=? AND COALESCE(approval,'') != 'rejected'
                   ORDER BY version_number DESC LIMIT 1""", (posting_id,))
    prev = prev[0] if prev else None
    if not prev:
        return {"status": "no baseline version"}
    prev = ensure_version_text(prev)
    url = candidate_url or db.q("SELECT url FROM posting_sources WHERE posting_id=?", (posting_id,))[0]["url"]
    if url == prev["url"]:
        newer = find_newer_edition(posting_id)
        if newer and newer != prev["url"]:
            url = newer
    r = fetch(url)
    content = r["content"] if r["status"] == 200 else b""
    h = hashlib.sha256(content).hexdigest() if content else None
    if h and h == prev.get("content_hash"):
        db.log_agent("App", "fingerprint check", url, db.domain_of(url), "unchanged")
        return {"status": "unchanged", "url": url}
    txt = text_of(content, r["ctype"], url) if content else ""
    if not txt:
        txt = t_extract([url], "new version text").get(url, "")
    if not txt:
        return {"status": "could not read new file", "url": url}
    known = known_version(posting_id, h, txt)
    if known:
        if known["approval"] == "pending":
            ch = db.q("SELECT id FROM changes WHERE version_id=? ORDER BY id DESC LIMIT 1", (known["id"],))
            db.log_agent("App", "fingerprint check", url, db.domain_of(url),
                         f"already pending review as version {known['version_number']} - no duplicate created")
            return {"status": "already pending", "url": url, "version_id": known["id"],
                    "change_id": ch[0]["id"] if ch else None}
        db.log_agent("App", "fingerprint check", url, db.domain_of(url),
                     f"matches stored version {known['version_number']} - unchanged")
        return {"status": "unchanged", "url": url}
    p = db.q("SELECT * FROM postings WHERE id=?", (posting_id,))[0]
    vn = db.q("SELECT MAX(version_number) AS m FROM versions WHERE posting_id=?", (posting_id,))[0]["m"] + 1
    path, h2 = archive(posting_id, vn, content, url)
    vid = db.x("""INSERT INTO versions(posting_id,version_number,url,file_path,content_hash,extracted_text,
        previous_version,approval,created_at) VALUES(?,?,?,?,?,?,?,?,?)""",
               (posting_id, vn, url, path, h2 or hashlib.sha256(txt.encode()).hexdigest(), txt, prev["id"], "pending", db.now()))
    analysis = analyze_change(p, prev, txt, url)
    review = ai_review(p, prev, txt, url, analysis)
    db.x("""UPDATE versions SET revision_date=?, revision_basis=?, effective_date=? WHERE id=?""",
         (analysis.get("revision_date"), analysis.get("revision_basis", "unknown"), analysis.get("effective_date"), vid))
    cid = db.x("""INSERT INTO changes(version_id,change_type,update_type,summary,details,explanation,ai_confidence,
        ai_review,review_status) VALUES(?,?,?,?,?,?,?,?,?)""",
               (vid, analysis.get("change_type"), analysis.get("update_type"), analysis.get("summary"),
                json.dumps(analysis.get("clauses", [])), analysis.get("explanation"), review["confidence"],
                json.dumps(review), "Pending QC"))
    return {"status": "new version", "version_id": vid, "change_id": cid, "url": url}


def analyze_change(p, prev, new_text, url):
    prompt = f"""Compare two versions of the required workplace posting "{p['name']}".
OLD (version {prev['version_number']}, {prev['url']}):
{(prev['extracted_text'] or '')[:7000]}

NEW ({url}):
{new_text[:7000]}

Do this:
1. Compare clause by clause; list only the most important changed clauses (max 8, keep each old/new under 25 words).
2. change_type: one of new posting, amended content, wage or rate change, effective date change, translation released, formatting or QR only, discontinued.
3. update_type: "M" (mandatory - employers must post the new version) or "Non".
4. summary: one line, e.g. "Revised notice with the updated minimum wage of $X effective 1/1/2026."
5. explanation: plain language - who is affected and what to do. No legal advice, no urgency inflation.
6. Dates: revision_date (as printed on NEW) and effective_date ONLY if they literally appear in NEW text; else null.
   revision_basis: printed | effective | url_inferred | unknown.
7. statute: citation only if it literally appears in NEW text, else null.
8. confidence: 0.0 to 1.0, how sure you are of this comparison.
Never invent numbers."""
    return ask_json(prompt, ANALYSIS_SCHEMA, model=LARGE, max_tokens=8000, purpose="clause-by-clause compare")


def ai_review(p, prev, new_text, url, a):
    checks = []
    on_dom = approved_for(url, p["jurisdiction"])
    checks.append(("Source domain approved", on_dom, db.domain_of(url)))
    flat = re.sub(r"\s+", " ", new_text)
    for field in ("effective_date", "revision_date", "statute"):
        val = a.get(field)
        if val:
            found = str(val) in flat
            checks.append((f"{field} appears in source text", found, str(val)))
    second = ask_json(f"""Independently classify the change between OLD and NEW versions of "{p['name']}".
OLD: {(prev['extracted_text'] or '')[:4000]}
NEW: {new_text[:4000]}
update_type is "M" if employers must post the new version, else "Non".""", SECOND_SCHEMA,
                      purpose="second independent compare")
    agree = (second.get("update_type") == a.get("update_type"))
    checks.append(("Second comparison agrees on M/Non", agree, f"{second.get('update_type')} vs {a.get('update_type')}"))
    base = float(a.get("confidence") or 0.6)
    conf = round(max(0.0, min(1.0, base - 0.25 * sum(1 for c in checks if not c[1]))), 2)
    return {"checks": [{"check": c, "pass": bool(ok), "detail": d} for c, ok, d in checks],
            "second_opinion": second, "open_questions": second.get("open_questions", []), "confidence": conf}


def text_diff(old, new):
    o = [l.strip() for l in re.split(r"[\n\.]", old or "") if l.strip()]
    n = [l.strip() for l in re.split(r"[\n\.]", new or "") if l.strip()]
    return "\n".join(difflib.unified_diff(o, n, "previous", "new", lineterm="", n=0))


# ---------------------------------------------------------------- rules
def draft_rule(posting_id):
    p = db.q("""SELECT p.*, j.name AS jname FROM postings p JOIN jurisdictions j ON j.code=p.jurisdiction
                WHERE p.id=?""", (posting_id,))[0]
    doms = domains_for(p["jurisdiction"])
    res = t_search(f"{p['name']} who must post employers covered {p['jname']}", include_domains=doms,
                   max_results=6, purpose="applicability rule research")
    res = [x for x in res if approved_for(x["url"], p["jurisdiction"])]
    ctx = "\n\n".join(f"SOURCE {x['url']}\n{x.get('content', '')[:900]}" for x in res)
    out = ask_json(f"""Draft an applicability rule for the posting "{p['name']}" ({p['jname']}) using ONLY these
official sources. If a condition is not stated in the sources, use null. Do not guess.
{ctx}
sector: "private", "public", "all" or null. remote_workers: how to share the posting with remote workers, or null. source_url: one of the source URLs or null.""",
                   RULE_SCHEMA, model=LARGE, purpose="draft applicability rule")
    if out.get("source_url") and not approved_for(out["source_url"], p["jurisdiction"]):
        out["source_url"] = None
    rid = db.x("""INSERT INTO applicability_rules(posting_id,conditions,statute_basis,drafted_by,status)
        VALUES(?,?,?,?,?)""", (posting_id, json.dumps(out), out.get("statute_basis"), f"Claude ({LARGE})", "Pending approval"))
    return rid, out


# ---------------------------------------------------------------- Q&A
def answer(question, location, records):
    recs = "\n".join(
        f"- [{r['id']}] {r['jname']} | {r['name']} | {r['requirement']}{' (' + r['condition_reason'] + ')' if r['condition_reason'] else ''}"
        f" | URL {r['url']} | version {r['version_number']} | revision {r['revision_date']} ({r['revision_basis']})"
        for r in records)
    first = ask_json(f"""You answer an employer's question using ONLY the approved records below.
Employer location: {location['city']}, ZIP {location['zip']}, {location['headcount']} employees, industry {location['industry']}.
QUESTION: {question}
APPROVED RECORDS:
{recs}
If the records fully answer it, write the answer citing record ids like [12]. If they don't, set sufficient=false.
Never invent statutes, dates, wage rates, URLs or requirements. Write the answer in markdown.""",
                     ANSWER_SCHEMA, model=LARGE, max_tokens=3000, purpose="Q&A from approved records")
    if first.get("sufficient"):
        return {"mode": "approved records", "answer": first.get("answer", ""),
                "cited": [r for r in records if r["id"] in (first.get("cited_ids") or [])]}
    # Live official sources
    juris = sorted({r["jurisdiction"] for r in records})
    doms = sorted({d for j in juris for d in domains_for(j)})
    sources = live_research(question, location, doms)
    ctx = "\n\n".join(f"SOURCE {s['url']}\n{s.get('content', '')[:1200]}" for s in sources)
    out = ask_claude(f"""Answer the employer's question using ONLY these official government sources. Cite the URL after
each claim. If the sources don't answer it, say so plainly. Never invent statutes, dates, rates or requirements.
Employer: {location['city']}, ZIP {location['zip']}, {location['headcount']} employees, {location['industry']}.
QUESTION: {question}
{ctx}""", model=LARGE, max_tokens=1500, purpose="Q&A from live official sources")
    return {"mode": "live official sources, not yet reviewed", "answer": out,
            "cited": [{"name": s.get("title", ""), "url": s["url"]} for s in sources]}


def live_research(question, location, doms):
    srcs = []
    try:
        t = tavily()
        if hasattr(t, "research"):
            task = t.research(input=f"Using only official government agency sources ({', '.join(doms)}): {question} "
                                    f"(employer in {location['city']}, California, {location['headcount']} employees, {location['industry']})",
                              model="mini")
            rid = task.get("request_id")
            db.log_agent("Tavily", "research (paid Q&A)", question, ",".join(doms), f"started {rid}")
            t0 = time.time()
            while rid and time.time() - t0 < 80:
                time.sleep(6)
                r = t.get_research(rid)
                if r.get("status") in ("completed", "failed"):
                    srcs = [s for s in r.get("sources", []) if any(db.domain_of(s.get("url", "")) == d or db.domain_of(s.get("url", "")).endswith("." + d) for d in doms)]
                    for s in srcs:
                        s.setdefault("content", "")
                    db.log_agent("Tavily", "research result", question, "", f"{r.get('status')}: {len(srcs)} official sources kept")
                    if srcs:
                        ext = t_extract([s["url"] for s in srcs[:5]], "research sources")
                        for s in srcs:
                            s["content"] = ext.get(s["url"], "")[:2000]
                    break
    except Exception as e:
        db.log_agent("Tavily", "research (paid Q&A)", question, "", f"ERROR {e}")
    if not srcs:
        srcs = [x for x in t_search(question, include_domains=doms, purpose="Q&A fallback search")
                if any(db.domain_of(x["url"]) == d or db.domain_of(x["url"]).endswith("." + d) for d in doms)]
    return srcs[:6]


def reanalyze(change_id):
    c = db.q("SELECT c.*, v.posting_id, v.url, v.extracted_text, v.previous_version FROM changes c JOIN versions v ON v.id=c.version_id WHERE c.id=?", (change_id,))[0]
    p = db.q("SELECT * FROM postings WHERE id=?", (c["posting_id"],))[0]
    prev = db.q("SELECT * FROM versions WHERE id=?", (c["previous_version"],))[0]
    a = analyze_change(p, prev, c["extracted_text"], c["url"])
    review = ai_review(p, prev, c["extracted_text"], c["url"], a)
    db.x("UPDATE versions SET revision_date=?, revision_basis=?, effective_date=? WHERE id=?",
         (a.get("revision_date"), a.get("revision_basis", "unknown"), a.get("effective_date"), c["version_id"]))
    db.x("""UPDATE changes SET change_type=?, update_type=?, summary=?, details=?, explanation=?, ai_confidence=?, ai_review=?
            WHERE id=?""", (a.get("change_type"), a.get("update_type"), a.get("summary"), json.dumps(a.get("clauses", [])),
                            a.get("explanation"), review["confidence"], json.dumps(review), change_id))
    return bool(a.get("summary"))


def discover_state(state_name):
    """Live lookup of a state's official required-poster page (for states not yet in the database)."""
    res = t_search(f"{state_name} required workplace posters for employers official state labor department", max_results=10,
                   purpose="state poster page discovery")
    out, seen = [], set()
    for x in res:
        d = db.domain_of(x["url"])
        if not d.endswith(".gov") or d in seen:
            continue
        seen.add(d)
        out.append({"url": x["url"], "domain": d, "title": (x.get("title") or d)[:110],
                    "snippet": re.sub(r"\s+", " ", x.get("content", ""))[:180]})
    return out[:5]
