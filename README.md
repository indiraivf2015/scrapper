# SEO Connect: SEO, content and keyword research

SEO Connect is a research and campaign-planning tool for Indira IVF's marketing team. It has two sections:

1. **Research**: what people search for, ask and discuss about a topic, across Google, YouTube, Instagram,
   Facebook, Reddit and Quora, plus Google Trends.
2. **Indira campaigns**: pick a territory (zone, state, district, tehsil/taluka or village), a channel and a
   month. The tool researches the territory on the web, combines that with local search demand, and returns a
   calendar where every slot has a deliverable brief. Your team writes the final content.

Everything that suggests content follows the NMC "Guidelines on Ethical Advertising and Public Communication"
(Public Notice R-13014/01/2024-Ethics, 06-10-2026). The tool flags problems; it is not legal advice or NMC
approval, and every plan needs human compliance sign-off.

## Setup

```bash
python -m venv .venv
.venv\Scripts\activate            # Windows  (source .venv/bin/activate on macOS/Linux)
pip install -r requirements.txt
copy .env.example .env            # then fill in the keys you have
python server.py --open           # http://127.0.0.1:8000: the first visit asks you to create the admin account
```

To serve the team on the network (`--host 0.0.0.0`), set `ALLOWED_HOSTS` to the names people type in the
browser (for example `ALLOWED_HOSTS=seo.indiraivf.in,10.0.0.12`). The server refuses to start on 0.0.0.0
without it. `--dummy-data` only works on 127.0.0.1 without a database.

Long runs (site audit, social listening, campaign plan, blog plan) run as background jobs: the page shows the
elapsed time and a **Cancel** button, and nothing is saved when you cancel. Each person can run up to four jobs
at once; finished results are kept for an hour.

## Database

SEO Connect stores its data in PostgreSQL when `DB_HOST` is set in `.env`, and in JSON files under `data/` when it
isn't. On UAT it uses its own database, **`seo_connect_db`**, on the same RDS server as the marketing agent
(`marketing_db`), reached through the SSH tunnel on `localhost:15432`:

```
DB_HOST=localhost
DB_PORT=15432
DB_USERNAME=aideveloper
DB_PASSWORD=...
DB_DATABASE=seo_connect_db
DB_SSL=true
```

- Tables are created on startup: `users`, `searches`, `replies`, `manual_answers`, `ai_answers`, `audits`,
  `settings` (YouTube connection) and `cache` (Trends, regional research). Each row is `id`, `data` (JSONB),
  `meta` (summary for list pages), `created_at`, `updated_at`; user emails are unique.
- Move existing files into the database once with `python scripts/migrate_to_db.py` (safe to re-run; files are kept).
- If the tunnel is down the server stops at startup with a clear message instead of silently using files.

### Upgrading production (migrations)

Schema changes live in `migrations/NNNN_*.sql` and are applied by `scripts/migrate.py`, which records each one in
a `schema_migrations` table. Run it after pulling a new release and before restarting the server:

```bash
git pull
pip install -r requirements.txt
python scripts/migrate.py --status     # applied / pending, changes nothing
python scripts/migrate.py --dry-run    # shows the SQL, changes nothing
python scripts/migrate.py              # applies pending migrations (each file in one transaction)
# then restart the server
```

It never drops or deletes anything and is safe to re-run. It also adds any new pages and actions to the
permission tables (existing roles and grants are kept), and copies calendars saved as files under
`data/calendars/` into the `calendars` table without overwriting rows already there. Back up the database first
(`pg_dump`) as usual. To change the schema later, add a new numbered file; never edit one that has been applied.
- `SEO_CONNECT_TEST_DB=1 python -m pytest tests/test_db.py` tests against the real database in a throwaway schema.

## Accounts

Everyone signs in with an email and password. There is no sign-up and no default password. On the first run, open
SEO Connect on the server itself (http://127.0.0.1:8000) and create the first admin there; for security that form only
works on the server machine, not through nginx or from another computer. Or, from a terminal on the server, run
`python scripts/create_user.py --admin`. Admins then add the rest of the team under **Administration > Users**
(add, edit name or role, disable, reset password, delete).

| Role | Can |
|------|-----|
| Admin | Everything, plus manage accounts |
| Member | Use every tool, change their own name and password under **My account** |

- Passwords are hashed with scrypt in `data/users.json` (git-ignored). At least 8 characters, with a letter and a number.
- Sessions are HttpOnly cookies that last 12 hours. A restart signs everyone out. Five wrong passwords lock that
  email for 15 minutes.
- Disabling, deleting or resetting an account signs it out at once. Changing your own password signs out your other
  browsers.
- Reply queue approvals and posts are recorded under the signed-in account's name.
- Over a network, put nginx with HTTPS in front so passwords don't travel in clear text (the cookie is marked
  `Secure` when nginx sends `X-Forwarded-Proto: https`).

Keys in `.env`:

| Key | Needed for |
|-----|------------|
| `SERPER_API_KEY` (or `SERPAPI_API_KEY`) | Google results, Quora, Reddit fallback, Instagram/Facebook discovery, scan location targeting |
| `ANTHROPIC_API_KEY` | Campaign planner, regional web research, deliverable briefs, AI-assistant questions |
| `BRAND_NAME` | Institution name printed on every brief (NMC Cl. 8.3 i) |
| `YOUTUBE_API_KEY` | YouTube videos and comments |
| `REDDIT_CLIENT_ID/SECRET` | Reddit comments (without them Reddit runs on the SERP key, posts only) |
| `META_ACCESS_TOKEN` + IDs | Instagram / Facebook Graph API (otherwise SERP discovery only) |
| `OWN_BRAND_TERMS`, `COMPETITOR_TERMS` | Labelling brand searches as ours or a competitor's |

Corporate networks that inspect HTTPS work out of the box: the app trusts the Windows certificate store
(`truststore`).

## Section 1: Research

| Page | What you get |
|------|--------------|
| **Keyword research** | Google or YouTube autocomplete expanded with 103 modifiers (questions, past tense, prepositions, comparisons, letters before and after), 15 suggestions each. Labels: TOFU / MOFU / BOFU / Long Tail / Location / Local, plus own-brand / competitor. Topic clusters, People Also Ask, optional AI-assistant questions (estimated). Export: CSV or Excel in the same layout as an AnswerSocrates export. |
| **Social listening** | One query across six platforms, with optional location (any place in India) and time range (24 h / week / month / year). Trending topics, sentiment, pain points, **open queries** (questions asked with interest but answered thinly) and a per-platform breakdown. |
| **Trends** | Google Trends for India or one state: interest over time (relative, 100 = peak), rising and top related searches, interest by region. Cached 12 hours; retries politely when Google rate-limits. |

## Section 2: Indira campaigns

| Page | What you get |
|------|--------------|
| **Campaign planner** | Territory picker from the government's Local Government Directory (36 states/UTs, 790 districts, 7,099 tehsils/talukas/mandals; villages typed in). Channels: Instagram, YouTube, Facebook, blog, Google Business Profile, Google Ads. Step 1, regional research: Claude searches the web for that territory and month (festivals with real local impact and their dates, language and code-mixing, season, cultural and health context, sensitivities, sources). Step 2, the calendar: each slot has a date, format, why now, regional hook, NMC class and a **deliverable brief** (objective, key messages, questions to answer, outline, must-include, avoid, visual direction, allowed CTA, evidence, KPIs). Google Ads gets weekly ad groups with keywords, negatives, geo targets and RSA assets, length- and claim-checked. Exports: CSV and Markdown. Regional research is cached 14 days. |
| **Keyword calendar** | The monthly calendar from keyword research, with state festivals, local-keyword priority, NMC reframing and a TOFU / MOFU / BOFU mix you set (40 / 35 / 25 by default). Every calendar is saved per project under **Saved calendars**: open it again, drag posts to another day, set each post's status (Not started → Published) and owner, and the team sees the same calendar. "Generate brief" uses the API; **Fill with Claude (free)** gives you a prompt to paste into Claude, which writes every post through MCP on your own Claude plan. The Excel export matches the content-calendar workbook (Calendar, Month View, Summary, Search Insights). |
| **Reply queue** | Answer open questions as the official account (ORM). In Social listening > Open queries, open a question's answers (fetched, or pasted by hand when the site blocks reading) and click **Add to reply queue**. Each reply is drafted by Claude or written by hand, then approved by a named reviewer. Approval is refused unless the reply names `BRAND_NAME`, has no NMC claim patterns and no `[PLACEHOLDER]`s, and editing withdraws it. Approved replies are posted through the official API (Reddit thread/comment, YouTube video/comment, your own Facebook Page post or Instagram media) after a confirmation. Quora and Google have no posting API, so you copy those replies, post them by hand and click **Mark as posted**. Limits: one reply per question, at most `REPLY_DAILY_LIMIT` auto-posts per platform per day, no automatic retries (a timeout may mean the reply is live). Every step is logged in `data/replies.json`. Setup: see the "Reply queue" block in `.env.example`, and run `python scripts/youtube_oauth.py` once for YouTube. |

## Claude access (MCP)

Claude reads what the team saved, and builds and writes full content calendars, through the MCP server at `/mcp`
on the same address as the app. The writing happens in your own Claude session (claude.ai, Claude Desktop or
Claude Code), so a calendar written this way uses no `ANTHROPIC_API_KEY` tokens on the server.

1. Under **My account > Claude access**, create a token. It is shown once; only its hash is stored.
2. Connect Claude with that token:
   - claude.ai (website and apps): **Settings > Connectors > Add custom connector**. Server URL
     `https://seo-connect.indiraivf.in/mcp` (note the `/mcp`), Name **SEO Connect** (Claude shows the name you
     type here), Sign-in method **API key** (detected automatically), and paste the token.
   - Claude Code: `claude mcp add --transport http seo-connect https://<your address>/mcp --header "Authorization: Bearer <token>"`
   - Claude Desktop: the card shows a `claude_desktop_config.json` entry (it uses `npx mcp-remote`, so Node.js is needed).
3. Ask Claude, for example: "List my saved blog plans in SEO Connect and summarise the BOFU topics.", or
   "In SEO Connect, make the January 2027 content calendar for Abha Surgy on 'ivf' in Kolkata, write every
   post, and give me the Excel link."

| Tool | Returns |
|------|---------|
| `list_projects` | Projects the account can open, and the default |
| `list_blog_plans`, `get_blog_plan` | Saved blog plans (TOFU / MOFU / BOFU topics, keywords, research) |
| `list_campaigns`, `get_campaign` | Saved campaign plans (calendar, brief per slot, ad groups, checks) |
| `list_keyword_research`, `get_keyword_research` | Saved keyword research runs (keywords, intent, funnel, clusters) |
| `list_social_listening`, `get_social_listening` | Saved social listening runs (questions, pain points, topics, sentiment) |
| `get_google_trends` | Live Google Trends for up to 5 keywords (needs the Trends *run* permission) |
| `get_trending_now` | What is trending now: Google searches, YouTube, Reddit |
| `run_keyword_research` *(writes)* | New Google or YouTube keyword research, saved; top keywords per TOFU / MOFU / BOFU |
| `create_calendar` *(writes)* | Research + a saved monthly calendar with a TOFU / MOFU / BOFU mix (default 40 / 35 / 25), and the writing guide (brand, clinic facts, NMC rules, per-format and per-funnel instructions) |
| `list_calendars`, `get_calendar` | Saved calendars, posts and how many are written |
| `save_calendar_posts` *(writes)* | Claude's hook, script / outline / slides, caption, hashtags, CTA per post, up to 20 a call; posts with NMC claim patterns are refused with the reason |
| `get_calendar_export_link` | Excel download: Read Me, Calendar, Month View, Summary, Search Insights |

- A token acts as the account that made it: same projects and permissions (a Viewer can read but not write). It stops working when it is
  revoked or the account is disabled or deleted.
- Every campaign plan is now saved per project (Campaign planner > **Saved campaigns**), and so is every keyword
  calendar (`GET /api/calendars`, Excel at `/api/calendars/<id>/xlsx`).
- `127.0.0.1` only works on the server itself. For teammates, use the HTTPS address nginx serves.
- The connector's logo is sent in the MCP handshake (`ui/brand/mcp-logo-64.png`, and `mcp-logo-512.png` by URL).
  Claude reads it when the connector is added, so remove and re-add the connector after changing it. Claude may
  still show its generic icon for custom connectors.

## CLI (social listening only)

```bash
python main.py "standing desk" -p google,reddit,youtube -n 20 -c 15 -o results.json
```

## Layout

```
server.py                   web UI + JSON API (every /api route needs a signed-in account)
scripts/create_user.py      creates an account from the command line (first admin)
main.py                     CLI
scripts/build_geo.py        rebuilds ui/geo.json from the LGD open-data mirror
seo_connect/
  config.py                 .env -> Settings
  accounts.py               accounts (scrypt), sessions, sign-in lockout
  http.py, serp.py          HTTP client (retries, rate limits), Serper / SerpApi
  sources/                  one module per platform
  analysis.py               sentiment, trending topics, questions, open queries, pain points
  keywords.py, export.py    keyword research engine, Excel exports (incl. AnswerSocrates format)
  trends.py                 Google Trends
  geo.py, regional.py       territories, languages, festival list, NMC claim checks
  regional_research.py      Claude + web search regional brief (cached)
  campaign.py               Claude campaign calendar + deliverable briefs
  scriptgen.py              per-card deliverable brief + shared NMC rules
  aiquestions.py            AI-assistant questions (estimated)
  planner.py                rule-based keyword calendar
ui/                         static web UI (no build step)
tests/                      offline tests (mock HTTP and fake Claude clients)
```

## Limits worth knowing

- **Search volume and CPC** aren't available from any source here; popularity is autocomplete rank and
  Trends values are relative. Google Ads Keyword Planner is the source for volumes.
- **Reddit and Quora** may block direct page fetches on some networks; then you get posts and questions from
  search results but not comments or answers.
- **AI-assistant questions** are generated by Claude from typical phrasing, not measured from real assistant
  traffic, and are labelled "estimated" everywhere.
- **Lunar festival dates** shift by region; anything marked "verify" needs checking against the local panchang
  or state holiday list.

## Tests

```bash
python -m pytest -q
```
