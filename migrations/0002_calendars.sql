-- 0002: saved keyword calendars (one row per calendar, per project; posts live inside data->'plan'->'items').
-- Written by the Keyword calendar page and by Claude over MCP (create_calendar, save_calendar_posts).

create table if not exists calendars (id text primary key, data jsonb not null, meta jsonb, created_at timestamptz not null default now(), updated_at timestamptz not null default now());
create index if not exists calendars_updated_idx on calendars (updated_at desc);
-- list views filter by project
create index if not exists calendars_project_idx on calendars ((meta->>'project_id'));
