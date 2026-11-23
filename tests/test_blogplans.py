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



def test_excel_template_matches_the_marketing_agent_import():
    from io import BytesIO
    from openpyxl import load_workbook
    from seo_connect.blogskill import EXCEL_COLUMN_NAMES, EXCEL_SHEET, GUIDE_SHEET, excel_template
    topics = [dict(topic("BOFU", "First IVF consultation in Kolkata", "first ivf consultation"), local_title="প্রথম আইভিএফ পরামর্শ"),
              topic("TOFU", "Early signs of PCOS", "pcos signs")]
    plan = new_plan(project_id="abha-surgy", month="2026-12", place="Kolkata", mix={"TOFU": 50, "MOFU": 0, "BOFU": 50},
                    topics=topics, by="x", searches_used=0, languages=["en", "bn"])
    wb = load_workbook(BytesIO(excel_template(plan, {"brand_name": "Abha Surgy Centre"})))
    assert wb.sheetnames == [EXCEL_SHEET, GUIDE_SHEET]
    rows = list(wb[EXCEL_SHEET].iter_rows(values_only=True))
    # the Marketing Agent's template columns, in its order (content-pack/blog-excel.parser.ts)
    assert list(rows[0]) == ["title", "slug", "query", "location", "meta_title", "meta_description", "h1", "hero_headline",
                             "hero_image_objects", "hero_image_prompt", "intro", "direct_answer", "key_facts",
                             "body_markdown", "faq", "tags", "target_keywords", "references", "agent_purpose",
                             "agent_audience", "agent_next_step", "bengali_summary",
                             "bn_title", "bn_meta_title", "bn_meta_description", "bn_h1", "bn_intro", "bn_direct_answer",
                             "bn_key_facts", "bn_body_markdown", "bn_faq", "bn_tags", "bn_target_keywords"] == EXCEL_COLUMN_NAMES
    assert len(rows) == 3  # one row per blog
    first = next(r for r in rows[1:] if r[0] == "First IVF consultation in Kolkata")
    assert first[3] == "Kolkata" and first[2] == "first ivf consultation"
    # the calendar's Bengali title seeds the Bengali version
    assert first[EXCEL_COLUMN_NAMES.index("bn_title")] == "প্রথম আইভিএফ পরামর্শ"


def test_skill_tells_claude_the_import_format_and_house_rules():
    from seo_connect.blogskill import build_skill
    plan = new_plan(project_id="abha-surgy", month="2026-12", place="Kolkata", mix={"TOFU": 100, "MOFU": 0, "BOFU": 0},
                    topics=[topic("TOFU", "Early signs of PCOS", "pcos signs")], by="x", searches_used=0, languages=["en", "bn"])
    md = build_skill(plan, {"name": "Abha Surgy", "brand_name": "Abha Surgy Centre", "specialist": "fertility doctor"})
    for must in ("Content pack", "`bengali_summary`", "`body_markdown`", "## Quick answer", "## Key facts",
                 "**Medical disclaimer:**", "No em dashes or en dashes", "3 to 5 words", "Q: ...", "200 rows",
                 "Naming any hospital or clinic other than Abha Surgy Centre",
                 # the full Bengali version, not a summary, and the FAQ shown only once
                 "`bn_title`", "`bn_body_markdown`", "`bn_faq`", "The Bengali version", "whole article",
                 "No FAQ section"):
        assert must in md, must
    assert "Content (HTML)" not in md and "—" not in md.split("## Output format")[1]
    # the body is no longer told to carry its own FAQ section
    assert "`## Frequently asked questions`: the same Q and As" not in md


def test_skill_carries_the_marketing_agent_house_rules_and_rotates_angles():
    from seo_connect.blogskill import build_skill
    topics = [topic("MOFU", f"Comparing option {i}", f"option {i}") for i in range(4)]
    plan = new_plan(project_id="abha-surgy", month="2026-12", place="Kolkata", mix={"TOFU": 0, "MOFU": 100, "BOFU": 0},
                    topics=topics, by="x", searches_used=0, languages=["en", "bn"])
    md = build_skill(plan, {"name": "Abha Surgy", "brand_name": "Abha Surgy Centre", "specialty": "IVF and fertility care",
                            "specialist": "fertility specialist"})
    for must in ("House rules", "senior content lead", "One post answers one search", "within the first 80 words",
                 "never H4", "current year is 2026", "Western digits", "IVF, IUI, ICSI, AMH", "50 to 70 characters",
                 "at most 34 characters", "Thin-for-agents check"):
        assert must in md, must
    angles = [line for line in md.splitlines() if line.startswith("- **Writing angle:")]
    assert len(angles) == 4 and len(set(angles)) == 4  # neighbouring MOFU posts get different angles
    assert "Patient experience" not in md and "success rates, what factors move them" not in md  # NMC-unsafe angles left out


def test_skill_uses_the_clinic_facts_and_shows_the_human_voice_examples():
    from seo_connect.blogskill import build_skill
    from seo_connect.projects import CLINIC_FACTS
    plan = new_plan(project_id="abha-surgy", month="2026-12", place="Kolkata", mix={"TOFU": 0, "MOFU": 0, "BOFU": 100},
                    topics=[topic("BOFU", "Your first consultation at Abha Surgy", "first ivf consultation")], by="x",
                    searches_used=0, languages=["en", "bn"])
    project = {"name": "Abha Surgy", "brand_name": "Abha Surgy Centre", "clinic_facts": CLINIC_FACTS["abha-surgy"]}
    md = build_skill(plan, project)
    for must in ("## Clinic facts", "149/4, Biren Roy Road West, Sarsuna", "+91 98310 95626", "Monday to Saturday, 9 AM to 7 PM",
                 "Dr. Konkon Das Mitra", "ডা. রেখা মাইতি", "Reg. No. [SMC/NMR NO.]", "Never praise, rank or promote",
                 "In today's fast-paced world", "Read every paragraph aloud"):
        assert must in md, must
    assert "Dhruv" not in CLINIC_FACTS["abha-surgy"]  # the test doctor record is not a real doctor
    assert "## Clinic facts" not in build_skill(plan, {"name": "X"})  # no facts, no section


def test_skill_adds_slugs_internal_links_reviewer_line_and_a_worked_example():
    from seo_connect.blogskill import REVIEWER_LINE, build_skill, day_slugs
    topics = [topic("TOFU", "What an AMH test shows", "amh test"), topic("MOFU", "How to read your AMH test result", "amh result"),
              topic("BOFU", "Your first IVF consultation at Abha Surgy", "first ivf consultation"),
              topic("BOFU", "Your first IVF consultation at Abha Surgy", "first ivf consultation kolkata")]
    plan = new_plan(project_id="abha-surgy", month="2026-12", place="Kolkata", mix={"TOFU": 25, "MOFU": 25, "BOFU": 50},
                    topics=topics, by="x", searches_used=0, languages=["en", "bn"])
    project = {"name": "Abha Surgy", "brand_name": "Abha Surgy Centre", "website": "https://www.abhasurgy.com",
               "clinic_facts": "Book: https://www.abhasurgy.com/contact/book-consultation)"}
    slugs = day_slugs(plan["items"])
    assert len(set(slugs.values())) == len(plan["items"])  # repeated titles still get distinct slugs
    assert all(len(s) <= 60 and not s.startswith(("your-", "the-", "a-")) for s in slugs.values())
    md = build_skill(plan, project)
    for s in slugs.values():
        assert f"- **Slug:** `{s}`" in md
    tofu = md.split("TOFU: What an AMH test shows")[1].split("#### Day")[0]
    assert "**Link to (internal links):**" in tofu and "https://www.abhasurgy.com/blog/how-to-read-your-amh-test-result" in tofu
    assert "`https://www.abhasurgy.com/contact/book-consultation`" in md  # site pages come from Clinic facts only
    assert REVIEWER_LINE in md and "2 to 4 internal links" in md
    assert "## A finished row" in md and "`bn_faq`** (the same pair in Bengali" in md
    assert "—" not in md.split("## A finished row")[1].split("## Output format")[0]


def test_excel_template_prefills_the_fixed_slugs():
    from io import BytesIO
    from openpyxl import load_workbook
    from seo_connect.blogskill import EXCEL_COLUMN_NAMES, day_slugs, excel_template
    plan = new_plan(project_id="abha-surgy", month="2026-12", place="Kolkata", mix={"TOFU": 100, "MOFU": 0, "BOFU": 0},
                    topics=[topic("TOFU", "The early signs of PCOS", "pcos signs")], by="x", searches_used=0)
    rows = list(load_workbook(BytesIO(excel_template(plan, {}))).active.iter_rows(values_only=True))
    assert rows[1][EXCEL_COLUMN_NAMES.index("slug")] == "early-signs-of-pcos" == next(iter(day_slugs(plan["items"]).values()))


def test_ranking_pages_are_collected_once_and_shown_per_day():
    import asyncio
    from seo_connect.blogskill import build_skill, collect_serp
    from seo_connect.serp import SerpResult

    class FakeSerp:
        calls = []

        async def search(self, query, num=10):
            self.calls.append(query)
            if query == "pcos diet":
                raise RuntimeError("quota")
            return SerpResult(query=query, organic=[{"title": "PCOS signs | Some Hospital", "link": "https://www.example.org/pcos",
                                                     "snippet": "Irregular periods and acne."}],
                              people_also_ask=[{"question": "Can PCOS go away?"}])

    plan = new_plan(project_id="abha-surgy", month="2026-12", place="Kolkata", mix={"TOFU": 100, "MOFU": 0, "BOFU": 0},
                    topics=[topic("TOFU", "Early signs of PCOS", "PCOS signs"), topic("TOFU", "PCOS and food", "pcos diet")],
                    by="x", searches_used=0)
    fake = FakeSerp()
    plan["serp"] = asyncio.run(collect_serp(plan, fake))
    assert sorted(fake.calls) == ["pcos diet", "pcos signs"] and list(plan["serp"]) == ["pcos signs"]  # failure skipped
    md = build_skill(plan, {"name": "Abha Surgy"})
    day1 = md.split("TOFU: Early signs of PCOS")[1].split("#### Day")[0]
    assert "Already ranking" in day1 and "(example.org): Irregular periods and acne." in day1 and "Can PCOS go away?" in day1
    assert "PCOS signs / Some Hospital" in day1  # pipes cleaned so the Markdown stays intact
    assert "Already ranking for the keyword" not in md.split("TOFU: PCOS and food")[1]
    assert "look at the top 5 results" in md  # fallback when a day has no list
