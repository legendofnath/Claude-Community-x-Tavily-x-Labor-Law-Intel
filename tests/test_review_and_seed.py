"""Tests for discontinued postings, the audit trail, city classification and the UI helpers."""
import io

import db
import seed
import ui_helpers


# ------------------------------------------------------------ bug 5: discontinued posters
def test_covid_spsl_poster_is_discontinued():
    assert seed.is_discontinued("2022 COVID-19 Supplemental Paid Sick Leave", [])
    assert seed.is_discontinued("Some notice", ["Expired 12/31/2022"])
    assert not seed.is_discontinued("Minimum Wage", ["Updated yearly"])


def test_approving_a_discontinued_change_retires_the_posting(tmpdb):
    vid = db.x("INSERT INTO versions(posting_id,version_number,url,approval) VALUES(?,1,'https://www.dir.ca.gov/x.pdf','pending')",
               (tmpdb.posting_id,))
    cid = db.x("INSERT INTO changes(version_id,change_type,review_status) VALUES(?,'discontinued','Pending QC')", (vid,))
    c = dict(id=cid, version_id=vid, posting_id=tmpdb.posting_id, url="https://www.dir.ca.gov/x.pdf",
             name="Minimum Wage", jurisdiction="US-CA", change_type="discontinued")

    db.approve_change(c, "Nathan", "law expired")

    assert db.q("SELECT status FROM postings WHERE id=?", (tmpdb.posting_id,))[0]["status"] == "Discontinued"
    actions = [r["action"] for r in db.q("SELECT action FROM agent_log WHERE tool='Human'")]
    assert actions == ["QC approve change", "mark discontinued"]


def test_ordinary_approval_keeps_posting_active(tmpdb):
    vid = db.x("INSERT INTO versions(posting_id,version_number,url,approval) VALUES(?,1,'u','pending')", (tmpdb.posting_id,))
    cid = db.x("INSERT INTO changes(version_id,change_type,review_status) VALUES(?,'amended content','Pending QC')", (vid,))
    db.approve_change(dict(id=cid, version_id=vid, posting_id=tmpdb.posting_id, url="u", name="Minimum Wage",
                           jurisdiction="US-CA", change_type="amended content"), "Nathan")
    assert db.q("SELECT status FROM postings WHERE id=?", (tmpdb.posting_id,))[0]["status"] == "Working"


# ------------------------------------------------------------ bug 6: audit trail
def test_log_human_records_reviewer_and_note(tmpdb):
    db.log_human("reject rule", "Minimum Wage", "US-CA", "Nathan", "wrong threshold")
    row = db.q("SELECT * FROM agent_log")[0]
    assert (row["tool"], row["action"], row["result"]) == ("Human", "reject rule", "Nathan: wrong threshold")


# ------------------------------------------------------------ bug 8: city postings all Required
def test_city_postings_get_conditional_when_name_says_so():
    assert seed.city_requirement("Hotel Worker Minimum Wage", "Los Angeles")[0] == "conditional"
    req, reason, tag = seed.city_requirement("Fair Work Week Notice", "Los Angeles")
    assert (req, tag) == ("conditional", "retail")
    assert "Los Angeles" in reason
    assert seed.city_requirement("Minimum Wage", "Los Angeles")[0] == "required"


# ------------------------------------------------------------ bug 7: map click
def test_map_pick_ignores_stale_selection():
    states = {"CA": "California", "VA": "Virginia"}
    assert ui_helpers.map_pick("VA", "US-CA", None, states) == "US-VA"
    assert ui_helpers.map_pick("VA", "US-VA", "VA", states) is None      # same selection on rerun
    assert ui_helpers.map_pick("CA", "US-VA", "VA", states) == "US-CA"
    assert ui_helpers.map_pick(None, "US-CA", "VA", states) is None
    assert ui_helpers.map_pick("ZZ", "US-CA", None, states) is None


# ------------------------------------------------------------ bug 4: blank poster preview
def test_first_page_png_renders_a_pdf():
    from pypdf import PdfWriter
    w = PdfWriter()
    w.add_blank_page(width=200, height=200)
    buf = io.BytesIO()
    w.write(buf)
    png = ui_helpers.first_page_png(buf.getvalue())
    assert png and png.startswith(b"\x89PNG")


def test_first_page_png_skips_non_pdf():
    assert ui_helpers.first_page_png(b"<html></html>") is None
    assert ui_helpers.first_page_png(b"") is None
