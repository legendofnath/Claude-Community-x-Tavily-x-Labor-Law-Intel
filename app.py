"""Labor Law Posting Intelligence - Build Day demo (Claude + Tavily). Multi-page dashboard."""
import json
import os

import pandas as pd
import plotly.express as px
import streamlit as st
import streamlit.components.v1 as components

import db
import ui_helpers
import seed

st.set_page_config(page_title="Labor Law Posting Intelligence", page_icon="🏛️", layout="wide")

db.init()
if not db.q("SELECT count(*) AS n FROM postings")[0]["n"]:
    seed.run()
else:
    seed.add_local()
db.x("""UPDATE postings SET agency_id=(SELECT a.id FROM agencies a WHERE a.jurisdiction=postings.jurisdiction
        AND (postings.name NOT LIKE '%Human Rights%' OR a.name LIKE '%Human Rights%') ORDER BY a.name LIKE '%Human Rights%' DESC, a.id LIMIT 1)
        WHERE agency_id IS NULL""")
import agents  # noqa: E402

NAVY, BLUE, GOLD, RED, GREEN, GRAY = "#162e51", "#1a4480", "#ffbe2e", "#b50909", "#00a91c", "#71767a"
HEALTH_COLORS = {"Healthy": GREEN, "Healthy (moved)": "#4d8055", "Auto-updated, pending QC": GOLD,
                 "Unreachable": "#e66f0e", "Broken": RED, "Needs human action": "#8b0a03",
                 "Not checked": "#a9aeb1", "No source on file": "#dfe1e2", "Discontinued": "#565c65"}
JNAME = {r["code"]: r["name"] for r in db.q("SELECT code,name FROM jurisdictions WHERE level NOT IN ('city','county')")}
ALLJ = {r["code"]: r["name"] for r in db.q("SELECT code,name FROM jurisdictions")}
PLOT = dict(template="plotly_white", font=dict(family="Source Sans Pro, Segoe UI, sans-serif", color="#1b1b1b"),
            margin=dict(l=10, r=10, t=40, b=10))

st.markdown(f"""
<style>
  .block-container {{padding-top: 1.2rem; max-width: 1300px;}}
  .gov-banner {{background:{NAVY}; color:white; padding:14px 22px; border-radius:6px; margin-bottom:18px;
               border-bottom:4px solid {GOLD};}}
  .gov-banner h1 {{color:white; font-size:1.55rem; margin:0; font-weight:700; padding:0;}}
  .gov-banner p {{color:#dfe1e2; margin:2px 0 0 0; font-size:.92rem;}}
  .kpi {{background:white; border:1px solid #dfe1e2; border-left:6px solid {BLUE}; border-radius:6px;
        padding:14px 16px;}}
  .kpi .v {{font-size:1.9rem; font-weight:700; color:{NAVY}; line-height:1.1;}}
  .kpi .l {{font-size:.85rem; color:{GRAY}; text-transform:uppercase; letter-spacing:.04em;}}
  .pill {{display:inline-block; padding:2px 10px; border-radius:12px; font-size:.78rem; font-weight:600;
         color:white; margin-right:6px;}}
  .muted {{color:{GRAY}; font-size:.88rem;}}
  .disclaimer {{background:#f0f0f0; border-left:4px solid {GRAY}; padding:8px 12px; font-size:.82rem;
               color:#3d4551; border-radius:4px; margin-top:14px;}}
</style>""", unsafe_allow_html=True)


# ------------------------------------------------------------------ helpers
def banner(title, sub):
    st.markdown(f'<div class="gov-banner"><h1>{title}</h1><p>{sub}</p></div>', unsafe_allow_html=True)


def kpis(items):
    cols = st.columns(len(items))
    for c, (label, value, color) in zip(cols, items):
        c.markdown(f'<div class="kpi" style="border-left-color:{color}"><div class="v">{value}</div>'
                   f'<div class="l">{label}</div></div>', unsafe_allow_html=True)


def pill(text, color):
    return f'<span class="pill" style="background:{color}">{text}</span>'


def disclaimer():
    st.markdown(f'<div class="disclaimer">⚖️ {db.DISCLAIMER}</div>', unsafe_allow_html=True)


def sources_df(juris=None):
    sql = """SELECT s.id AS source_id, p.id AS posting_id, p.jurisdiction, p.name, p.requirement, s.url,
             s.source_class, s.link_health, s.last_http_status, s.last_checked, s.original_url
             FROM posting_sources s JOIN postings p ON p.id=s.posting_id"""
    args = ()
    if juris:
        sql += f" WHERE p.jurisdiction IN ({','.join('?' * len(juris))})"
        args = tuple(juris)
    return pd.DataFrame(db.q(sql + " ORDER BY p.jurisdiction, p.id", args))


def history_df():
    h = pd.DataFrame(db.q("SELECT * FROM history_changes"))
    live = db.q("""SELECT p.jurisdiction, p.name AS posting, c.summary, c.update_type, substr(c.reviewed_date,1,10) AS date
                   FROM changes c JOIN versions v ON v.id=c.version_id JOIN postings p ON p.id=v.posting_id
                   WHERE c.review_status='Approved'""")
    if live:
        l = pd.DataFrame(live)
        l["year"] = pd.to_datetime(l["date"]).dt.year
        l["source"] = "Approved in app"
        h = pd.concat([h, l], ignore_index=True)
    if h.empty:
        return h
    h["date"] = pd.to_datetime(h["date"], errors="coerce")
    h["month"] = h["date"].dt.month_name().str[:3]
    h["Jurisdiction"] = h["jurisdiction"].map(JNAME)
    h["Type"] = h["update_type"].map({"M": "Mandatory (M)", "Non": "Non-mandatory"})
    return h


def recovery_timeline(source_id):
    rows = db.q("SELECT ts,step,result,candidates,outcome FROM link_recovery_log WHERE source_id=? ORDER BY id", (source_id,))
    if not rows:
        st.caption("No recovery activity yet.")
        return
    for r in rows:
        oc = r["outcome"] or ""
        color = GREEN if "Healthy" in oc else (GOLD if "QC" in oc else (RED if "human" in oc.lower() else BLUE))
        with st.container(border=True):
            st.markdown(f"{pill(r['step'], color)} <span class='muted'>{r['ts'][11:]}</span>", unsafe_allow_html=True)
            st.write(r["result"])
            cand = r["candidates"]
            if cand and cand not in ("", "[]"):
                try:
                    c = json.loads(cand)
                    if isinstance(c, list) and c and isinstance(c[0], dict):
                        st.dataframe(pd.DataFrame(c), hide_index=True, width="stretch",
                                     column_config={"url": st.column_config.LinkColumn("url"),
                                                    "confidence": st.column_config.ProgressColumn("confidence", min_value=0, max_value=1)})
                    elif isinstance(c, list) and c:
                        for u in c[:6]:
                            st.markdown(f"- {u}")
                except Exception:
                    st.caption(cand[:300])


def sidebar():
    with st.sidebar:
        tk, ak = agents.keys_ok()
        st.markdown(("🟢" if tk else "🔴") + " Tavily  " + ("🟢" if ak else "🔴") + " Claude")
        st.session_state.setdefault("reviewer", "Nathan")
        st.session_state.reviewer = st.text_input("Reviewer", st.session_state.reviewer)
        with st.expander("Live agent activity", expanded=True):
            for r in db.q("SELECT * FROM agent_log ORDER BY id DESC LIMIT 6"):
                icon = "🔎" if r["tool"] == "Tavily" else ("🧠" if r["tool"] == "Claude" else "👤")
                st.caption(f"{icon} {r['ts'][11:]} **{r['tool']}** · {r['action']}")


# ================================================================== INTELLIGENCE
def page_overview():
    banner("Labor Law Posting Intelligence",
           "Required workplace postings for U.S. Federal, California, Virginia and Ontario · official sources only · Claude + Tavily")
    src = sources_df()
    h = history_df()
    pend = db.q("SELECT count(*) n FROM changes WHERE review_status='Pending QC'")[0]["n"]
    healthy = int(src.link_health.isin(["Healthy", "Healthy (moved)"]).sum())
    checked = int((~src.link_health.isin(["Not checked", "No source on file"])).sum())
    kpis([("Postings tracked", len(src), BLUE),
          ("Jurisdictions", src.jurisdiction.nunique(), BLUE),
          ("Healthy links", f"{healthy}/{checked or '—'}", GREEN),
          ("Need human action", int((src.link_health == "Needs human action").sum()), RED),
          ("Changes pending QC", pend, GOLD)])
    st.write("")
    sel = st.multiselect("Jurisdictions", list(JNAME), default=["US-FED", "US-CA", "US-VA", "CA-ON"], format_func=lambda c: JNAME[c])
    hh = h[h.jurisdiction.isin(sel)] if not h.empty else h
    c1, c2 = st.columns([3, 2])
    with c1, st.container(border=True):
        if not hh.empty:
            y = hh.groupby(["year", "Type"]).size().reset_index(name="Updates")
            fig = px.bar(y, x="year", y="Updates", color="Type", title="Posting updates per year",
                         color_discrete_map={"Mandatory (M)": NAVY, "Non-mandatory": "#73b3e7"})
            fig.update_layout(**PLOT, legend_title=None, xaxis=dict(dtick=1))
            st.plotly_chart(fig, width="stretch")
    with c2, st.container(border=True):
        if not hh.empty:
            j = hh.groupby("Jurisdiction").size().reset_index(name="Updates").sort_values("Updates")
            fig = px.bar(j, x="Updates", y="Jurisdiction", orientation="h", title="Most active jurisdictions",
                         color_discrete_sequence=[BLUE])
            fig.update_layout(**PLOT)
            st.plotly_chart(fig, width="stretch")
    c3, c4 = st.columns([3, 2])
    with c3, st.container(border=True):
        if not hh.empty:
            months = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
            m = hh.dropna(subset=["month"]).groupby(["year", "month"]).size().reset_index(name="n")
            piv = m.pivot(index="year", columns="month", values="n").reindex(columns=months).fillna(0)
            fig = px.imshow(piv, color_continuous_scale=["#f0f0f0", "#73b3e7", NAVY], aspect="auto",
                            title="When updates land (month × year)", labels=dict(color="Updates"))
            fig.update_layout(**PLOT)
            st.plotly_chart(fig, width="stretch")
    with c4, st.container(border=True):
        hc = src[src.jurisdiction.isin(sel)].link_health.value_counts().reset_index()
        hc.columns = ["Health", "Links"]
        fig = px.pie(hc, names="Health", values="Links", hole=.55, title="Official link health",
                     color="Health", color_discrete_map=HEALTH_COLORS)
        fig.update_layout(**PLOT, legend=dict(orientation="h", y=-0.15))
        st.plotly_chart(fig, width="stretch")
    with st.container(border=True):
        st.markdown("#### Latest updates")
        if not hh.empty:
            for _, r in hh.sort_values("date", ascending=False).head(8).iterrows():
                tag = pill("M", NAVY) if r["update_type"] == "M" else pill("Non", GRAY)
                st.markdown(f"{tag} **{r['posting']}** · {r['Jurisdiction']} · <span class='muted'>{str(r['date'])[:10]}</span>"
                            f"<br><span class='muted'>{r['summary'] or ''}</span>", unsafe_allow_html=True)
            st.caption("History imported from the Labor Law Center update log; new items appear after human QC approval.")


def page_viewer():
    banner("Poster Viewer", "See the posting, its official source and the issuing agency's site")
    c1, c2 = st.columns(2)
    j = c1.selectbox("Jurisdiction", list(JNAME), index=1, format_func=lambda c: JNAME[c], key="vj")
    posts = db.q("""SELECT p.*, s.url, s.link_health, s.source_class, s.original_url, a.name AS agency, a.main_url, a.contact
                    FROM postings p JOIN posting_sources s ON s.posting_id=p.id LEFT JOIN agencies a ON a.id=p.agency_id
                    WHERE p.jurisdiction=? ORDER BY p.requirement, p.name""", (j,))
    lab = {p["id"]: p["name"] for p in posts}
    default = next((p["id"] for p in posts if p["name"] == "Minimum Wage"), posts[0]["id"])
    pid = c2.selectbox("Posting", list(lab), index=list(lab).index(default), format_func=lambda i: lab.get(i, str(i)), key="vp")
    p = next(x for x in posts if x["id"] == pid)
    v = db.current_version(pid)
    pending = db.q("SELECT id FROM versions WHERE posting_id=? AND approval='pending'", (pid,))
    left, right = st.columns([1, 2])
    with left:
        with st.container(border=True):
            st.markdown(f"### {p['name']}")
            st.markdown(pill(p["requirement"].capitalize(), NAVY if p["requirement"] == "required" else GRAY) +
                        pill(p["link_health"], HEALTH_COLORS.get(p["link_health"], GRAY)) +
                        (pill("Pending review", GOLD) if pending else ""), unsafe_allow_html=True)
            if p["condition_reason"]:
                st.caption(p["condition_reason"])
            st.markdown(f"**Agency:** {p['agency'] or '—'}  \n**Contact:** {p['contact'] or 'not on file'}  \n"
                        f"**Source class:** {p['source_class'] or '—'}  \n**Statute:** {p['statute'] or 'not recorded yet'}")
            if v:
                st.markdown(f"**Current version:** v{v['version_number']}  \n**Revision:** {v['revision_date'] or 'unknown'} "
                            f"_(basis: {v['revision_basis']})_  \n**Effective:** {v['effective_date'] or '—'}")
        with st.container(border=True):
            if p["url"]:
                st.link_button("📄 Open official poster", p["url"], width="stretch", type="primary")
            if p["main_url"]:
                st.link_button("🏛️ Open agency site", p["main_url"], width="stretch")
    with right:
        canada = j.startswith("CA-")
        tabs = st.tabs(["Archived copy", "Live site", "Version history"])
        with tabs[0]:
            if canada:
                st.info("Canadian posters are shown as official links only (Crown copyright).")
            elif v and v.get("file_path") and os.path.exists(v["file_path"]):
                with open(v["file_path"], "rb") as f:
                    data = f.read()
                img = ui_helpers.first_page_png(data)
                if img:
                    st.image(img, caption=f"Archived v{v['version_number']}, page 1", width="stretch")
                elif v["extracted_text"]:
                    st.text_area("Archived text", v["extracted_text"][:6000], height=480)
                st.download_button("Download archived file", data, file_name=os.path.basename(v["file_path"]))
            else:
                st.caption("No archived copy yet. Copies are stored the first time the monitor reads this file. "
                           "Use **Open official poster** to see it on the agency's site.")
        with tabs[1]:
            if p["url"]:
                st.caption("Many agency sites block embedding, so this area may stay blank. Use **Open official poster**.")
                components.iframe(p["url"], height=620, scrolling=True)
            else:
                st.info("No official link on file. This item is in the research queue.")
        with tabs[2]:
            for vv in db.q("SELECT * FROM versions WHERE posting_id=? ORDER BY version_number DESC", (pid,)):
                with st.container(border=True):
                    status = "Pending review" if vv["approval"] == "pending" else vv["approval"].capitalize()
                    st.markdown(f"**v{vv['version_number']}** · {status} · revision {vv['revision_date'] or 'unknown'} "
                                f"({vv['revision_basis']}) · [source]({vv['url']})")
                    ch = db.q("SELECT * FROM changes WHERE version_id=?", (vv["id"],))
                    if ch:
                        st.markdown(f"_{ch[0]['summary']}_")
    disclaimer()


# ================================================================== RESEARCH
def page_health():
    banner("Link Health", "Steps 1–2: direct HTTP check of every official source (no Tavily credits)")
    df = sources_df()
    c1, c2 = st.columns([3, 1])
    js = c1.multiselect("Jurisdictions to check", list(JNAME), default=["US-CA"], format_func=lambda c: JNAME[c])
    c2.write("")
    if c2.button("▶ Run health check", type="primary", width="stretch"):
        ids = sources_df(js)["source_id"].tolist()
        with st.spinner(f"Checking {len(ids)} official links…"):
            res = agents.check_many(ids)
        st.toast(str(pd.Series(res).value_counts().to_dict()))
        st.rerun()
    with st.container(border=True):
        g = df.groupby(["jurisdiction", "link_health"]).size().reset_index(name="Links")
        g["Jurisdiction"] = g.jurisdiction.map(JNAME)
        fig = px.bar(g, x="Links", y="Jurisdiction", color="link_health", orientation="h",
                     color_discrete_map=HEALTH_COLORS, title="Link health by jurisdiction")
        fig.update_layout(**PLOT, legend_title=None, height=320)
        st.plotly_chart(fig, width="stretch")
    with st.container(border=True):
        f = st.radio("Show", ["All", "Broken", "Unreachable", "Healthy", "Not checked"], horizontal=True)
        show = df if f == "All" else df[df.link_health.str.startswith(f)]
        st.dataframe(show[["jurisdiction", "name", "link_health", "last_http_status", "url"]], hide_index=True, width="stretch",
                     column_config={"url": st.column_config.LinkColumn("Official URL")}, height=380)


def page_recovery():
    banner("Link Recovery Agent", "Tavily Map → official-domain Search → lead Search → Wayback → Claude match scoring")
    df = sources_df()
    bad = df[df.link_health.isin(["Broken", "Unreachable", "Needs human action", "Auto-updated, pending QC", "Healthy (moved)"])]
    if bad.empty:
        st.info("No broken links yet. Run the health check on the Link health page first.")
        return
    lab = {r.source_id: f"[{r.jurisdiction}] {r['name']} — {r.link_health}" for _, r in bad.iterrows()}
    opts = list(lab)
    default = next((i for i in opts if "Workplace Discrimination" in lab[i]), opts[0])
    c1, c2 = st.columns([3, 1])
    pick = c1.selectbox("Link", opts, index=opts.index(default), format_func=lambda i: lab.get(i, str(i)), key="recpick")
    c2.write("")
    if c2.button("🛠 Run recovery", type="primary", width="stretch"):
        with st.spinner("Tavily is searching official sources; Claude is scoring candidates…"):
            outcome, url = agents.recover(int(pick))
        st.toast(outcome)
        st.rerun()
    row = df[df.source_id == pick].iloc[0]
    with st.container(border=True):
        a, b = st.columns(2)
        a.markdown(f"**Original (2022):** {row.original_url or 'none on file'}")
        b.markdown(f"**Current:** {row.url or '—'}  \n{pill(row.link_health, HEALTH_COLORS.get(row.link_health, GRAY))}",
                   unsafe_allow_html=True)
    st.markdown("#### Recovery log")
    recovery_timeline(int(pick))


def page_actions():
    banner("Action Queue", "Items the agents could not confirm from an official source, and link updates awaiting QC")
    reviewer = st.session_state.reviewer
    rows = db.q("""SELECT s.*, p.name, p.jurisdiction, a.name AS agency, a.contact, a.main_url
                   FROM posting_sources s JOIN postings p ON p.id=s.posting_id LEFT JOIN agencies a ON a.id=p.agency_id
                   WHERE s.link_health IN ('Needs human action','Unreachable') ORDER BY p.jurisdiction""")
    lk = db.q("""SELECT s.*, p.name, p.jurisdiction FROM posting_sources s JOIN postings p ON p.id=s.posting_id
                 WHERE s.link_health='Auto-updated, pending QC'""")
    kpis([("Needs human action", sum(r["link_health"] == "Needs human action" for r in rows), RED),
          ("Unreachable (retrying)", sum(r["link_health"] == "Unreachable" for r in rows), "#e66f0e"),
          ("Link updates to QC", len(lk), GOLD)])
    st.write("")
    t1, t2 = st.tabs(["Link updates to approve", "Needs human action"])
    with t1:
        if not lk:
            st.caption("Nothing waiting.")
        for r in lk:
            with st.container(border=True):
                st.markdown(f"**[{r['jurisdiction']}] {r['name']}**")
                st.markdown(f"Old: {r['original_url']}  \nNew: [{r['url']}]({r['url']})")
                a, b, _ = st.columns([1, 1, 3])
                if a.button("✅ Approve", key=f"la{r['id']}", type="primary"):
                    agents.set_health(r["id"], "Healthy (moved)", "QC", cls="official")
                    db.log_recovery(r["id"], "Human QC", f"Approved by {reviewer}", r["url"], "Healthy (moved)")
                    db.log_agent("Human", "approve link", r["name"], r["jurisdiction"], reviewer)
                    st.rerun()
                if b.button("Reject", key=f"lr{r['id']}"):
                    agents.set_health(r["id"], "Needs human action")
                    db.log_recovery(r["id"], "Human QC", f"Rejected by {reviewer}", r["url"], "Needs human action")
                    db.log_human("reject link", r["name"], r["jurisdiction"], reviewer, r["url"])
                    st.rerun()
    with t2:
        if not rows:
            st.caption("Nothing waiting.")
        for r in rows:
            with st.expander(f"[{r['jurisdiction']}] {r['name']} — {r['link_health']}"):
                st.markdown(f"**Agency:** {r['agency'] or 'unknown'} · **Contact:** {r['contact'] or 'not on file'}  \n"
                            f"**Agency site:** {r['main_url'] or '—'}  \n**Original URL:** {r['original_url'] or 'none'}")
                new = st.text_input("Official URL", key=f"u{r['id']}")
                b1, b2, b3 = st.columns(3)
                if b1.button("Set URL", key=f"s{r['id']}") and new:
                    if agents.approved_for(new, r["jurisdiction"]):
                        agents.set_health(r["id"], "Healthy (moved)", "manual", url=new, cls="official")
                        db.log_recovery(r["id"], "Human", f"{reviewer} set URL", new, "Healthy (moved)")
                        db.log_human("set URL", r["name"], r["jurisdiction"], reviewer, new)
                        st.rerun()
                    else:
                        st.error(f"{db.domain_of(new)} is not an approved agency domain.")
                if b2.button("Approve domain", key=f"d{r['id']}") and new:
                    db.x("INSERT OR IGNORE INTO approved_domains VALUES(?,?,?,?,?)",
                         (db.domain_of(new), r["jurisdiction"], None, reviewer, db.now()[:10]))
                    db.log_human("approve domain", db.domain_of(new), r["jurisdiction"], reviewer, new)
                    st.success(f"Approved {db.domain_of(new)}")
                if b3.button("Mark discontinued", key=f"x{r['id']}"):
                    db.set_discontinued(r["posting_id"], reviewer, "from Action Queue")
                    st.rerun()
                st.markdown("**Recovery log**")
                recovery_timeline(r["id"])


def approve_change(c, reviewer, note):
    db.approve_change(c, reviewer, note)


def page_changes():
    banner("Change Review", "Detect a new version → Claude compares clause by clause → AI review → human QC")
    reviewer = st.session_state.reviewer
    allp = db.q("SELECT p.id, p.jurisdiction, p.name FROM postings p JOIN versions v ON v.posting_id=p.id GROUP BY p.id")
    lab = {p["id"]: f"[{p['jurisdiction']}] {p['name']}" for p in allp}
    default = next((p["id"] for p in allp if p["jurisdiction"] == "US-CA" and p["name"] == "Minimum Wage"), allp[0]["id"])
    with st.container(border=True):
        c1, c2 = st.columns([3, 1])
        pid = c1.selectbox("Posting to monitor", list(lab), index=list(lab).index(default),
                           format_func=lambda i: lab.get(i, str(i)), key="qcpick")
        c2.write("")
        if c2.button("🔍 Check for new version", type="primary", width="stretch"):
            with st.spinner("Archiving the stored file, searching official domains, comparing with Claude…"):
                res = agents.detect_change(int(pid))
            st.toast(res.get("status", ""))
            st.rerun()
        with st.expander("Posting has ended? Mark it discontinued"):
            why = st.text_input("Reason (for example, the law expired)", key="discwhy")
            if st.button("Mark discontinued", key="discbtn", disabled=not why):
                db.set_discontinued(int(pid), reviewer, why)
                st.toast("Marked discontinued. Employers no longer see it as required.")
                st.rerun()
    ch = db.q("""SELECT c.*, v.posting_id, v.url, v.extracted_text, v.revision_date, v.revision_basis, v.effective_date,
                 v.previous_version, p.name, p.jurisdiction FROM changes c JOIN versions v ON v.id=c.version_id
                 JOIN postings p ON p.id=v.posting_id WHERE c.review_status='Pending QC'
                 ORDER BY (c.update_type='M') DESC, COALESCE(v.effective_date,'9999'), c.ai_confidence""")
    if not ch:
        st.info("QC queue is empty. Run a check above.")
        return
    labc = {c["id"]: f"{'M' if c['update_type'] == 'M' else 'Non'} · [{c['jurisdiction']}] {c['name']}" for c in ch}
    cid = st.radio("QC queue (mandatory first, then soonest effective date, then lowest confidence)", list(labc),
                   format_func=lambda i: labc[i], horizontal=True)
    c = next(x for x in ch if x["id"] == cid)
    prev = db.q("SELECT * FROM versions WHERE id=?", (c["previous_version"],))[0]
    auto = not c["summary"] and not st.session_state.get(f"auto{c['id']}")
    if auto or st.button("🧠 Re-run Claude analysis", key=f"re{c['id']}"):
        st.session_state[f"auto{c['id']}"] = True
        if not c["summary"]:
            st.warning("Claude's analysis didn't come through. Running it again…")
        with st.spinner("Claude is comparing the two versions clause by clause…"):
            agents.reanalyze(c["id"])
        st.rerun()
    t1, t2, t3, t4 = st.tabs(["Summary", "Side by side", "AI review", "Approve"])
    with t1:
        kpis([("Update type", c["update_type"] or "—", NAVY if c["update_type"] == "M" else GRAY),
              ("Change type", (c["change_type"] or "—").capitalize(), BLUE),
              ("AI confidence", f"{(c['ai_confidence'] or 0):.0%}", GOLD)])
        with st.container(border=True):
            st.markdown(f"#### {c['summary']}")
            st.write(c["explanation"])
            st.caption(f"Revision: {c['revision_date'] or '—'} (basis: {c['revision_basis']}) · Effective: {c['effective_date'] or '—'}")
        cl = json.loads(c["details"] or "[]")
        if cl:
            st.dataframe(pd.DataFrame(cl), hide_index=True, width="stretch")
    with t2:
        l, r = st.columns(2)
        l.markdown(f"**Previous v{prev['version_number']}** · [source]({prev['url']})")
        l.text_area("old", (prev["extracted_text"] or "")[:6000], height=440, key=f"o{c['id']}", label_visibility="collapsed")
        r.markdown(f"**New** · [source]({c['url']})")
        r.text_area("new", (c["extracted_text"] or "")[:6000], height=440, key=f"n{c['id']}", label_visibility="collapsed")
        with st.expander("Line diff"):
            st.code(agents.text_diff(prev["extracted_text"], c["extracted_text"])[:8000] or "no line-level diff", language="diff")
    with t3:
        rev = json.loads(c["ai_review"] or "{}")
        for k in rev.get("checks", []):
            with st.container(border=True):
                st.markdown(("✅ " if k["pass"] else "⚠️ ") + f"**{k['check']}** — {k['detail']}")
        if rev.get("open_questions"):
            st.markdown("**Open questions:** " + "; ".join(q for q in rev["open_questions"] if q))
    with t4:
        with st.container(border=True):
            k1 = st.checkbox("Link opens and is official", key=f"k1{c['id']}")
            k2 = st.checkbox("Date and its basis are correct", key=f"k2{c['id']}")
            k3 = st.checkbox("Summary matches the document", key=f"k3{c['id']}")
            k4 = st.checkbox("Required / conditional / optional is correct", key=f"k4{c['id']}")
            note = st.text_input("Note", key=f"nt{c['id']}")
            a, b, _ = st.columns([1, 1, 3])
            if a.button("✅ Approve", key=f"ap{c['id']}", type="primary", disabled=not (k1 and k2 and k3 and k4)):
                approve_change(c, reviewer, note)
                st.toast("Approved — employers now see this version")
                st.rerun()
            if b.button("❌ Reject", key=f"rj{c['id']}"):
                db.x("UPDATE changes SET review_status='Rejected', reviewer=?, reviewed_date=?, review_note=? WHERE id=?",
                     (reviewer, db.now(), note, c["id"]))
                db.x("UPDATE versions SET approval='rejected' WHERE id=?", (c["version_id"],))
                db.log_human("QC reject change", c["name"], c["jurisdiction"], reviewer, note)
                st.rerun()


def page_rules():
    banner("Applicability Rules", "Claude drafts who-must-post rules from official text; a person approves them")
    reviewer = st.session_state.reviewer
    allp = db.q("SELECT id, jurisdiction, name FROM postings ORDER BY jurisdiction, id")
    lab = {p["id"]: f"[{p['jurisdiction']}] {p['name']}" for p in allp}
    with st.container(border=True):
        c1, c2 = st.columns([3, 1])
        pid = c1.selectbox("Posting", list(lab), format_func=lambda i: lab.get(i, str(i)), key="rp")
        c2.write("")
        if c2.button("🧠 Draft rule", type="primary", width="stretch"):
            with st.spinner("Researching official sources…"):
                agents.draft_rule(int(pid))
            st.rerun()
    for r in db.q("""SELECT r.*, p.name, p.jurisdiction FROM applicability_rules r JOIN postings p ON p.id=r.posting_id
                     ORDER BY r.id DESC"""):
        with st.container(border=True):
            color = GOLD if r["status"].startswith("Pending") else (GREEN if r["status"] == "Approved" else GRAY)
            st.markdown(f"{pill(r['status'], color)} **[{r['jurisdiction']}] {r['name']}**", unsafe_allow_html=True)
            st.json(json.loads(r["conditions"] or "{}"), expanded=False)
            if r["status"] == "Pending approval":
                a, b, _ = st.columns([1, 1, 3])
                if a.button("Approve", key=f"ra{r['id']}", type="primary"):
                    db.x("UPDATE applicability_rules SET status='Approved', approved_by=? WHERE id=?", (reviewer, r["id"]))
                    db.log_human("approve rule", r["name"], r["jurisdiction"], reviewer)
                    st.rerun()
                if b.button("Reject", key=f"rr{r['id']}"):
                    db.x("UPDATE applicability_rules SET status='Rejected', approved_by=? WHERE id=?", (reviewer, r["id"]))
                    db.log_human("reject rule", r["name"], r["jurisdiction"], reviewer)
                    st.rerun()


def page_log():
    banner("Agent Activity Log", "Every Tavily and Claude call, with time, query, domains and result")
    log = pd.DataFrame(db.q("SELECT * FROM agent_log ORDER BY id DESC"))
    if log.empty:
        st.info("No agent calls yet.")
    else:
        kpis([("Tavily calls", int((log.tool == "Tavily").sum()), BLUE), ("Claude calls", int((log.tool == "Claude").sum()), NAVY),
              ("Human actions", int((log.tool == "Human").sum()), GREEN)])
        st.write("")
        st.dataframe(log, hide_index=True, width="stretch", height=520)
    with st.expander("Admin"):
        st.dataframe(pd.DataFrame(db.q("SELECT * FROM approved_domains ORDER BY jurisdiction")), hide_index=True, width="stretch")
        if st.button("Reset demo data (re-import seed files)"):
            seed.run()
            st.rerun()


# ================================================================== EMPLOYER
def requirements(loc):
    par = db.q("SELECT parent FROM jurisdictions WHERE code=?", (loc["state"],))
    juris = [par[0]["parent"] if par and par[0]["parent"] else "US-FED", loc["state"]]
    city = db.q("SELECT code FROM jurisdictions WHERE parent=? AND lower(name)=lower(?)", (loc["state"], loc.get("city") or ""))
    juris += [c["code"] for c in city]
    rows = db.q(f"""SELECT p.*, j.name AS jname, s.url, s.link_health, s.source_class FROM postings p
                    JOIN jurisdictions j ON j.code=p.jurisdiction JOIN posting_sources s ON s.posting_id=p.id
                    WHERE p.jurisdiction IN ({','.join('?' * len(juris))}) AND COALESCE(p.status,'')!='Discontinued'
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
        r["match"] = bool(r["bucket"] == "Conditional" and r["industry_tags"] and loc["industry"] in r["industry_tags"])
        out.append(r)
    return out


def link_md(r):
    if r["link_health"] in ("Healthy", "Healthy (moved)", "Not checked") and r["url"]:
        return f"[Official link]({r['url']})"
    if r["link_health"] == "Auto-updated, pending QC":
        return "Link pending review"
    return "Official link under review"


def location_picker():
    locs = db.q("SELECT * FROM locations")
    loc = locs[0]
    st.caption(f"📍 {loc['city']} {loc['zip']} · {loc['headcount']} employees · {loc['industry']} — change it under My postings › Business profile")
    return loc


INDUSTRIES = ["Any / not industry-specific", "restaurant", "retail", "healthcare", "construction", "agriculture", "beauty",
              "warehouse", "manufacturing", "office / professional", "other"]
STATES = {"US-CA": "California", "US-VA": "Virginia", "CA-ON": "Ontario"}


def delivery(r):
    reason = (r["why"] or "").lower()
    if "hire" in reason or "termination" in reason or r["item_type"] in ("pamphlet", "form"):
        return "Give or email to employees"
    if r["bucket"] == "Conditional" and not r["match"]:
        return "Applies only if"
    return "Post at the workplace"


def posting_card(r, loc, done):
    v = db.current_version(r["id"])
    stale = r["id"] in done and done[r["id"]]["version_id"] != r["version_id"]
    with st.container(border=True):
        c1, c2 = st.columns([4, 1.4])
        tags = pill(r["jname"], NAVY if r["jurisdiction"].endswith("FED") else BLUE)
        if r["match"]:
            tags += pill("Matches your industry", GREEN)
        if r["pending"]:
            tags += pill("Update coming — pending review", GOLD)
        if stale:
            tags += pill("New version — replace your copy", RED)
        c1.markdown(f"{tags}<br><b style='font-size:1.05rem'>{r['name']}</b>"
                    + (f"<br><span class='muted'>{r['why']}</span>" if r["why"] else ""), unsafe_allow_html=True)
        ag = db.q("SELECT name FROM agencies WHERE id=?", (r["agency_id"],))
        c1.markdown(f"<span class='muted'>Agency: {ag[0]['name'] if ag else '—'} · Revision: {r['revision_date'] or 'unknown'} "
                    f"({r['revision_basis'] or 'unknown'}) · Effective: {(v or {}).get('effective_date') or '—'} · "
                    f"Statute: {r['statute'] or 'not recorded yet'}</span>", unsafe_allow_html=True)
        ok = r["link_health"] in ("Healthy", "Healthy (moved)", "Not checked") and r["url"]
        if ok:
            c2.link_button("📄 Open / print", r["url"], width="stretch")
        else:
            c2.caption("Official link under review")
        if v and v.get("file_path") and os.path.exists(v["file_path"]) and not r["jurisdiction"].startswith("CA-"):
            with open(v["file_path"], "rb") as f:
                c2.download_button("⬇ Download", f.read(), file_name=os.path.basename(v["file_path"]),
                                   key=f"dl{r['id']}", width="stretch")
        is_done = r["id"] in done and not stale
        val = c2.checkbox("Done", value=is_done, key=f"ck{loc['id']}_{r['id']}")
        if val and not is_done:
            db.x("DELETE FROM checklist_items WHERE location_id=? AND posting_id=?", (loc["id"], r["id"]))
            db.x("INSERT INTO checklist_items(location_id,posting_id,version_id,displayed,date,confirmed_by) VALUES(?,?,?,?,?,?)",
                 (loc["id"], r["id"], r["version_id"], 1, db.now()[:10], "HR"))
            st.rerun()


def page_my_postings():
    banner("My Compliance Postings", "What your business must post, hand out and keep current — with official links and effective dates")
    locs = db.q("SELECT * FROM locations")
    loc = locs[0]
    with st.expander("🏢 Business profile", expanded=False):
        with st.form("profile"):
            a, b, c = st.columns(3)
            state = a.selectbox("State / province", list(STATES), index=list(STATES).index(loc["state"]) if loc["state"] in STATES else 0,
                                format_func=lambda k: STATES[k])
            city = b.text_input("City", loc["city"])
            zp = c.text_input("ZIP / postal code", loc["zip"])
            d, e, f = st.columns(3)
            ind = d.selectbox("Industry", INDUSTRIES, index=INDUSTRIES.index(loc["industry"]) if loc["industry"] in INDUSTRIES else 0)
            hc = e.number_input("Employees", 1, 100000, int(loc["headcount"]))
            rem = f.checkbox("Some employees work remotely", bool(loc["remote_workers"]))
            if st.form_submit_button("Update my requirements", type="primary"):
                db.x("UPDATE locations SET state=?, city=?, address=?, zip=?, industry=?, headcount=?, remote_workers=? WHERE id=?",
                     (state, city, city, zp, ind, int(hc), int(rem), loc["id"]))
                st.rerun()
    reqs = requirements(loc)
    for r in reqs:
        r["delivery"] = delivery(r)
    done = {c["posting_id"]: c for c in db.q("SELECT * FROM checklist_items WHERE location_id=?", (loc["id"],))}
    post = [r for r in reqs if r["delivery"] == "Post at the workplace"]
    give = [r for r in reqs if r["delivery"] == "Give or email to employees"]
    cond = [r for r in reqs if r["delivery"] == "Applies only if"]
    need = post + give
    finished = sum(1 for r in need if r["id"] in done and done[r["id"]]["version_id"] == r["version_id"])
    kpis([(f"{loc['city']} · {loc['zip']}", f"{loc['headcount']} staff", BLUE),
          ("To post", len(post), NAVY), ("To hand out", len(give), BLUE),
          ("Completed", f"{finished}/{len(need)}", GREEN),
          ("Updates pending", sum(r["pending"] for r in reqs), GOLD)])
    st.write("")
    st.progress(finished / len(need) if need else 0.0, text=f"Compliance checklist: {finished} of {len(need)} done")
    if loc["remote_workers"]:
        st.info("You have remote employees: share these postings electronically using your **E-poster** page.")
    t1, t2, t3 = st.tabs([f"🖨️ Post at the workplace ({len(post)})", f"✉️ Give or email to employees ({len(give)})",
                          f"❔ Applies only if… ({len(cond)})"])
    order = lambda r: (not r["match"], r["jurisdiction"].endswith("FED"), r["name"])
    with t1:
        for r in sorted(post, key=order):
            posting_card(r, loc, done)
    with t2:
        for r in sorted(give, key=order):
            posting_card(r, loc, done)
    with t3:
        st.caption("These apply only to certain employers. Check the condition under each title.")
        for r in sorted(cond, key=order):
            posting_card(r, loc, done)
    csv = pd.DataFrame([{"Posting": r["name"], "Jurisdiction": r["jname"], "What to do": r["delivery"],
                         "Condition": r["why"], "Revision date": r["revision_date"], "Date basis": r["revision_basis"],
                         "Official link": r["url"], "Done": "yes" if r["id"] in done else "no"} for r in reqs]).to_csv(index=False)
    st.download_button("⬇ Download my checklist (CSV)", csv, file_name=f"posting-checklist-{loc['zip']}.csv")
    disclaimer()


def page_ask():
    banner("Ask a Compliance Question", "Answers from approved records first; live official sources only when needed")
    loc = location_picker()
    reqs = requirements(loc)
    with st.container(border=True):
        qn = st.text_area("Your question", "Do I need to post a minimum wage notice at my Aliso Viejo restaurant, "
                                           "and which version is current?", height=80)
        go = st.button("Ask", type="primary")
    if go:
        with st.spinner("Checking approved records…"):
            st.session_state.last_answer = agents.answer(qn, loc, [r for r in reqs if r["version_id"]])
    ans = st.session_state.get("last_answer")
    if ans:
        with st.container(border=True):
            if ans["mode"] == "approved records":
                st.markdown(pill("From approved records", GREEN), unsafe_allow_html=True)
            else:
                st.markdown(pill("From live official sources, not yet reviewed", GOLD), unsafe_allow_html=True)
            st.markdown(ans["answer"])
        with st.container(border=True):
            st.markdown("**Citations**")
            for c in ans["cited"]:
                if "jname" in c:
                    st.markdown(f"- {c['jname']} · **{c['name']}** · statute: {c['statute'] or 'not recorded'} · v{c['version_number']} · "
                                f"revision {c['revision_date']} ({c['revision_basis']}) · {c['url']}")
                else:
                    st.markdown(f"- {c['name']} {c['url']}")
    disclaimer()


def page_feed():
    banner("Changes Feed", "Posting updates that affect your jurisdictions")
    loc = location_picker()
    h = history_df()
    h = h[h.jurisdiction.isin(["US-FED", "CA-FED", loc["state"]])] if not h.empty else h
    if h.empty:
        st.info("No changes yet.")
        return
    c1, c2 = st.columns(2)
    with c1, st.container(border=True):
        y = h.groupby(["year", "Type"]).size().reset_index(name="Updates")
        fig = px.bar(y, x="year", y="Updates", color="Type", title="Updates per year",
                     color_discrete_map={"Mandatory (M)": NAVY, "Non-mandatory": "#73b3e7"})
        fig.update_layout(**PLOT, legend_title=None, xaxis=dict(dtick=1))
        st.plotly_chart(fig, width="stretch")
    with c2, st.container(border=True):
        t = h.groupby("Type").size().reset_index(name="n")
        fig = px.pie(t, names="Type", values="n", hole=.55, title="Mandatory vs non-mandatory",
                     color="Type", color_discrete_map={"Mandatory (M)": NAVY, "Non-mandatory": "#73b3e7"})
        fig.update_layout(**PLOT)
        st.plotly_chart(fig, width="stretch")
    for _, r in h.sort_values("date", ascending=False).head(15).iterrows():
        with st.container(border=True):
            tag = pill("M", NAVY) if r["update_type"] == "M" else pill("Non", GRAY)
            st.markdown(f"{tag} **{r['posting']}** · {r['Jurisdiction']} · <span class='muted'>{str(r['date'])[:10]}</span>"
                        f"<br><span class='muted'>{r['summary'] or ''}</span>", unsafe_allow_html=True)
    disclaimer()


def page_eposter():
    banner("E-Poster Page", "Shareable list of current postings for remote employees")
    loc = location_picker()
    for r in [x for x in requirements(loc) if x["bucket"] == "Required"]:
        with st.container(border=True):
            st.markdown(f"**{r['name']}** · {r['jname']} · {link_md(r)}")
    disclaimer()


US_STATES = {"AL": "Alabama", "AK": "Alaska", "AZ": "Arizona", "AR": "Arkansas", "CA": "California", "CO": "Colorado",
             "CT": "Connecticut", "DE": "Delaware", "DC": "District of Columbia", "FL": "Florida", "GA": "Georgia", "HI": "Hawaii",
             "ID": "Idaho", "IL": "Illinois", "IN": "Indiana", "IA": "Iowa", "KS": "Kansas", "KY": "Kentucky", "LA": "Louisiana",
             "ME": "Maine", "MD": "Maryland", "MA": "Massachusetts", "MI": "Michigan", "MN": "Minnesota", "MS": "Mississippi",
             "MO": "Missouri", "MT": "Montana", "NE": "Nebraska", "NV": "Nevada", "NH": "New Hampshire", "NJ": "New Jersey",
             "NM": "New Mexico", "NY": "New York", "NC": "North Carolina", "ND": "North Dakota", "OH": "Ohio", "OK": "Oklahoma",
             "OR": "Oregon", "PA": "Pennsylvania", "RI": "Rhode Island", "SC": "South Carolina", "SD": "South Dakota",
             "TN": "Tennessee", "TX": "Texas", "UT": "Utah", "VT": "Vermont", "VA": "Virginia", "WA": "Washington",
             "WV": "West Virginia", "WI": "Wisconsin", "WY": "Wyoming"}
STATE_CENTER = {"AL": (32.8, -86.8), "AK": (64.0, -150.0), "AZ": (34.3, -111.7), "AR": (34.9, -92.4), "CA": (37.2, -119.5),
    "CO": (39.0, -105.5), "CT": (41.6, -72.7), "DE": (39.0, -75.5), "DC": (38.9, -77.0), "FL": (28.6, -82.4), "GA": (32.7, -83.4),
    "HI": (20.8, -156.3), "ID": (44.4, -114.6), "IL": (40.0, -89.2), "IN": (39.9, -86.3), "IA": (42.1, -93.5), "KS": (38.5, -98.4),
    "KY": (37.5, -85.3), "LA": (31.1, -92.0), "ME": (45.4, -69.2), "MD": (39.0, -76.8), "MA": (42.3, -71.8), "MI": (44.3, -85.4),
    "MN": (46.3, -94.3), "MS": (32.7, -89.7), "MO": (38.4, -92.5), "MT": (47.0, -109.6), "NE": (41.5, -99.8), "NV": (39.3, -116.6),
    "NH": (43.7, -71.6), "NJ": (40.2, -74.7), "NM": (34.4, -106.1), "NY": (42.9, -75.5), "NC": (35.6, -79.4), "ND": (47.5, -100.5),
    "OH": (40.3, -82.8), "OK": (35.6, -97.5), "OR": (43.9, -120.6), "PA": (40.9, -77.8), "RI": (41.7, -71.5), "SC": (33.9, -80.9),
    "SD": (44.4, -100.2), "TN": (35.9, -86.4), "TX": (31.5, -99.3), "UT": (39.3, -111.7), "VT": (44.1, -72.7), "VA": (37.5, -78.8),
    "WA": (47.4, -120.5), "WV": (38.6, -80.6), "WI": (44.6, -89.9), "WY": (43.0, -107.6)}
LEVEL_ORDER = {"federal": 0, "state": 1, "province": 1, "county": 2, "city": 3}


def state_counts():
    rows = db.q("""SELECT j.code, count(p.id) n FROM jurisdictions j LEFT JOIN postings p ON p.jurisdiction=j.code
                   OR p.jurisdiction IN (SELECT code FROM jurisdictions c WHERE c.parent=j.code)
                   WHERE j.level IN ('state','province') GROUP BY j.code""")
    return {r["code"]: r["n"] for r in rows}


def by_agency(reqs, compact_key):
    groups = {}
    for r in reqs:
        groups.setdefault(r["agency_id"], []).append(r)
    ags = {a["id"]: a for a in db.q("SELECT a.*, j.level FROM agencies a LEFT JOIN jurisdictions j ON j.code=a.jurisdiction")}
    order = sorted(groups, key=lambda a: (LEVEL_ORDER.get((ags.get(a) or {}).get("level"), 4), -len(groups[a])))
    last = None
    for i, aid in enumerate(order):
        ag = ags.get(aid) or {"name": "Agency not recorded", "main_url": None, "level": "", "contact": None}
        items = groups[aid]
        lvl = {"federal": "Federal", "state": "State", "province": "Province", "city": "City", "county": "County"}.get(ag.get("level"), "")
        jn = ALLJ.get(items[0]["jurisdiction"]) or items[0].get("jname", "")
        head = {"federal": "Federal agencies", "state": f"{jn} agencies", "province": f"{jn} agencies"}.get(ag.get("level"), "Local (city / county)")
        if head != last:
            st.markdown(f"#### {head}")
            last = head
        req_n = sum(1 for x in items if x["bucket"] == "Required")
        noun = "posting" if len(items) == 1 else "postings"
        with st.expander(f"🏛️ {ag['name']}  ·  {len(items)} {noun}  ·  {req_n} required", expanded=False):
            a, b = st.columns([3, 1])
            a.markdown(f"<span class='muted'>Contact: {ag.get('contact') or 'not on file'}</span>", unsafe_allow_html=True)
            if ag.get("main_url"):
                b.link_button("Agency website ↗", ag["main_url"], width="stretch")
            for r in sorted(items, key=lambda x: (x["bucket"] != "Required", not x["match"], x["name"])):
                c1, c2 = st.columns([5, 1])
                color = NAVY if r["bucket"] == "Required" else (GREEN if r["match"] else GRAY)
                c1.markdown(pill(r["bucket"], color) + (pill("Your industry", GREEN) if r["match"] else "") +
                            (pill("Update pending", GOLD) if r["pending"] else "") +
                            f" **{r['name']}**  \n<span class='muted'>Revision {r['revision_date'] or 'unknown'} "
                            f"({r['revision_basis'] or 'unknown'})" + (f" · {r['why']}" if r["why"] else "") + "</span>",
                            unsafe_allow_html=True)
                ok = r["link_health"] in ("Healthy", "Healthy (moved)", "Not checked") and r["url"]
                if ok:
                    c2.link_button("Open ↗", r["url"], width="stretch")
                else:
                    c2.caption("Link under review")


def page_find():
    banner("Find Your Required Postings", "Choose your state and city to see every labor law posting you need, grouped by issuing agency")
    counts = state_counts()
    st.session_state.setdefault("pick", "US-CA")
    st.session_state.setdefault("map_v", 0)          # bumped only to clear a stale map selection
    left, right = st.columns([3, 2])
    with left, st.container(border=True):
        import plotly.graph_objects as go
        TILES = {"AK": (0, 0), "ME": (0, 10), "VT": (1, 9), "NH": (1, 10),
                 "WA": (2, 0), "ID": (2, 1), "MT": (2, 2), "ND": (2, 3), "MN": (2, 4), "IL": (2, 5), "WI": (2, 6), "MI": (2, 7), "NY": (2, 8), "RI": (2, 9), "MA": (2, 10),
                 "OR": (3, 0), "NV": (3, 1), "WY": (3, 2), "SD": (3, 3), "IA": (3, 4), "IN": (3, 5), "OH": (3, 6), "PA": (3, 7), "NJ": (3, 8), "CT": (3, 9),
                 "CA": (4, 0), "UT": (4, 1), "CO": (4, 2), "NE": (4, 3), "MO": (4, 4), "KY": (4, 5), "WV": (4, 6), "VA": (4, 7), "MD": (4, 8), "DE": (4, 9),
                 "AZ": (5, 1), "NM": (5, 2), "KS": (5, 3), "AR": (5, 4), "TN": (5, 5), "NC": (5, 6), "SC": (5, 7), "DC": (5, 8),
                 "OK": (6, 3), "LA": (6, 4), "MS": (6, 5), "AL": (6, 6), "GA": (6, 7), "HI": (7, 0), "TX": (7, 3), "FL": (7, 8)}
        sel = st.session_state.pick[3:] if st.session_state.pick.startswith("US-") else ""
        codes = list(TILES)
        colors = [GOLD if c == sel else (BLUE if counts.get("US-" + c) else "#dfe1e2") for c in codes]
        tcolor = ["white" if counts.get("US-" + c) and c != sel else NAVY for c in codes]
        fig = go.Figure(go.Scatter(
            x=[TILES[c][1] for c in codes], y=[-TILES[c][0] for c in codes], mode="markers+text", text=codes, customdata=codes,
            marker=dict(symbol="square", size=36, color=colors, line=dict(color="white", width=2)),
            textfont=dict(color=tcolor, size=12, family="Source Sans Pro, Segoe UI, sans-serif"),
            hovertext=[f"{US_STATES[c]} · {counts.get('US-' + c, 0)} postings" + ("" if counts.get("US-" + c) else " (coming soon)") for c in codes],
            hoverinfo="text"))
        fig.update_layout(**{**PLOT, "margin": dict(l=0, r=0, t=0, b=0)}, height=330, showlegend=False, dragmode=False,
                          xaxis=dict(visible=False, range=[-0.7, 10.7]), yaxis=dict(visible=False, range=[-7.7, 0.7]),
                          plot_bgcolor="white")
        # Keep the chart's key stable across picks. Changing it on every pick re-mounted the chart during the
        # rerun, which could swallow the next click.
        ev = st.plotly_chart(fig, width="stretch", on_select="rerun", selection_mode="points",
                             key=f"usmap_{st.session_state.map_v}", config={"displayModeBar": False})
        try:
            pts = ev.selection.points if ev else []
        except Exception:
            pts = []
        hit = None
        pos = {(v[1], -v[0]): k for k, v in TILES.items()}
        for p in pts:
            if p.get("x") is not None and p.get("y") is not None:
                hit = pos.get((int(round(p["x"])), int(round(p["y"]))))
            if hit:
                break
        new_pick = ui_helpers.map_pick(hit, st.session_state.pick, st.session_state.get("map_hit"), US_STATES)
        st.session_state.map_hit = hit
        if new_pick:
            st.session_state.pick = new_pick
            st.rerun()
        st.markdown(pill("Covered", BLUE) + pill("Selected", "#c99400") + "<span class='pill' style='background:#dfe1e2;color:#3d4551'>Coming soon</span>",
                    unsafe_allow_html=True)
        st.caption("Click a state, or pick one on the right. 🇨🇦 Canada: Ontario is in the list too.")
    with right, st.container(border=True):
        opts = ["US-" + c for c in US_STATES] + ["CA-ON"]
        label = lambda c: "🇨🇦 Ontario (Canada)" if c == "CA-ON" else US_STATES[c[3:]] + ("" if counts.get(c) else " — coming soon")
        if st.session_state.get("pick_box") != st.session_state.pick:
            st.session_state.pick_box = st.session_state.pick
        pick = st.selectbox("State / province", opts, format_func=label, key="pick_box")
        if pick != st.session_state.pick:
            st.session_state.pick = pick
            st.session_state.map_v += 1      # clear the old map selection so it can't pull the pick back
            st.session_state.map_hit = None
            st.rerun()
        cities = [r["name"] for r in db.q("SELECT name FROM jurisdictions WHERE parent=? AND level IN ('city','county') ORDER BY name", (pick,))]
        city = st.selectbox("City / county", ["No local ordinance on file (statewide only)"] + cities,
                            help="Only cities and counties with their own posting ordinances are listed.")
        a, b = st.columns(2)
        ind = a.selectbox("Industry", INDUSTRIES)
        hc = b.number_input("Employees", 1, 100000, 15)
        if st.button("💾 Save as my business location", width="stretch", type="primary"):
            loc0 = db.q("SELECT * FROM locations")[0]
            db.x("UPDATE locations SET state=?, city=?, address=?, industry=?, headcount=? WHERE id=?",
                 (pick, "" if city.startswith("No local") else city, "" if city.startswith("No local") else city, ind, int(hc), loc0["id"]))
            st.toast("Saved. Open My postings for your checklist.")
    covered = bool(counts.get(pick))
    loc = {"state": pick if covered else "US-FED", "city": "" if city.startswith("No local") else city,
           "industry": ind, "headcount": int(hc)}
    reqs = requirements(loc)
    if not covered:
        sname = label(pick).replace(" — coming soon", "")
        with st.container(border=True):
            st.markdown(f"**{sname} state postings aren't in our reviewed database yet.** Federal postings below apply to every U.S. employer.")
            key = f"disc_{pick}"
            if st.button(f"🔎 Find {sname}'s official poster page (live, Tavily)", key=f"b{key}"):
                with st.spinner(f"Searching official {sname} government sites…"):
                    st.session_state[key] = agents.discover_state(sname)
            if st.session_state.get(key) is not None:
                res = st.session_state[key]
                st.markdown(pill("Live results · not yet reviewed", GOLD) + "<span class='muted'>Official government (.gov) sites only</span>",
                            unsafe_allow_html=True)
                if not res:
                    st.caption("No official government page found. Our research team will add this state.")
                for r in res:
                    c1, c2 = st.columns([5, 1])
                    c1.markdown(f"**{r['title']}**  \n<span class='muted'>{r['domain']} · {r['snippet']}</span>", unsafe_allow_html=True)
                    c2.link_button("Open ↗", r["url"], width="stretch")
    lv = lambda r: "federal" if r["jurisdiction"].endswith("FED") else ("state" if r["jurisdiction"] in ("US-CA", "US-VA", "CA-ON") else "local")
    kpis([("Federal", sum(lv(r) == "federal" for r in reqs), NAVY), ("State / province", sum(lv(r) == "state" for r in reqs), BLUE),
          ("City / county", sum(lv(r) == "local" for r in reqs), GREEN),
          ("Required for you", sum(r["bucket"] == "Required" for r in reqs), GOLD),
          ("Agencies", len({r["agency_id"] for r in reqs}), GRAY)])
    st.write("")
    st.markdown("### Postings by issuing agency")
    by_agency(reqs, "find")
    disclaimer()


# ================================================================== NAV
sidebar()
nav = st.navigation({
    "For employers": [st.Page(page_find, title="Find my postings", icon="🗺️", url_path="find", default=os.getenv("LLPI_PAGE") in (None, "find")),
                      st.Page(page_my_postings, title="My checklist", icon="✅", url_path="postings", default=os.getenv("LLPI_PAGE") == "postings"),
                      st.Page(page_viewer, title="Poster library", icon="🖼️", url_path="viewer", default=os.getenv("LLPI_PAGE") == "viewer"),
                      st.Page(page_ask, title="Ask a question", icon="💬", url_path="ask", default=os.getenv("LLPI_PAGE") == "ask"),
                      st.Page(page_feed, title="What's changing", icon="📰", url_path="feed", default=os.getenv("LLPI_PAGE") == "feed"),
                      st.Page(page_eposter, title="E-poster (remote staff)", icon="📱", url_path="eposter", default=os.getenv("LLPI_PAGE") == "eposter")],
    "Compliance team (admin)": [st.Page(page_overview, title="Intelligence overview", icon="📊", url_path="overview", default=os.getenv("LLPI_PAGE") == "overview"),
                      st.Page(page_health, title="Link health", icon="🩺", url_path="health", default=os.getenv("LLPI_PAGE") == "health"),
                      st.Page(page_recovery, title="Link recovery", icon="🛠️", url_path="recovery", default=os.getenv("LLPI_PAGE") == "recovery"),
                      st.Page(page_actions, title="Action queue", icon="📥", url_path="actions", default=os.getenv("LLPI_PAGE") == "actions"),
                      st.Page(page_changes, title="Change review", icon="🔍", url_path="changes", default=os.getenv("LLPI_PAGE") == "changes"),
                      st.Page(page_rules, title="Rules", icon="📐", url_path="rules", default=os.getenv("LLPI_PAGE") == "rules"),
                      st.Page(page_log, title="Agent log", icon="🧾", url_path="log", default=os.getenv("LLPI_PAGE") == "log")],
})
nav.run()
