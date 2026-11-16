"""Blog planner: funnel quotas, no repeated topics, saved plans, permissions for the new page."""

from seo_connect.blogplans import (BlogPlanStore, interleave, is_duplicate, new_plan, pick_topics, publish_dates,
                                   quotas, summary)


def topic(funnel, title, kw):
    return {"funnel": funnel, "title": title, "target_keyword": kw, "secondary_keywords": [], "search_intent": "",
            "angle": "", "outline": [], "cta": "", "nmc_class": "A"}


def test_quotas_favour_mofu_and_bofu():
    q = quotas(12, {"TOFU": 15, "MOFU": 35, "BOFU": 50})
    assert sum(q.values()) == 12 and q["BOFU"] > q["MOFU"] > q["TOFU"]
    assert quotas(10, {"TOFU": 0, "MOFU": 50, "BOFU": 50}) == {"TOFU": 0, "MOFU": 5, "BOFU": 5}


def test_duplicates_are_caught_in_other_words():
    assert is_duplicate("What happens at your first IVF consultation", "your first ivf consultation: what happens")
    assert is_duplicate("IVF cost in Kolkata explained", "ivf costs kolkata")
    assert not is_duplicate("What happens at your first IVF consultation", "Documents to bring for IVF treatment")


def test_pick_topics_skips_saved_and_repeated_topics_and_keeps_the_mix():
    existing = ["What happens at your first IVF consultation first ivf consultation"]
    candidates = [
        topic("BOFU", "Your first IVF consultation: what happens", "first ivf consultation"),  # repeats a saved plan
        topic("BOFU", "Documents to bring to your IVF appointment", "ivf documents"),
        topic("BOFU", "How the itemised IVF estimate is shared", "ivf estimate"),
        topic("MOFU", "How to compare IVF centres in Kolkata", "compare ivf centres kolkata"),
        topic("MOFU", "Comparing IVF centres in Kolkata", "ivf centres kolkata compare"),  # repeats the one above
        topic("MOFU", "IVF vs IUI: which to try first", "ivf vs iui"),
        topic("TOFU", "Early signs of PCOS", "pcos signs"),
    ]
    picked = pick_topics(candidates, existing, 5, {"TOFU": 20, "MOFU": 40, "BOFU": 40})
    titles = [t["title"] for t in picked]
    assert "Your first IVF consultation: what happens" not in titles
    assert "Comparing IVF centres in Kolkata" not in titles
    assert [t["funnel"] for t in picked].count("BOFU") == 2 and [t["funnel"] for t in picked].count("MOFU") == 2


def test_plan_dates_spread_and_stages_mixed_through_the_month(tmp_path):
    dates = publish_dates("2026-12", 12)
    assert len(dates) == 12 and dates == sorted(dates) and len(set(dates)) == 12
    topics = [topic("TOFU", f"t{i}", f"t{i}") for i in range(2)] + [topic("MOFU", f"m{i}", f"m{i}") for i in range(4)] \
        + [topic("BOFU", f"b{i}", f"b{i}") for i in range(6)]
    order = [t["funnel"] for t in interleave(topics)]
    assert "BOFU" in order[:3] and "TOFU" in order[:6]  # conversion pieces aren't all pushed to the end
    plan = new_plan(project_id="abha-surgy", month="2026-12", place="Kolkata", mix={"TOFU": 15, "MOFU": 35, "BOFU": 50},
                    topics=topics, by="Dhruv", searches_used=40)
    store = BlogPlanStore(folder=tmp_path)
    store.save(plan)
    again = BlogPlanStore(folder=tmp_path)  # saved to disk, readable later
    assert again.get(plan["id"])["items"][0]["status"] == "planned"
    assert summary(plan)["funnel"] == {"TOFU": 2, "MOFU": 4, "BOFU": 6}
    assert again.list("abha-surgy")[0]["topics"] == 12 and again.list("indira-ivf") == []
    assert len(again.existing_topics("abha-surgy")) == 12


def test_blog_planner_permission_reaches_existing_builtin_roles():
    from seo_connect import rbac
    store = rbac.RbacStore()
    marketer = next(r for r in store.list_roles() if r["type"] == "MARKETER")
    assert {"CAMPAIGNS_BLOGS_VIEW", "CAMPAIGNS_BLOGS_RUN"} <= set(marketer["permissions"])
    assert rbac.required("POST", "/api/blog-plans") == {"CAMPAIGNS_BLOGS_RUN"}
    assert rbac.required("POST", "/api/blog-plans/0123456789ab/items/0123abcd/write") is None  # writing moved to the skill
    assert rbac.required("GET", "/api/blog-plans/0123456789ab/skill") == {"CAMPAIGNS_BLOGS_VIEW"}
    assert rbac.required("DELETE", "/api/blog-plans/0123456789ab") == {"CAMPAIGNS_BLOGS_DELETE"}



def test_thirty_days_get_thirty_distinct_dates():
    dates = publish_dates("2026-12", 30)
    assert len(dates) == 30 and len(set(dates)) == 30 and dates[0] == "2026-12-01"


def test_skill_file_carries_research_calendar_languages_and_nmc_rules():
    from seo_connect.blogskill import build_skill, skill_name
    topics = [dict(topic("BOFU", "What happens at your first IVF consultation in Kolkata", "first ivf consultation kolkata"),
                   local_title="কলকাতায় প্রথম আইভিএফ পরামর্শে কী হয়", outline=["What happens first?", "What should I bring?"]),
              topic("TOFU", "Early signs of PCOS", "pcos signs")]
    research = {"searches": [{"search": "ivf cost in kolkata"}],
                "social": {"run": "ivf kolkata", "open_questions": ["Is IVF painful?"], "pain_points": ["Worried about cost"]},
                "market": {"brief": {"territory_summary": "Kolkata, West Bengal.", "languages": {"primary": "Bengali", "others": [],
                           "script": "Bengali", "tone_notes": "warm"}, "events": [{"date": "2026-12-25", "name": "Christmas",
                           "impact": "high", "content_angle": "Greeting only", "verify": False}], "sensitivities": ["Family privacy"]}}}
    plan = new_plan(project_id="indira-ivf", month="2026-12", place="Kolkata", mix={"TOFU": 15, "MOFU": 35, "BOFU": 50},
                    topics=topics, by="Dhruv", searches_used=1, languages=["en", "bn"], research=research)
    project = {"name": "Indira IVF", "brand_name": "Indira IVF", "website": "https://www.indiraivf.com",
               "specialty": "IVF and fertility care", "specialist": "fertility specialist"}
    md = build_skill(plan, project)
    assert md.startswith("---\nname: indira-ivf-blogs-kolkata-2026-12\ndescription: ")
    assert skill_name(plan, project) == "indira-ivf-blogs-kolkata-2026-12"
    for must in ("কলকাতায় প্রথম আইভিএফ পরামর্শে কী হয়", "Christmas", "Is IVF painful?", "ivf cost in kolkata",
                 "Bengali (বাংলা)", "NMC rules", "Success rates", "Testimonials", "delve", "TOFU · Awareness",
                 "Convert: first consultation, documents, counselling, estimates, how to book.", "Day 1", "Day 2"):
        assert must in md, must
