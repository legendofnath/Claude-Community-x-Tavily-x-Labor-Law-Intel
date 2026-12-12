"""Labor Law Posting Intelligence - Build Day demo (Claude + Tavily)."""
import json
import os

import pandas as pd
import streamlit as st

import db
import seed

st.set_page_config(page_title="Labor Law Posting Intelligence", page_icon="📋", layout="wide")

db.init()
if not db.q("SELECT count(*) AS n FROM postings")[0]["n"]:
    seed.run()
import agents  # noqa: E402  (after .env / db exist)

HEALTH_ORDER = ["Healthy", "Healthy (moved)", "Auto-updated, pending QC", "Unreachable", "Broken",
                "Needs human action", "Not checked", "No source on file"]
JNAME = {r["code"]: r["name"] for r in db.q("SELECT code,name FROM jurisdictions")}


def disclaimer():
    st.caption(f"⚖️ {db.DISCLAIMER}")


# ------------------------------------------------------------------ sidebar
with st.sidebar:
    st.markdown("## 📋 Labor Law Posting Intelligence")
    st.caption("Claude reasons · Tavily reads the live web · official sources only")
    role = st.radio("Portal", ["Research (internal)", "Customer (employer / HR)"], index=1 if os.getenv("LLPI_ROLE") == "customer" else 0)
    reviewer = st.text_input("Reviewer name", "Nathan") if role.startswith("Research") else "Customer"
    tk, ak = agents.keys_ok()
    st.write(("✅" if tk else "❌") + " TAVILY_API_KEY   " + ("✅" if ak else "❌") + " ANTHROPIC_API_KEY")
    if not (tk and ak):
        st.warning("Add your keys to the .env file in the app folder, then restart.")
    st.markdown("---")
    st.markdown("**Agent activity log** (live)")
    for r in db.q("SELECT * FROM agent_log ORDER BY id DESC LIMIT 12"):
        icon = "🔎" if r["tool"] == "Tavily" else ("🧠" if r["tool"] == "Claude" else "⚙️")
        st.caption(f"{icon} {r['ts'][11:]} **{r['tool']}** {r['action']}  \n{(r['query'] or '')[:70]}  \n→ {(r['result'] or '')[:90]}")
    with st.expander("Admin"):
        if st.button("Reset demo data (re-import seed files)"):
            seed.run()
            st.rerun()


def sources_df(juris=None):
    sql = """SELECT s.id AS source_id, p.id AS posting_id, p.jurisdiction, p.name, p.requirement, s.url,
             s.source_class, s.link_health, s.last_http_status, s.last_checked
             FROM posting_sources s JOIN postings p ON p.id=s.posting_id"""
    args = ()
    if juris:
        sql += f" WHERE p.jurisdiction IN ({','.join('?' * len(juris))})"
        args = tuple(juris)
    return pd.DataFrame(db.q(sql + " ORDER BY p.jurisdiction, p.id", args))


def recovery_log(source_id):
    rows = db.q("SELECT ts,step,result,candidates,outcome FROM link_recovery_log WHERE source_id=? ORDER BY id", (source_id,))
    if not rows:
        st.caption("No recovery log yet.")
        return
    for r in rows:
        st.markdown(f"**{r['step']}** — {r['result']}" + (f"  \n`{r['outcome']}`" if r["outcome"] else ""))
        cand = r["candidates"]
        if cand and cand not in ("", "[]"):
            try:
                c = json.loads(cand)
                st.dataframe(pd.DataFrame(c if isinstance(c, list) and c and isinstance(c[0], dict) else {"url": c}), hide_index=True)
            except Exception:
                st.caption(cand[:400])


# ================================================================== RESEARCH
def research():
    tabs = st.tabs(["Health board", "Human action queue", "QC queue", "Rules queue",
                    "Updates & audits", "Agent activity log"])

    # ---- Health board
    with tabs[0]:
        df = sources_df()
        st.subheader("Link health by jurisdiction")
        pv = df.pivot_table(index="jurisdiction", columns="link_health", values="source_id", aggfunc="count", fill_value=0)
        pv = pv[[c for c in HEALTH_ORDER if c in pv.columns]]
        st.dataframe(pv, width='stretch')
        c1, c2 = st.columns([2, 1])
        with c1:
            js = st.multiselect("Jurisdictions to check", list(JNAME), default=["US-CA"], format_func=lambda c: JNAME[c])
        with c2:
            st.write("")
            if st.button("▶ Run link health check (steps 1–2, direct HTTP)", type="primary"):
                ids = sources_df(js)["source_id"].tolist()
                with st.spinner(f"Checking {len(ids)} links…"):
                    res = agents.check_many(ids)
                st.success(pd.Series(res).value_counts().to_dict())
                st.rerun()
        st.markdown("#### Recover a link (steps 3–8: Tavily Map → official search → lead search → Wayback → Claude scoring)")
        bad = df[df.link_health.isin(["Broken", "Unreachable", "Needs human action"])]
        if bad.empty:
            st.info("No broken links yet. Run the health check first.")
        else:
            opts = bad.source_id.tolist()
            lab = {r.source_id: f"[{r.jurisdiction}] {r['name']} — {r.link_health}" for _, r in bad.iterrows()}
            pick = st.selectbox("Broken / unreachable link", opts, format_func=lambda i: lab.get(i, str(i)), key="recpick")
            if st.button("🛠 Run recovery on this link"):
                with st.spinner("Running Tavily + Claude recovery…"):
                    outcome, url = agents.recover(int(pick))
                st.success(f"{outcome}: {url or '—'}")
            with st.expander("Recovery log", expanded=True):
                recovery_log(int(pick))
        st.markdown("#### All sources")
        jf = st.multiselect("Filter", list(JNAME), default=[], format_func=lambda c: JNAME[c], key="flt")
        show = sources_df(jf or None)
        st.dataframe(show[["jurisdiction", "name", "link_health", "last_http_status", "source_class", "url", "last_checked"]],
                     width='stretch', hide_index=True)

    # ---- Human action queue
    with tabs[1]:
        rows = db.q("""SELECT s.*, p.name, p.jurisdiction, a.name AS agency, a.contact, a.main_url
                       FROM posting_sources s JOIN postings p ON p.id=s.posting_id LEFT JOIN agencies a ON a.id=p.agency_id
                       WHERE s.link_health IN ('Needs human action','Unreachable') ORDER BY p.jurisdiction""")
        st.subheader(f"Needs human action ({len(rows)})")
        for r in rows:
            with st.expander(f"[{r['jurisdiction']}] {r['name']} — {r['link_health']}"):
                st.write(f"**Agency:** {r['agency'] or 'unknown'} · **Contact:** {r['contact'] or 'not on file'} · {r['main_url'] or ''}")
                st.write(f"**Original URL:** {r['original_url'] or 'none'}")
                recovery_log(r["id"])
                new = st.text_input("Set URL", key=f"u{r['id']}")
                b1, b2, b3 = st.columns(3)
                if b1.button("Set URL", key=f"s{r['id']}") and new:
                    if agents.approved_for(new, r["jurisdiction"]):
                        agents.set_health(r["id"], "Healthy (moved)", "manual", url=new, cls="official")
                        db.log_recovery(r["id"], "Human", f"{reviewer} set URL", new, "Healthy (moved)")
                        st.rerun()
                    else:
                        st.error(f"{db.domain_of(new)} is not an approved domain. Approve it first (only if it is the agency's own domain).")
                if b2.button("Approve domain of URL", key=f"d{r['id']}") and new:
                    db.x("INSERT OR IGNORE INTO approved_domains VALUES(?,?,?,?,?)",
                         (db.domain_of(new), r["jurisdiction"], None, reviewer, db.now()[:10]))
                    db.log_agent("Human", "approve domain", db.domain_of(new), r["jurisdiction"], reviewer)
                    st.success(f"Approved {db.domain_of(new)}")
                if b3.button("Mark discontinued", key=f"x{r['id']}"):
                    db.x("UPDATE postings SET status='Discontinued' WHERE id=?", (r["posting_id"],))
                    agents.set_health(r["id"], "Discontinued")
                    st.rerun()
        flags = db.q("SELECT f.*, p.name FROM customer_flags f JOIN postings p ON p.id=f.posting_id WHERE f.status='open'")
        if flags:
            st.subheader("Customer flags")
            st.dataframe(pd.DataFrame(flags), hide_index=True)

    # ---- QC queue
    with tabs[2]:
        st.subheader("Detect a change")
        allp = db.q("SELECT p.id, p.jurisdiction, p.name FROM postings p JOIN versions v ON v.posting_id=p.id GROUP BY p.id")
        lab = {p["id"]: f"[{p['jurisdiction']}] {p['name']}" for p in allp}
        default = next((p["id"] for p in allp if p["jurisdiction"] == "US-CA" and p["name"] == "Minimum Wage"), allp[0]["id"])
        c1, c2 = st.columns([3, 1])
        pid = c1.selectbox("Posting to check", list(lab), index=list(lab).index(default), format_func=lambda i: lab.get(i, str(i)), key="qcpick")
        if c2.button("🔍 Check for new version", type="primary"):
            with st.spinner("Archiving old file, searching official domains, comparing with Claude…"):
                res = agents.detect_change(int(pid))
            st.info(res)

        st.subheader("Link updates pending QC")
        lk = db.q("""SELECT s.*, p.name, p.jurisdiction FROM posting_sources s JOIN postings p ON p.id=s.posting_id
                     WHERE s.link_health='Auto-updated, pending QC'""")
        for r in lk:
            with st.expander(f"[{r['jurisdiction']}] {r['name']}"):
                st.write(f"Old: {r['original_url']}  \nNew: {r['url']}")
                recovery_log(r["id"])
                a, b = st.columns(2)
                if a.button("Approve link", key=f"la{r['id']}"):
                    agents.set_health(r["id"], "Healthy (moved)", "QC", cls="official")
                    db.log_recovery(r["id"], "Human QC", f"Approved by {reviewer}", r["url"], "Healthy (moved)")
                    st.rerun()
                if b.button("Reject", key=f"lr{r['id']}"):
                    agents.set_health(r["id"], "Needs human action")
                    st.rerun()

        st.subheader("Content changes pending QC")
        ch = db.q("""SELECT c.*, v.posting_id, v.url, v.extracted_text, v.revision_date, v.revision_basis, v.effective_date,
                     v.previous_version, p.name, p.jurisdiction FROM changes c JOIN versions v ON v.id=c.version_id
                     JOIN postings p ON p.id=v.posting_id WHERE c.review_status='Pending QC'
                     ORDER BY (c.update_type='M') DESC, COALESCE(v.effective_date,'9999'), c.ai_confidence""")
        if not ch:
            st.caption("Queue empty.")
        hi_non = [c for c in ch if c["update_type"] == "Non" and (c["ai_confidence"] or 0) >= 0.85]
        if hi_non and st.button(f"Batch-approve {len(hi_non)} high-confidence Non changes"):
            for c in hi_non:
                approve_change(c, reviewer, "batch approved")
            st.rerun()
        for c in ch:
            prev = db.q("SELECT * FROM versions WHERE id=?", (c["previous_version"],))[0]
            with st.expander(f"{'🔴 M' if c['update_type'] == 'M' else '⚪ Non'} · [{c['jurisdiction']}] {c['name']} · "
                             f"confidence {c['ai_confidence']}", expanded=True):
                st.markdown(f"**Summary:** {c['summary']}  \n**Type:** {c['change_type']} · **Update:** {c['update_type']}")
                st.markdown(f"**Plain-language explanation:** {c['explanation']}")
                st.write(f"Revision: {c['revision_date'] or '—'} (basis: {c['revision_basis']}) · Effective: {c['effective_date'] or '—'}")
                l, r = st.columns(2)
                l.markdown(f"**Previous (v{prev['version_number']})** · [{prev['url']}]({prev['url']})")
                l.text_area("old", (prev["extracted_text"] or "")[:6000], height=260, key=f"o{c['id']}", label_visibility="collapsed")
                r.markdown(f"**New** · [{c['url']}]({c['url']})")
                r.text_area("new", (c["extracted_text"] or "")[:6000], height=260, key=f"n{c['id']}", label_visibility="collapsed")
                cl = json.loads(c["details"] or "[]")
                if cl:
                    st.markdown("**Clause-by-clause (Claude)**")
                    st.dataframe(pd.DataFrame(cl), hide_index=True, width='stretch')
                with st.expander("Text diff"):
                    st.code(agents.text_diff(prev["extracted_text"], c["extracted_text"])[:8000] or "no line-level diff", language="diff")
                rev = json.loads(c["ai_review"] or "{}")
                st.markdown("**AI review**")
                for k in rev.get("checks", []):
                    st.write(("✅ " if k["pass"] else "⚠️ ") + f"{k['check']} — {k['detail']}")
                if rev.get("open_questions"):
                    st.write("Open questions: " + "; ".join(q for q in rev["open_questions"] if q))
                st.markdown("**Human QC checklist**")
                k1 = st.checkbox("Link opens and is official", key=f"k1{c['id']}")
                k2 = st.checkbox("Date and its basis are correct", key=f"k2{c['id']}")
                k3 = st.checkbox("Summary matches the document", key=f"k3{c['id']}")
                k4 = st.checkbox("Required / conditional / optional is correct", key=f"k4{c['id']}")
                note = st.text_input("Note", key=f"nt{c['id']}")
                a, b = st.columns(2)
                if a.button("✅ Approve", key=f"ap{c['id']}", disabled=not (k1 and k2 and k3 and k4)):
                    approve_change(c, reviewer, note)
                    st.rerun()
                if b.button("❌ Reject", key=f"rj{c['id']}"):
                    db.x("UPDATE changes SET review_status='Rejected', reviewer=?, reviewed_date=?, review_note=? WHERE id=?",
                         (reviewer, db.now(), note, c["id"]))
                    db.x("UPDATE versions SET approval='rejected' WHERE id=?", (c["version_id"],))
                    st.rerun()

    # ---- Rules queue
    with tabs[3]:
        st.subheader("Applicability rules")
        allp = db.q("SELECT id, jurisdiction, name FROM postings ORDER BY jurisdiction, id")
        lab = {p["id"]: f"[{p['jurisdiction']}] {p['name']}" for p in allp}
        pid = st.selectbox("Posting for rule", list(lab), format_func=lambda i: lab.get(i, str(i)), key="rp")
        if st.button("🧠 Draft rule with Claude (from official sources via Tavily)"):
            with st.spinner("Researching official sources…"):
                agents.draft_rule(int(pid))
            st.rerun()
        for r in db.q("""SELECT r.*, p.name, p.jurisdiction FROM applicability_rules r JOIN postings p ON p.id=r.posting_id
                         ORDER BY r.id DESC"""):
            with st.expander(f"{r['status']} · [{r['jurisdiction']}] {r['name']}"):
                st.json(json.loads(r["conditions"] or "{}"))
                if r["status"] == "Pending approval":
                    a, b = st.columns(2)
                    if a.button("Approve rule", key=f"ra{r['id']}"):
                        db.x("UPDATE applicability_rules SET status='Approved', approved_by=? WHERE id=?", (reviewer, r["id"]))
                        st.rerun()
                    if b.button("Reject rule", key=f"rr{r['id']}"):
                        db.x("UPDATE applicability_rules SET status='Rejected', approved_by=? WHERE id=?", (reviewer, r["id"]))
                        st.rerun()

    # ---- Updates & audits
    with tabs[4]:
        st.subheader("Upcoming updates")
        st.dataframe(pd.DataFrame(db.q("SELECT * FROM upcoming_updates")), hide_index=True, width='stretch')
        st.subheader("Annual audits")
        st.dataframe(pd.DataFrame(db.q("SELECT * FROM audits")), hide_index=True, width='stretch')
        st.subheader("Approved domains")
        st.dataframe(pd.DataFrame(db.q("SELECT * FROM approved_domains ORDER BY jurisdiction")), hide_index=True, width='stretch')

    # ---- Agent log
    with tabs[5]:
        st.subheader("Every Tavily and Claude call")
        st.dataframe(pd.DataFrame(db.q("SELECT * FROM agent_log ORDER BY id DESC")), hide_index=True, width='stretch')


def approve_change(c, reviewer, note):
    db.x("UPDATE changes SET review_status='Approved', reviewer=?, reviewed_date=?, review_note=? WHERE id=?",
         (reviewer, db.now(), note, c["id"]))
    db.x("UPDATE versions SET approval='approved', release_date=? WHERE id=?", (db.now()[:10], c["version_id"]))
    db.x("UPDATE posting_sources SET url=?, link_health='Healthy', source_class='official' WHERE posting_id=?", (c["url"], c["posting_id"]))
    db.log_agent("Human", "QC approve change", c["name"], c["jurisdiction"], f"{reviewer}: {note}")


# ================================================================== CUSTOMER
def requirements(loc):
    juris = ["US-FED", loc["state"]]
    rows = db.q(f"""SELECT p.*, j.name AS jname, s.url, s.link_health, s.source_class FROM postings p
                    JOIN jurisdictions j ON j.code=p.jurisdiction JOIN posting_sources s ON s.posting_id=p.id
                    WHERE p.jurisdiction IN ({','.join('?' * len(juris))}) AND p.status!='Discontinued'
                    ORDER BY p.jurisdiction DESC, p.id""", tuple(juris))
    rules = {r["posting_id"]: json.loads(r["conditions"] or "{}")
             for r in db.q("SELECT * FROM applicability_rules WHERE status='Approved'")}
    out = []
    for r in rows:
        v = db.current_version(r["id"])
        pend = db.q("SELECT id FROM versions WHERE posting_id=? AND approval='pending'", (r["id"],))
        r.update(version_number=v["version_number"] if v else None, revision_date=v["revision_date"] if v else None,
                 revision_basis=v["revision_basis"] if v else None, version_id=v["id"] if v else None,
                 pending=bool(pend), bucket=r["requirement"].capitalize(), why=r["condition_reason"] or "")
        rule = rules.get(r["id"])
        if rule:
            me = rule.get("min_employees")
            if isinstance(me, (int, float)) and loc["headcount"] < me:
                r["bucket"], r["why"] = "Not applicable", f"Approved rule: applies at {int(me)}+ employees"
            if rule.get("federal_contractor_only"):
                r["bucket"], r["why"] = "Conditional", "Approved rule: federal contractors only"
        if r["bucket"] == "Conditional" and r["industry_tags"] and loc["industry"] in r["industry_tags"]:
            r["why"] += " — ⭐ matches your industry"
        out.append(r)
    return out


def link_md(r):
    if r["link_health"] in ("Healthy", "Healthy (moved)", "Not checked") and r["url"]:
        return f"[official link]({r['url']})"
    if r["link_health"] == "Auto-updated, pending QC":
        return "link pending review"
    return "official link under review"


def customer():
    locs = db.q("SELECT * FROM locations")
    tabs = st.tabs(["Requirements & checklist", "Poster detail", "Ask a question", "Changes feed",
                    "Remote workers (e-poster)", "Locations"])
    loc_lab = {l["id"]: f"{l['name']} — {l['city']} {l['zip']} · {l['headcount']} employees · {l['industry']}" for l in locs}
    loc_id = st.sidebar.selectbox("Location", list(loc_lab), format_func=lambda i: loc_lab[i])
    loc = next(l for l in locs if l["id"] == loc_id)
    reqs = requirements(loc)

    with tabs[0]:
        st.subheader(f"Required postings for {loc['city']}, CA {loc['zip']}")
        st.caption("Federal + California. City/county: no Aliso Viejo or Orange County local postings on file.")
        disclaimer()
        for bucket in ["Required", "Conditional", "Optional", "Not applicable"]:
            items = [r for r in reqs if r["bucket"] == bucket]
            if not items:
                continue
            st.markdown(f"### {bucket} ({len(items)})")
            for r in items:
                ck = db.q("SELECT * FROM checklist_items WHERE location_id=? AND posting_id=?", (loc_id, r["id"]))
                c1, c2 = st.columns([5, 1])
                stale = ck and ck[0]["version_id"] != r["version_id"]
                c1.markdown(f"**{r['name']}** · {r['jname']}" + (f" — _{r['why']}_" if r["why"] else "") +
                            f"  \nRevision {r['revision_date'] or 'unknown'} (basis: {r['revision_basis'] or 'unknown'}) · "
                            f"source: {r['source_class'] or '—'} · {link_md(r)}" +
                            (" · 🕒 **Pending review** (new version detected)" if r["pending"] else "") +
                            (" · ⚠️ **Version changed since you marked it displayed**" if stale else ""))
                done = c2.checkbox("Displayed", value=bool(ck and ck[0]["displayed"] and not stale), key=f"ck{loc_id}_{r['id']}")
                if done and not (ck and ck[0]["displayed"] and not stale):
                    db.x("DELETE FROM checklist_items WHERE location_id=? AND posting_id=?", (loc_id, r["id"]))
                    db.x("INSERT INTO checklist_items(location_id,posting_id,version_id,displayed,date,confirmed_by) VALUES(?,?,?,?,?,?)",
                         (loc_id, r["id"], r["version_id"], 1, db.now()[:10], "HR"))
        disclaimer()

    with tabs[1]:
        lab = {r["id"]: f"[{r['jname']}] {r['name']}" for r in reqs}
        default = next((r["id"] for r in reqs if r["name"] == "Minimum Wage"), reqs[0]["id"])
        pid = st.selectbox("Poster", list(lab), index=list(lab).index(default), format_func=lambda i: lab.get(i, str(i)), key="custpick")
        r = next(x for x in reqs if x["id"] == pid)
        st.subheader(r["name"])
        ag = db.q("SELECT * FROM agencies WHERE id=?", (r["agency_id"],))
        st.write(f"**Jurisdiction:** {r['jname']} · **Agency:** {ag[0]['name'] if ag else '—'} · **Requirement:** {r['bucket']} "
                 f"{('(' + r['why'] + ')') if r['why'] else ''}  \n**Statute:** {r['statute'] or 'not recorded yet'} · "
                 f"**Source class:** {r['source_class'] or '—'} · {link_md(r)}")
        vers = db.q("SELECT * FROM versions WHERE posting_id=? ORDER BY version_number", (pid,))
        st.markdown("**Version timeline**")
        st.dataframe(pd.DataFrame([{"version": v["version_number"], "status": "Pending review" if v["approval"] == "pending" else v["approval"],
                                    "revision date": v["revision_date"], "basis": v["revision_basis"],
                                    "effective": v["effective_date"], "url": v["url"]} for v in vers]), hide_index=True, width='stretch')
        appr = [v for v in vers if v["approval"] == "approved"]
        cur = appr[-1] if appr else None
        canada = r["jurisdiction"].startswith("CA-")
        if cur and cur["file_path"] and os.path.exists(cur["file_path"]) and not canada:
            with open(cur["file_path"], "rb") as f:
                st.download_button("Download archived current file", f.read(), file_name=os.path.basename(cur["file_path"]))
        ch = db.q("""SELECT c.* FROM changes c JOIN versions v ON v.id=c.version_id WHERE v.posting_id=? AND c.review_status='Approved'
                     ORDER BY c.id DESC""", (pid,))
        if ch:
            st.markdown(f"**What changed:** {ch[0]['summary']}  \n{ch[0]['explanation']}")
            if len(appr) >= 2:
                a, b = st.columns(2)
                a.text_area(f"v{appr[-2]['version_number']}", (appr[-2]["extracted_text"] or "")[:5000], height=240)
                b.text_area(f"v{appr[-1]['version_number']} (current)", (appr[-1]["extracted_text"] or "")[:5000], height=240)
        elif any(v["approval"] == "pending" for v in vers):
            st.info("🕒 A new version is pending review by our compliance team.")
        fl = st.text_input("Something wrong or missing? Tell us")
        if st.button("Flag for review") and fl:
            db.x("INSERT INTO customer_flags(location_id,posting_id,note,ts,status) VALUES(?,?,?,?,?)", (loc_id, pid, fl, db.now(), "open"))
            st.success("Sent to the research team.")
        disclaimer()

    with tabs[2]:
        st.subheader("Ask about your postings")
        qn = st.text_input("Question", "Do I need to post a minimum wage notice at my Aliso Viejo restaurant, and which version is current?")
        if st.button("Ask", type="primary"):
            records = [r for r in reqs if r["version_id"]]
            with st.spinner("Checking approved records first…"):
                ans = agents.answer(qn, loc, records)
            if ans["mode"] != "approved records":
                st.warning("From live official sources, not yet reviewed.")
            else:
                st.success("From approved records.")
            st.markdown(ans["answer"])
            st.markdown("**Citations**")
            for c in ans["cited"]:
                if "jname" in c:
                    st.write(f"- {c['jname']} · {c['name']} · statute: {c['statute'] or 'not recorded'} · v{c['version_number']} · "
                             f"revision {c['revision_date']} ({c['revision_basis']}) · {c['url']}")
                else:
                    st.write(f"- {c['name']} {c['url']}")
            disclaimer()

    with tabs[3]:
        st.subheader("Changes feed")
        h = pd.DataFrame(db.q("SELECT * FROM history_changes WHERE jurisdiction IN ('US-FED','US-CA','US-VA','CA-ON')"))
        live = db.q("""SELECT p.jurisdiction, p.name AS posting, c.summary, c.update_type, c.reviewed_date AS date FROM changes c
                       JOIN versions v ON v.id=c.version_id JOIN postings p ON p.id=v.posting_id WHERE c.review_status='Approved'""")
        if live:
            st.markdown("**New (approved in this app)**")
            st.dataframe(pd.DataFrame(live), hide_index=True, width='stretch')
        if not h.empty:
            a, b = st.columns(2)
            a.markdown("Changes per year (M vs Non)")
            a.bar_chart(h.pivot_table(index="year", columns="update_type", values="id", aggfunc="count", fill_value=0))
            b.markdown("Changes by jurisdiction")
            b.bar_chart(h.groupby("jurisdiction")["id"].count())
            st.caption("Historical feed imported from the Labor Law Center update log.")
            st.dataframe(h.sort_values("date", ascending=False)[["date", "jurisdiction", "posting", "update_type", "summary"]],
                         hide_index=True, width='stretch')
        disclaimer()

    with tabs[4]:
        st.subheader(f"E-poster page — {loc['name']}")
        st.caption("Shareable list of current postings with official links, for remote employees.")
        for r in [x for x in reqs if x["bucket"] == "Required"]:
            st.markdown(f"- **{r['name']}** ({r['jname']}) — {link_md(r)}")
        disclaimer()

    with tabs[5]:
        st.dataframe(pd.DataFrame(locs), hide_index=True)
        with st.form("addloc"):
            n = st.text_input("Name"); city = st.text_input("City"); z = st.text_input("ZIP")
            hc = st.number_input("Employees", 1, 100000, 10); ind = st.text_input("Industry", "restaurant")
            rem = st.checkbox("Has remote workers")
            if st.form_submit_button("Add location (California)"):
                db.x("""INSERT INTO locations(org_id,name,address,city,state,zip,headcount,industry,remote_workers)
                     VALUES(1,?,?,?,?,?,?,?,?)""", (n, city, city, "US-CA", z, int(hc), ind, int(rem)))
                st.rerun()


if role.startswith("Research"):
    st.title("Research portal")
    research()
else:
    st.title("Employer portal")
    customer()
