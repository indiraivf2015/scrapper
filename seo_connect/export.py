"""Excel exports: the content calendar workbook and keyword research in AnswerSocrates' layout."""

from __future__ import annotations

from io import BytesIO
from typing import Any

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.datavalidation import DataValidation

_HEADER_FILL = PatternFill("solid", fgColor="1F2A44")
_HEADER_FONT = Font(bold=True, color="FFFFFF")

KEYWORD_COLUMNS = [("keyword", "Keyword", 48), ("group", "Group", 14), ("modifier", "Modifier", 18),
                   ("position", "Autocomplete rank", 18), ("intent", "Intent", 14), ("funnel", "Funnel stage", 14),
                   ("label", "Keyword label", 12), ("source", "Source", 10)]
# Column layout of an AnswerSocrates "Keywords" export, so files can be merged or compared.
AS_COLUMNS = [("type", "Type", 14), ("modifier", "Modifier", 16), ("question", "Question", 60),
              ("label", "Keyword Label", 14), ("volume", "Search Volume", 14), ("cpc", "CPC", 8)]
_AS_TYPES = {"alphabetical": "letters", "past": "in the past"}


def _as_modifier(group: str, modifier: str) -> str:
    if group == "alphabetical" or not modifier:
        return modifier
    return modifier[:1].upper() + modifier[1:]


def answersocrates_rows(results: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Rows in AnswerSocrates' order: Google groups first, then YouTube, then People Also Ask."""
    rows: list[dict[str, Any]] = []
    paa: list[dict[str, Any]] = []
    for result in sorted(results, key=lambda r: r.get("source") == "youtube"):
        youtube = result.get("source") == "youtube"
        for k in result.get("keywords", []):
            group = k.get("group", "")
            rows.append({"type": "youtube" if youtube else _AS_TYPES.get(group, group),
                         "modifier": _as_modifier(group, k.get("modifier", "")), "question": k.get("keyword"),
                         "label": k.get("label") or "TOFU", "volume": None, "cpc": None})
        paa += [{"type": "paa", "modifier": "paa", "question": q.get("question"), "label": "TOFU",
                 "volume": None, "cpc": None} for q in result.get("people_also_ask", [])]
        # AI-assistant questions are estimated by Claude, never measured: the Type says so.
        paa += [{"type": "ai assistants (estimated)", "modifier": q.get("stage", ""), "question": q.get("question"),
                 "label": q.get("label") or "TOFU", "volume": None, "cpc": None}
                for q in (result.get("ai_questions") or {}).get("questions", [])]
    return rows + paa


def keywords_to_answersocrates_xlsx(results: list[dict[str, Any]]) -> bytes:
    wb = Workbook()
    wb.remove(wb.active)
    _sheet(wb, "Keywords", AS_COLUMNS, answersocrates_rows(results))
    out = BytesIO()
    wb.save(out)
    return out.getvalue()


def _safe(value: Any) -> Any:
    """Plain text only: a keyword like '=cmd|...' must never become a live formula."""
    if isinstance(value, list):
        value = " ".join(map(str, value))
    return value


def _sheet(wb: Workbook, title: str, columns: list[tuple[str, str, int]], rows: list[dict[str, Any]]):
    ws = wb.create_sheet(title[:31])
    ws.append([header for _, header, _ in columns])
    for i, (_, _, width) in enumerate(columns, start=1):
        ws.column_dimensions[get_column_letter(i)].width = width
        cell = ws.cell(row=1, column=i)
        cell.fill, cell.font = _HEADER_FILL, _HEADER_FONT
    for row in rows:
        ws.append([None] * len(columns))
        r = ws.max_row
        for c, (key, _, _) in enumerate(columns, start=1):
            cell = ws.cell(row=r, column=c)
            cell.value = _safe(row.get(key))
            if isinstance(cell.value, str):
                cell.data_type = "s"  # force text even if it starts with '='
            cell.alignment = Alignment(vertical="top", wrap_text=key in {"title", "hashtags"})
    ws.freeze_panes = "A2"
    ws.auto_filter.ref = ws.dimensions
    return ws


# ---------------------------------------------------------------- content calendar workbook
# Same layout as the hand-made "Content Calendar" workbooks the team uses: Read Me, Calendar, Month View,
# Summary and Search Insights, with live formulas for Day, Week, the month grid and the counts.

_NAVY = "1F3A5F"
_CAL_HEADER_FILL = PatternFill("solid", fgColor=_NAVY)
_CAL_HEADER_FONT = Font(bold=True, color="FFFFFF", size=10)
_TITLE_FONT = Font(bold=True, size=14, color=_NAVY)
_NOTE_FONT = Font(size=9, color="555555")
_BODY_FONT = Font(size=10)
_BOLD_FONT = Font(bold=True, size=10)
_TOP_WRAP = Alignment(vertical="top", wrap_text=True)

STATUSES = ["Not started", "Scripted", "Shot / Written", "Edited", "NMC & medical approved", "Published"]
# (key, header, width); the letters matter: the formulas below refer to A (date), D (channel), F (pillar),
# G (title), R (status) and S (key).
CALENDAR_COLUMNS = [
    ("date", "Date", 11), ("day", "Day", 10), ("week", "Week", 8), ("channel_label", "Channel", 15),
    ("format", "Format", 17), ("pillar", "Pillar", 15), ("title", "Post title", 34),
    ("searches", "Target searches (Answer Socrates)", 30), ("hook", "Hook / Intro", 36),
    ("script", "Script / Outline", 72), ("on_screen", "On-screen text / Thumbnail / SEO title", 36),
    ("caption", "Caption / Description / Meta", 44), ("hashtags", "Hashtags / Tags / Keywords", 30),
    ("cta", "CTA", 30), ("language", "Language", 16), ("notes", "Production & review notes", 32),
    ("owner", "Owner", 14), ("status", "Status", 18), ("key", "Key", 18),
]
_SHORT = {"Instagram": "IG", "YouTube": "YT", "Website blog": "Blog", "Facebook": "FB",
          "Google Business Profile": "GBP"}


def funnel_code(funnel: Any) -> str:
    """TOFU / MOFU / BOFU from a funnel value (awareness, consideration, decision)."""
    f = str(funnel or "").lower()
    if f.startswith(("decision", "purchase", "conversion", "bottom", "bofu", "action", "retention")):
        return "BOFU"
    if f.startswith(("consideration", "evaluation", "middle", "mofu", "interest")):
        return "MOFU"
    return "TOFU"


def _pillar(item: dict[str, Any]) -> str:
    topic = str(item.get("pillar") or item.get("topic") or "other").strip() or "other"
    return topic[:1].upper() + topic[1:]


def _text(value: Any, sep: str = " ") -> str:
    if isinstance(value, list):
        return sep.join(str(v) for v in value if v)
    return "" if value is None else str(value)


def calendar_row(item: dict[str, Any]) -> dict[str, Any]:
    """One Calendar row: the card's plan fields plus its brief's hook, script and copy when one was generated."""
    c = (item.get("brief") or {}).get("content") or {}
    cr = c.get("creative") or {}
    beats = c.get("script") or []
    hooks = c.get("hook_options") or []
    hook = hooks[0] if hooks else ""
    if isinstance(hook, dict):
        hook = hook.get("english") or hook.get("regional") or ""

    if beats:
        script = "\n".join(" | ".join(x for x in (b.get("scene", ""), b.get("visual", ""),
                                                  f"VO: {b['voiceover']}" if b.get("voiceover") else "") if x)
                           for b in beats)
    else:
        script = "\n".join(f"{o.get('part', '')}: {o.get('purpose', '')}".strip(": ")
                           for o in c.get("outline") or [])
    script = script or c.get("draft_error", "")
    on_screen = " | ".join(b["on_screen_text"] for b in beats if b.get("on_screen_text")) or cr.get("headline", "")
    if cr.get("slides"):
        on_screen = "\n".join(f"{s.get('slide', '')}: {s.get('headline', '')}. {s.get('text', '')}"
                              for s in cr["slides"])

    searches = [item.get("keyword"), item.get("search_term")]
    notes = []
    if not c:
        notes.append("No brief yet: generate the brief for this card in the planner to fill hook, script and copy.")
    if (c.get("visual_direction") or {}).get("look_and_feel"):
        notes.append(c["visual_direction"]["look_and_feel"])
    if cr.get("image_prompt"):
        notes.append(f"Image prompt: {cr['image_prompt']}")
    flags = (item.get("nmc") or {}).get("flags") or []
    if flags:
        notes.append("Keyword reframed for NMC rules: " + "; ".join(str(f.get("issue", f)) if isinstance(f, dict)
                                                                   else str(f) for f in flags))
    comp = c.get("compliance") or {}
    if comp.get("verdict"):
        notes.append(f"NMC check: {comp['verdict']}. {comp.get('notes', '')}".strip())
    if comp.get("human_approval"):
        notes.append("Before posting: " + "; ".join(comp["human_approval"]))

    status = item.get("status")
    return {
        "date": item.get("date"), "channel_label": item.get("channel_label") or item.get("channel") or "",
        "format": item.get("format"), "pillar": _pillar(item), "title": c.get("title") or item.get("title"),
        "searches": "; ".join(dict.fromkeys(str(s) for s in searches if s)),
        "hook": hook, "script": script, "on_screen": on_screen,
        "caption": cr.get("body_copy") or c.get("caption_direction", ""),
        "hashtags": _text(c.get("hashtags") or item.get("hashtags")),
        "cta": cr.get("cta_line", ""), "language": c.get("language_plan") or item.get("language") or "",
        "notes": "\n".join(notes), "owner": item.get("owner", ""),
        "status": status if status in STATUSES else STATUSES[0],
    }


def _as_date(value: Any):
    from datetime import date
    try:
        return date.fromisoformat(str(value)[:10])
    except ValueError:
        return None


def _put_text(cell, value: Any) -> None:
    """User and model text is always stored as text, never as a live formula."""
    cell.value = _safe(value)
    if isinstance(cell.value, str):
        cell.data_type = "s"


def _header_row(ws, row: int, headers: list[str]) -> None:
    for i, h in enumerate(headers, start=1):
        cell = ws.cell(row=row, column=i, value=h)
        cell.fill, cell.font = _CAL_HEADER_FILL, _CAL_HEADER_FONT


def _calendar_sheet(wb: Workbook, rows: list[dict[str, Any]]) -> int:
    ws = wb.create_sheet("Calendar")
    _header_row(ws, 1, [h for _, h, _ in CALENDAR_COLUMNS])
    for i, (_, _, width) in enumerate(CALENDAR_COLUMNS, start=1):
        ws.column_dimensions[get_column_letter(i)].width = width
    for r, row in enumerate(rows, start=2):
        for c, (key, _, _) in enumerate(CALENDAR_COLUMNS, start=1):
            cell = ws.cell(row=r, column=c)
            if key == "date":
                d = _as_date(row["date"])
                if d:
                    cell.value, cell.number_format = d, "yyyy-mm-dd"
                else:
                    _put_text(cell, row["date"])
            elif key == "day":
                cell.value = f'=IF(ISNUMBER(A{r}),TEXT(A{r},"dddd"),"")'
            elif key == "week":
                cell.value = (f'=IF(ISNUMBER(A{r}),"W"&(INT((DAY(A{r})+WEEKDAY(DATE(YEAR(A{r}),MONTH(A{r}),1),2)-2)/7)+1),"")')
            elif key == "key":
                # date|channel|n: n numbers the posts a channel has on one day, so the month grid can show them all
                cell.value = (f'=IF(ISNUMBER(A{r}),(YEAR(A{r})*10000+MONTH(A{r})*100+DAY(A{r}))&"|"&D{r}&"|"'
                              f'&COUNTIFS($A$2:A{r},A{r},$D$2:D{r},D{r}),"")')
            else:
                _put_text(cell, row.get(key))
            cell.font, cell.alignment = _BODY_FONT, _TOP_WRAP
    last = max(len(rows) + 1, 2)
    ws.freeze_panes = "H2"
    ws.auto_filter.ref = f"A1:R{last}"
    dv = DataValidation(type="list", formula1='"' + ",".join(STATUSES) + '"', allow_blank=True)
    dv.add(f"R2:R{last}")
    ws.add_data_validation(dv)
    ws.column_dimensions["S"].hidden = True
    return last


def _month_view_sheet(wb: Workbook, month: str, rows: list[dict[str, Any]], last: int) -> None:
    import calendar as cal
    from collections import Counter

    ws = wb.create_sheet("Month View")
    year, mon = (int(x) for x in month.split("-")[:2])
    name = f"{cal.month_name[mon]} {year}"
    ws["A1"], ws["A1"].font = f"{name}: month at a glance", _TITLE_FONT
    labels = list(dict.fromkeys(r["channel_label"] for r in rows if r["channel_label"]))
    legend = ", ".join(f"{_SHORT.get(l, l)} = {l}" for l in labels)
    ws["A2"], ws["A2"].font = (f"Each day lists its posts ({legend}). Pulled live from the Calendar sheet: "
                               "change a title there and it updates here."), _NOTE_FONT
    days = list(cal.day_name)
    _header_row(ws, 4, days)
    per_day = Counter((str(r["date"])[:10], r["channel_label"]) for r in rows)
    titles, keys = f"Calendar!$G$2:$G${last}", f"Calendar!$S$2:$S${last}"
    for week_i, week in enumerate(cal.Calendar(firstweekday=0).monthdayscalendar(year, mon)):
        row = 5 + week_i
        ws.row_dimensions[row].height = 120
        for col, day in enumerate(week, start=1):
            if not day:
                continue
            iso = f"{year:04d}-{mon:02d}-{day:02d}"
            stamp = f"{year:04d}{mon:02d}{day:02d}"
            parts = [f'"{day} {cal.month_abbr[mon]}"']
            for label in labels:
                short = _SHORT.get(label, label).replace('"', "")
                safe_label = label.replace('"', '""')
                for n in range(1, per_day.get((iso, label), 0) + 1):
                    parts.append(f'IFERROR(CHAR(10)&"{short}: "&INDEX({titles},MATCH("{stamp}|{safe_label}|{n}",{keys},0)),"")')
            cell = ws.cell(row=row, column=col, value="=" + "&".join(parts))
            cell.font, cell.alignment = _BODY_FONT, _TOP_WRAP
    for col in range(1, 8):
        ws.column_dimensions[get_column_letter(col)].width = 30


def _summary_sheet(wb: Workbook, month_name: str, rows: list[dict[str, Any]], last: int) -> None:
    from collections import Counter

    ws = wb.create_sheet("Summary")
    ws["A1"], ws["A1"].font = f"{month_name}: content summary", _TITLE_FONT
    labels = list(dict.fromkeys(r["channel_label"] for r in rows if r["channel_label"]))
    pillars = [p for p, _ in Counter(r["pillar"] for r in rows).most_common()]
    _header_row(ws, 3, ["Pillar", *labels, "Total"])
    pil, chan = f"Calendar!$F$2:$F${last}", f"Calendar!$D$2:$D${last}"
    tot_col = get_column_letter(len(labels) + 2)
    first, end = 4, 3 + len(pillars)
    for i, p in enumerate(pillars):
        r = first + i
        _put_text(ws.cell(row=r, column=1), p)
        ws.cell(row=r, column=1).font = _BOLD_FONT
        for j in range(len(labels)):
            col = get_column_letter(j + 2)
            ws.cell(row=r, column=j + 2, value=f"=COUNTIFS({pil},$A{r},{chan},{col}$3)")
        ws.cell(row=r, column=len(labels) + 2, value=f"=SUM(B{r}:{get_column_letter(len(labels) + 1)}{r})")
    total_row = end + 1
    ws.cell(row=total_row, column=1, value="Total").font = _BOLD_FONT
    for j in range(len(labels) + 1):
        col = get_column_letter(j + 2)
        ws.cell(row=total_row, column=j + 2, value=f"=SUM({col}{first}:{col}{max(end, first)})").font = _BOLD_FONT
    ws.cell(row=total_row + 1, column=1, value="Check: total rows in Calendar")
    ws.cell(row=total_row + 1, column=len(labels) + 2, value=f"=COUNTA(Calendar!$A$2:$A${last})")

    s = total_row + 3
    ws.cell(row=s, column=1, value="Production status").font = _TITLE_FONT
    _header_row(ws, s + 1, ["Status", "Posts", "% of total"])
    grand = f"${tot_col}${total_row}"
    for i, status in enumerate(STATUSES):
        r = s + 2 + i
        ws.cell(row=r, column=1, value=status)
        ws.cell(row=r, column=2, value=f"=COUNTIF(Calendar!$R$2:$R${last},A{r})")
        pct = ws.cell(row=r, column=3, value=f"=IF({grand}=0,0,B{r}/{grand})")
        pct.number_format = "0%"
    ws.column_dimensions["A"].width = 28
    for j in range(len(labels) + 1):
        ws.column_dimensions[get_column_letter(j + 2)].width = 16


def _search_insights_sheet(wb: Workbook, plan: dict[str, Any], rows: list[dict[str, Any]],
                           keywords: list[dict[str, Any]], clusters: list[dict[str, Any]], last: int) -> None:
    ws = wb.create_sheet("Search Insights")
    seed = plan.get("seed") or "your topic"
    where = plan.get("region") or str(plan.get("country") or "").upper() or "the chosen market"
    ws["A1"], ws["A1"].font = f"What people search about {seed} ({where})", _TITLE_FONT
    google = [k for k in keywords if (k.get("source") or "google") == "google"]
    youtube = [k for k in keywords if k.get("source") == "youtube"]
    ws["A2"], ws["A2"].font = (f"Google pull: {len(google):,} searches. YouTube pull: {len(youtube):,} searches. "
                               "Autocomplete gives no search volume: order is autocomplete rank."), _NOTE_FONT
    _header_row(ws, 4, ["Pillar", "Google searches (examples)", "YouTube searches (examples)", "Posts this month"])

    topic_of = {kw: c.get("topic") for c in clusters for kw in c.get("keywords", [])}
    by_pillar: dict[str, dict[str, list[str]]] = {}
    for k in sorted(keywords, key=lambda k: k.get("position") or 9999):
        src = "youtube" if k.get("source") == "youtube" else "google"
        topic = topic_of.get(k.get("keyword")) or ("video ideas" if src == "youtube" else "other")
        bucket = by_pillar.setdefault(_pillar({"topic": topic}), {"google": [], "youtube": []})[src]
        if len(bucket) < 6:
            bucket.append(str(k.get("keyword", "")))
    pillars = list(dict.fromkeys([r["pillar"] for r in rows] + list(by_pillar)))
    for i, p in enumerate(pillars):
        r = 5 + i
        ex = by_pillar.get(p, {"google": [], "youtube": []})
        _put_text(ws.cell(row=r, column=1), p)
        _put_text(ws.cell(row=r, column=2), "; ".join(ex["google"]) or "(none in this pull)")
        _put_text(ws.cell(row=r, column=3), "; ".join(ex["youtube"]) or "(none in this pull)")
        ws.cell(row=r, column=4, value=f"=COUNTIF(Calendar!$F$2:$F${last},A{r})")
        for c in range(1, 5):
            ws.cell(row=r, column=c).alignment = _TOP_WRAP
        ws.cell(row=r, column=1).font = _BOLD_FONT
    for col, width in zip("ABCD", (22, 55, 55, 14)):
        ws.column_dimensions[col].width = width


def _read_me_sheet(wb: Workbook, plan: dict[str, Any], rows: list[dict[str, Any]], month_name: str,
                   keywords: list[dict[str, Any]]) -> None:
    from collections import Counter
    from datetime import date

    ws = wb.create_sheet("Read Me", 0)
    seed = plan.get("seed") or "Content"
    region = plan.get("region")
    ws["A1"], ws["A1"].font = f"{seed}: {month_name} Content Calendar", Font(bold=True, size=16, color=_NAVY)
    counts = Counter(r["channel_label"] for r in rows)
    names = list(counts)
    channels_text = " and ".join([", ".join(names[:-1]), names[-1]]) if len(names) > 1 else "".join(names) or "Posts"
    ws["A2"] = f"{channels_text}, day by day, with scripts"
    ws["A2"].font = Font(size=11, color="555555")
    cadence = plan.get("cadence") or {}
    labels = plan.get("channels") or {}
    google = sum(1 for k in keywords if (k.get("source") or "google") == "google")
    youtube = sum(1 for k in keywords if k.get("source") == "youtube")
    with_brief = sum(1 for r in rows if not r["notes"].startswith("No brief yet"))
    info = [
        ("What this is", f"A ready-to-produce calendar for {month_name}"
                         + (f" ({region})" if region else "") + ": "
                         + ", ".join(f"{n} {label}" for label, n in counts.items()) + f", {len(rows)} posts in all. "
                         f"{with_brief} of them have a generated brief (hook, script and copy)."),
        ("Data source", f"SEO Connect keyword research for '{seed}' ({google:,} Google and {youtube:,} YouTube "
                        f"autocomplete searches, Answer Socrates layout). Exported {date.today().isoformat()}."),
        ("Cadence", "; ".join(f"{labels.get(ch, ch)}: {n} a week" for ch, n in cadence.items() if n) or "As planned."),
        ("How to use", "Calendar sheet: one row per post. Set Owner and update Status from the dropdown. "
                       "Month View and Summary update by themselves from the Calendar sheet."),
        ("Placeholders", "[Helpline], [INSTITUTION NAME] and any price, finance partner or doctor name must be "
                         "filled from approved sources before posting."),
        ("Compliance (mandatory)", "Every item passes the NMC compliance check and medical review before publishing. "
                                   "No 'best' or superlative claims, success rates, guarantees, testimonials or offers."),
    ]
    guide = [
        ("Hook / Intro", "Reels & YouTube: opening line. Blogs: article introduction."),
        ("Script / Outline", "Reels: shot list with voice-over. YouTube: segment script. Blogs: section outline."),
        ("On-screen / Thumbnail / SEO", "Reels: on-screen text. YouTube: thumbnail text. Blogs: SEO title."),
        ("Caption / Description / Meta", "Instagram caption, YouTube description, or blog meta description."),
        ("Status", " > ".join(STATUSES) + "."),
    ]
    r = 4
    for label, text in info:
        ws.cell(row=r, column=1, value=label).font = _BOLD_FONT
        _put_text(ws.cell(row=r, column=2), text)
        ws.cell(row=r, column=2).font = _BODY_FONT
        for c in (1, 2):
            ws.cell(row=r, column=c).alignment = _TOP_WRAP
        r += 1
    r += 1
    ws.cell(row=r, column=1, value="Column guide").font = _TITLE_FONT
    for label, text in guide:
        r += 1
        ws.cell(row=r, column=1, value=label).font = _BOLD_FONT
        ws.cell(row=r, column=2, value=text).font = _BODY_FONT
    ws.column_dimensions["A"].width, ws.column_dimensions["B"].width = 30, 100


def plan_to_xlsx(plan: dict[str, Any], keywords: list[dict[str, Any]], clusters: list[dict[str, Any]]) -> bytes:
    """The content calendar workbook: Read Me, Calendar, Month View, Summary, Search Insights,
    then the raw Keywords and Topic clusters for reference."""
    import calendar as cal

    items = sorted(plan.get("items", []), key=lambda i: str(i.get("date", "")))
    rows = [calendar_row(i) for i in items]
    month = str(plan.get("month") or "")
    if not _as_date(f"{month}-01"):
        first = next((d for d in (_as_date(r["date"]) for r in rows) if d), None)
        month = first.strftime("%Y-%m") if first else ""
    m = _as_date(f"{month}-01")
    month_name = f"{cal.month_name[m.month]} {m.year}" if m else "Content plan"

    wb = Workbook()
    wb.remove(wb.active)
    last = _calendar_sheet(wb, rows)
    if m:
        _month_view_sheet(wb, month, rows, last)
    _summary_sheet(wb, month_name, rows, last)
    _search_insights_sheet(wb, plan, rows, keywords, clusters, last)
    _read_me_sheet(wb, plan, rows, month_name, keywords)
    _sheet(wb, "Keywords", KEYWORD_COLUMNS, keywords)
    _sheet(wb, "Topic clusters", [("topic", "Topic", 22), ("size", "Keywords", 10), ("keywords", "All keywords", 120)],
           [{**c, "keywords": ", ".join(c.get("keywords", []))} for c in clusters])

    buffer = BytesIO()
    wb.save(buffer)
    return buffer.getvalue()
