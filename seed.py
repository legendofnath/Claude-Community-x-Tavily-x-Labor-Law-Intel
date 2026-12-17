"""Import the Labor Law Center audit files into the database.

Seeds Federal, California, Virginia (LLC AUDIT.xlsx), Ontario (Canada audit CSV),
and change history (ALL LLC UPDATES .xlsx). Strips staff names, personal notes
and internal production columns.
"""
import csv
import os
import re
from datetime import datetime

import openpyxl

import db

SEED = os.path.join(db.BASE, "seed_data")
AUDIT = os.path.join(SEED, "LLC AUDIT.xlsx")
UPDATES = os.path.join(SEED, "ALL LLC UPDATES .xlsx")
CANADA = os.path.join(SEED, "September 2024 Canada AuditCanada.csv")
SEEDER = "Nathan (seed import)"

JURIS = [
    ("US-FED", "U.S. Federal", "federal", None, "US"),
    ("US-CA", "California", "state", "US-FED", "US"),
    ("US-VA", "Virginia", "state", "US-FED", "US"),
    ("CA-FED", "Canada Federal", "federal", None, "CA"),
    ("CA-ON", "Ontario", "province", "CA-FED", "CA"),
]

# domain -> (jurisdiction, agency name, main page). Main pages come from the audit
# file itself where it lists one.
AGENCIES = {
    "dol.gov": ("US-FED", "U.S. Department of Labor", "https://www.dol.gov/general/topics/posters/"),
    "osha.gov": ("US-FED", "Occupational Safety and Health Administration", "https://www.osha.gov/"),
    "e-verify.gov": ("US-FED", "E-Verify (DHS)", "https://www.e-verify.gov/employers/employer-resources"),
    "uscis.gov": ("US-FED", "U.S. Citizenship and Immigration Services", "https://www.uscis.gov/i-9"),
    "irs.gov": ("US-FED", "Internal Revenue Service", "https://www.irs.gov/"),
    "usda.gov": ("US-FED", "USDA Food and Nutrition Service", "https://www.fns.usda.gov/"),
    "calcivilrights.ca.gov": ("US-CA", "California Civil Rights Department (formerly DFEH)", "https://calcivilrights.ca.gov/"),
    "dfeh.ca.gov": ("US-CA", "California Civil Rights Department (formerly DFEH)", "https://calcivilrights.ca.gov/"),
    "dir.ca.gov": ("US-CA", "California Department of Industrial Relations", "http://www.dir.ca.gov/wpnodb.html"),
    "edd.ca.gov": ("US-CA", "California Employment Development Department", "https://www.edd.ca.gov/"),
    "sos.ca.gov": ("US-CA", "California Secretary of State", "https://www.sos.ca.gov/elections/time-vote-notices"),
    "oag.ca.gov": ("US-CA", "California Attorney General", "https://oag.ca.gov/"),
    "p65warnings.ca.gov": ("US-CA", "California OEHHA (Prop 65)", "https://www.p65warnings.ca.gov/"),
    "doli.virginia.gov": ("US-VA", "Virginia Department of Labor and Industry", "https://www.doli.virginia.gov/resources/request-a-poster/"),
    "vec.virginia.gov": ("US-VA", "Virginia Employment Commission", "https://www.vec.virginia.gov/"),
    "workcomp.virginia.gov": ("US-VA", "Virginia Workers' Compensation Commission", "http://www.workcomp.virginia.gov/vwc-documents"),
    "dss.virginia.gov": ("US-VA", "Virginia Department of Social Services", "https://www.dss.virginia.gov/"),
    "lis.virginia.gov": ("US-VA", "Virginia Legislative Information System", "https://lis.virginia.gov/"),
    "ontario.ca": ("CA-ON", "Ontario Ministry of Labour", "https://www.ontario.ca/"),
    "ohrc.on.ca": ("CA-ON", "Ontario Human Rights Commission", "https://www.ohrc.on.ca/"),
    "canada.ca": ("CA-FED", "Employment and Social Development Canada", "https://www.canada.ca/"),
}

COND_KEYS = {
    "CONTRACTOR": "Federal contractors / government only",
    "DAVIS BACON": "Federal construction contractors only",
    "SAMOA": "American Samoa employers only",
    "MARIANA": "Northern Mariana Islands employers only",
    "DISABILITIES": "Only employers with workers paid under special certificates (workers with disabilities)",
    "STATE AND LOCAL": "State and local government employers only",
    "AGRICULTURAL": "Agricultural employers only",
    "MIGRANT": "Agricultural employers using migrant or seasonal workers",
    "USDA": "Programs receiving USDA funding",
    "BARBERING": "Barbering and cosmetology licensees only",
    "PROP 65": "Restaurants serving food and alcohol (Prop 65)",
    "INDUSTRIAL TRUCKS": "Workplaces operating industrial trucks (forklifts)",
    "PRIVATE EMPLOYERS ONLY": None,
}
INDUSTRY = {"PROP 65": "restaurant", "BARBERING": "beauty", "AGRICULTURAL": "agriculture",
            "MIGRANT": "agriculture", "INDUSTRIAL TRUCKS": "warehouse,manufacturing"}

# Local (city/county) notices that only some employers must post. Checked against the upper-cased name.
CITY_COND = [
    (("HOTEL",), "Hotel employers only", "other"),
    (("HEALTH CARE WORKER", "HEALTHCARE WORKER", "HEALTH CARE FACILIT", "HEALTHCARE FACILIT"),
     "Covered health care facilities only", "healthcare"),
    (("FAIR WORK WEEK", "FAIR WORKWEEK", "RETAIL"), "Covered retail employers only (check headcount threshold)", "retail"),
    (("GROCERY",), "Grocery employers only", "retail"),
    (("LIVING WAGE", "CONTRACTOR", "CITY CONTRACT"), "City contractors and grant recipients only", ""),
    (("AIRPORT",), "Airport employers only", ""),
    (("DOMESTIC WORKER", "HOUSEHOLD WORKER"), "Household employers of domestic workers only", ""),
    (("CONSTRUCTION",), "Construction employers only", "construction"),
]
DISCONTINUED_MARKERS = ("discontinued", "expired", "no longer required", "no longer in effect", "rescinded",
                        "repealed", "sunset")


def is_discontinued(name, notes):
    """True when the audit notes or the name say the posting has ended (e.g. the 2022 COVID-19 SPSL poster)."""
    text = (name + " " + " ".join(n for n in notes if n)).lower()
    if any(m in text for m in DISCONTINUED_MARKERS):
        return True
    return "covid" in text and "supplemental paid sick leave" in text


def city_requirement(name, city):
    up = name.upper()
    for keys, reason, tag in CITY_COND:
        if any(k in up for k in keys):
            return "conditional", f"{reason} in {city}", tag
    return "required", f"Employers with workers in {city}", ""


STAFF = re.compile(r"\b(linda|linh|william dillan|steven alloway)\b", re.I)
PHONE = re.compile(r"\(?\d{3}\)?[.\- ]\d{3}[.\- ]\d{4}")


def clean_name(raw):
    parts = [p.strip() for p in str(raw).replace("\n", " ").split(" - ")]
    keep, notes = [], []
    for p in parts:
        if STAFF.search(p) or "CARRIES" in p.upper():
            continue
        if re.match(r"(?i)(next (l|i)ncrease|should be updated|exp )", p):
            notes.append(p)
            continue
        keep.append(p)
    name = " - ".join(keep) if keep else str(raw)
    return name.strip(" -"), notes


def parse_date(v):
    """Return (date_text, basis)."""
    if v is None:
        return None, "unknown"
    if isinstance(v, datetime):
        return v.strftime("%Y-%m-%d"), "printed"
    if isinstance(v, (int, float)):
        return str(int(v)), "printed"
    s = str(v).strip()
    lo = s.lower()
    if lo.startswith("doc:"):
        return s[4:].strip(), "printed"
    if lo.startswith("eff:"):
        return s[4:].strip(), "effective"
    if "in url" in lo:
        m = re.search(r"\d{1,2}/\d{2,4}", s)
        return (m.group(0) if m else s), "url_inferred"
    if "web page" in lo:
        m = re.search(r"\d{1,2}/\d{1,2}/\d{2,4}", s)
        return (m.group(0) if m else s), "page_posted"
    if re.fullmatch(r"\d{4}", s):
        return s, "printed"
    return s, "unknown"


def link_of(cell):
    if cell is None:
        return None
    if cell.hyperlink and cell.hyperlink.target:
        return str(cell.hyperlink.target).strip()
    if isinstance(cell.value, str) and cell.value.strip().lower().startswith("http"):
        return cell.value.strip()
    return None


def agency_for(url, juris):
    d = db.domain_of(url) if url else ""
    for dom in AGENCIES:
        if d == dom or d.endswith("." + dom):
            r = db.q("SELECT id FROM agencies WHERE name=?", (AGENCIES[dom][1],))
            return r[0]["id"] if r else None
    return None


def item_type(name, section):
    n = name.lower()
    if section == "posters":
        return "poster"
    if any(k in n for k in ("pamphlet", "brochure", "guide", "fact sheet", "flier")):
        return "pamphlet"
    if any(k in n for k in ("form", "certification", "w4", "i-9", "log", "notice", "report")):
        return "form"
    return "notice"


def classify(name, notes, section):
    up = name.upper()
    if "POSTER NOT REQUIRED" in up:
        return "optional", "Audit note: poster not required by the state", ""
    tags = ",".join(v for k, v in INDUSTRY.items() if k in up)
    for k, reason in COND_KEYS.items():
        if k in up and reason:
            return "conditional", reason, tags
    if section == "posters":
        return "required", "", tags
    if "REQUIRED" in up:
        return "required", "", tags
    nl = " ".join(notes).lower()
    if "new hire" in nl:
        return "conditional", "Give to each new hire", tags
    if "termination" in nl:
        return "conditional", "Give to each employee at termination", tags
    return "conditional", "Distribution rule not yet classified - pending rule review", tags


def add_posting(juris, name, section, url, date_v, notes, sku=""):
    name, extra = clean_name(name)
    notes = [n for n in notes if n and not STAFF.search(n)] + extra
    req, reason, tags = classify(name, notes, section)
    status = "Discontinued" if is_discontinued(name, notes) else "Working"
    ag = agency_for(url, juris)
    pid = db.x("""INSERT INTO postings(jurisdiction,name,item_type,form_number,statute,agency_id,
        requirement,condition_reason,industry_tags,status,sku,section)
        VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
               (juris, name, item_type(name, section), "", "", ag, req, reason, tags, status, sku, section))
    cls = "official" if (url and db.is_approved(url)) else ("third_party_reference" if url else None)
    health = "Not checked" if url else "No source on file"
    sid = db.x("""INSERT INTO posting_sources(posting_id,language,url,source_class,link_health,original_url)
        VALUES(?,?,?,?,?,?)""", (pid, "EN", url, cls, health, url))
    if url:
        d, basis = parse_date(date_v)
        db.x("""INSERT INTO versions(posting_id,version_number,url,revision_date,revision_basis,
            approval,created_at) VALUES(?,?,?,?,?,?,?)""", (pid, 0, url, d, basis, "approved", db.now()))
    return pid, sid


def seed_sheet(wb, sheet, juris, only=None):
    ws = wb[sheet]
    section = None
    count = 0
    for row in ws.iter_rows(min_row=1, max_row=ws.max_row):
        a = row[0].value
        if a is None:
            continue
        at = str(a).strip()
        up = at.upper()
        if up in ("POSTER NAME", "STATE POSTER NAME"):
            section = "posters"
            continue
        if up in ("ITEM NAME", "PRODUCT", "REPORT REQUIREMENT"):
            section = "forms"
            continue
        if up.startswith("CITY - POSTER NAME"):
            section = "city"
            continue
        if up.startswith("INDUSTRY - POSTER NAME"):
            section = "industry"
            continue
        if up.startswith("SUPPLMENTAL") or up.startswith("SUPPLEMENTAL"):
            continue
        if section is None or up.endswith("REQUIREMENTS") or up in ("OTHER PRODUCTS",) or "FORMS/PAMPHLETS" in up:
            continue
        url = link_of(row[4]) if len(row) > 4 else None
        if only and section not in only:
            continue
        if section == "city":
            add_city_posting(juris, at, url, row[1].value, link_of(row[3]) if len(row) > 3 else None)
            count += 1
            continue
        if section == "industry":
            add_industry_posting(juris, at, url, row[1].value)
            count += 1
            continue
        notes = []
        if len(row) > 3 and row[3].value and not link_of(row[3]):
            n = str(row[3].value)
            for ph in PHONE.findall(n):
                ag = agency_for(url, juris)
                if ag:
                    db.x("UPDATE agencies SET contact=COALESCE(contact||'; ','')||? WHERE id=?", (ph, ag))
            notes.append(STAFF.sub("", PHONE.sub("", n)).strip())
        add_posting(juris, at, section, url, row[1].value, notes)
        count += 1
    return count


CITY_STOP = [" - ", " Minimum", " Fair", " Human", " Equal", " Paid", " Face", " Handwash", " Social", " Service",
             " Workers", " Know", " Anti", " Formula", " Health", " Parity", " Worker", " MCO", " Covid", " Consideration",
             " Family", " Opportunity", " Complete", " Hotel", " Supplemental"]
CITY_FIX = {"Alamedia": "Alameda", "Berkley": "Berkeley", "Menlow Park": "Menlo Park", "El-Cerrito": "El Cerrito"}
IWC = {1: ("Manufacturing Industry", "manufacturing"), 2: ("Personal Services Industry", "beauty"),
       3: ("Canning, Freezing and Preserving Industry", "manufacturing"), 4: ("Professional, Technical, Clerical, Mechanical", "office / professional"),
       5: ("Public Housekeeping Industry (restaurants, hotels)", "restaurant"), 6: ("Laundry, Linen Supply, Dry Cleaning", "other"),
       7: ("Mercantile Industry", "retail"), 8: ("Handling Products After Harvest", "agriculture"), 9: ("Transportation Industry", "warehouse"),
       10: ("Amusement and Recreation Industry", "other"), 11: ("Broadcasting Industry", "other"), 12: ("Motion Picture Industry", "other"),
       13: ("Preparing Agricultural Products for Market", "agriculture"), 14: ("Agricultural Occupations", "agriculture"),
       15: ("Household Occupation", "other"), 16: ("On-Site Construction, Drilling, Logging, Mining", "construction"),
       17: ("Miscellaneous Employees", "other")}


def city_of(raw):
    n = str(raw).replace("\n", " ")
    county = "(County)" in n
    n = n.replace("City of ", "").replace("(City)", "").replace("(County)", "")
    cut = min([n.find(k) for k in CITY_STOP if n.find(k) > 0] or [len(n)])
    c = re.sub(r",? CA$", "", n[:cut].strip(" ,-")).strip(" ,-")
    c = CITY_FIX.get(c, c)
    return ((c + " County") if county else c), n[cut:]


def add_city_posting(state, raw, url, date_v, page_url):
    city, rest = city_of(raw)
    code = "US-CA-" + re.sub(r"[^A-Z]", "", city.upper())[:12]
    if not db.q("SELECT 1 FROM jurisdictions WHERE code=?", (code,)):
        lvl = "county" if city.endswith("County") else "city"
        db.x("INSERT INTO jurisdictions(code,name,level,parent,country,owner) VALUES(?,?,?,?,?,?)",
             (code, city, lvl, state, "US", "Nathan"))
        main = page_url or (f"https://{db.domain_of(url)}/" if url else None)
        aid = db.x("INSERT INTO agencies(name,jurisdiction,main_url,contact) VALUES(?,?,?,NULL)",
                   (("" if city.endswith("County") else "City of ") + city, code, main))
        for u in {url, page_url} - {None}:
            d = db.domain_of(u)
            if d and not any(x in d for x in ("jdsupra", "laborlawcenter")):
                db.x("INSERT OR IGNORE INTO approved_domains VALUES(?,?,?,?,?)", (d, code, aid, SEEDER + " - verify", db.now()[:10]))
    aid = db.q("SELECT id FROM agencies WHERE jurisdiction=?", (code,))[0]["id"]
    name, _ = clean_name(rest.strip(" -,"))
    name = re.sub(r"(?i)\s*-?\s*(next (l|i)ncrease|new min|updates every|poster good|no increase|effective|next change|update \d).*$", "", name)
    name = re.sub(r"https?://\S+", "", name).strip(" -?,")
    name = name.strip(" -") or "Local notice"
    req, reason, tags = city_requirement(name, city)
    status = "Discontinued" if is_discontinued(name, []) else "Working"
    pid = db.x("""INSERT INTO postings(jurisdiction,name,item_type,form_number,statute,agency_id,requirement,condition_reason,
        industry_tags,status,sku,section) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
               (code, name, "poster", "", "", aid, req, reason, tags, status, "", "city"))
    ok = bool(url) and db.is_approved(url)
    db.x("INSERT INTO posting_sources(posting_id,language,url,source_class,link_health,original_url) VALUES(?,?,?,?,?,?)",
         (pid, "EN", url, "official" if ok else None, "Not checked" if url else "No source on file", url))
    if url:
        d, basis = parse_date(date_v)
        db.x("INSERT INTO versions(posting_id,version_number,url,revision_date,revision_basis,approval,created_at) VALUES(?,?,?,?,?,?,?)",
             (pid, 0, url, d, basis, "approved", db.now()))


def add_industry_posting(state, raw, url, date_v):
    m = re.search(r"#\s*(\d+)", str(raw))
    num = int(m.group(1)) if m else 0
    title, tag = IWC.get(num, (str(raw), "other"))
    pid, _ = add_posting(state, f"IWC Wage Order {num}: {title}", "posters", url, date_v, [])
    db.x("UPDATE postings SET requirement='conditional', condition_reason=?, industry_tags=?, section='industry' WHERE id=?",
         (f"Post the IWC wage order that covers your industry (Order {num})", tag, pid))


def seed_ontario():
    names = {
        "1. Employment Standards": "Employment Standards in Ontario poster",
        "Minimum wage": "Minimum Wage",
        "Workplace Harssement": "Workplace Harassment",
        "2. Occupational Health and Safety": "Health & Safety at Work - Prevention Starts Here",
        "Joint Health Safety Committee Names List": "Joint Health and Safety Committee Names List",
        "First Aid/ In Case of Injury": "First Aid / In Case of Injury at Work",
        "Employment Insurance": "Employment Insurance",
        "Discrminiation / Harrassment / Human Rights": "Human Rights / Discrimination",
    }
    n = 0
    with open(CANADA, newline="", encoding="utf-8", errors="ignore") as f:
        rows = list(csv.reader(f))
    for r in rows[2:]:
        if len(r) < 2:
            continue
        label, on = r[0].strip(), r[1].strip()
        key = next((k for k in names if label.startswith(k)), None)
        if not key or not on:
            continue
        juris = "CA-FED" if key == "Employment Insurance" else "CA-ON"
        pid, _ = add_posting(juris, names[key], "posters", None, None,
                             ["At hire" if "@ hire" in on else ""])
        if "@ hire" in on:
            db.x("UPDATE postings SET requirement='required', condition_reason='Poster and copy given at hire' WHERE id=?", (pid,))
        n += 1
    return n


def seed_history():
    wb = openpyxl.load_workbook(UPDATES, read_only=True, data_only=True)
    db.x("CREATE TABLE IF NOT EXISTS history_changes(id INTEGER PRIMARY KEY, jurisdiction TEXT, posting TEXT, summary TEXT, update_type TEXT, date TEXT, year INTEGER, source TEXT)")
    match = [("califor", "US-CA"), ("(ca)", "US-CA"), ("virginia", "US-VA"), ("(va)", "US-VA"),
             ("ontario", "CA-ON"), ("federal", "US-FED")]
    n = 0
    for s in wb.sheetnames:
        if not re.search(r"(State Updates|Federal|Canada Updates)", s):
            continue
        for row in wb[s].iter_rows(values_only=True):
            cells = [c for c in row if c is not None]
            if len(cells) < 3:
                continue
            first = str(cells[0]).lower()
            if "west virginia" in first:
                continue
            j = next((code for k, code in match if k in first), None)
            if not j:
                continue
            texts = [str(c) for c in cells if isinstance(c, str)]
            if "laborlawcenter" in " ".join(texts).lower():
                texts = [t for t in texts if "laborlawcenter" not in t.lower()]
            ut = "M" if any(t.strip() == "M" for t in texts) else ("Non" if any(t.strip() == "Non" for t in texts) else "")
            dates = [c for c in cells if isinstance(c, datetime)]
            summ = max((t for t in texts[1:] if len(t) > 25 and not STAFF.search(t)), key=len, default="")
            if not dates or not ut:
                continue
            posting = texts[1] if len(texts) > 1 else ""
            db.x("INSERT INTO history_changes(jurisdiction,posting,summary,update_type,date,year,source) VALUES(?,?,?,?,?,?,?)",
                 (j, posting[:120], summ[:400], ut, dates[0].strftime("%Y-%m-%d"), dates[0].year, s))
            n += 1
    return n


def run(reset=True):
    db.init()
    if reset:
        c = db.conn()
        for (t,) in c.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall():
            c.execute(f"DROP TABLE IF EXISTS {t}")
        c.commit(); c.close()
    db.init()
    for code, name, level, parent, country in JURIS:
        db.x("INSERT INTO jurisdictions(code,name,level,parent,country,owner) VALUES(?,?,?,?,?,?)",
             (code, name, level, parent, country, "Nathan"))
    seen = {}
    for dom, (j, name, main) in AGENCIES.items():
        if name not in seen:
            seen[name] = db.x("INSERT INTO agencies(name,jurisdiction,main_url,contact) VALUES(?,?,?,NULL)", (name, j, main))
        db.x("INSERT INTO approved_domains VALUES(?,?,?,?,?)", (dom, j, seen[name], SEEDER, db.now()[:10]))
    wb = openpyxl.load_workbook(AUDIT)
    counts = {"US-FED": seed_sheet(wb, "Federal", "US-FED"),
              "US-CA": seed_sheet(wb, "California", "US-CA"),
              "US-VA": seed_sheet(wb, "Virginia", "US-VA"),
              "CA-ON": seed_ontario()}
    counts["history"] = seed_history()
    for j in ("US-FED", "US-CA", "US-VA"):
        db.x("INSERT INTO audits(jurisdiction,audit_date,auditor,findings) VALUES(?,?,?,?)",
             (j, "2022-03", "LLC audit (imported)", "Seed baseline; links unverified since 2022"))
    db.x("INSERT INTO upcoming_updates(jurisdiction,posting,reason,expected_release,status) VALUES(?,?,?,?,?)",
         ("US-CA", "Minimum Wage", "Annual January 1 minimum wage update season", "2027-01-01", "Pending"))
    org = db.x("INSERT INTO organizations(name) VALUES('Demo Restaurant Group')")
    db.x("""INSERT INTO locations(org_id,name,address,city,state,zip,headcount,industry,remote_workers)
         VALUES(?,?,?,?,?,?,?,?,?)""", (org, "Aliso Viejo restaurant", "Aliso Viejo, CA", "Aliso Viejo", "US-CA", "92656", 15, "restaurant", 0))
    return counts


if __name__ == "__main__":
    print(run())


def add_local():
    """Add CA city/county and IWC industry postings to an existing database without touching other data."""
    if db.q("SELECT 1 FROM jurisdictions WHERE level IN ('city','county') LIMIT 1"):
        return 0
    wb = openpyxl.load_workbook(AUDIT)
    return seed_sheet(wb, "California", "US-CA", only=("city", "industry"))
