-- 0001: the document tables SEO Connect has used so far (id, data JSONB, meta JSONB, timestamps).
-- Safe on a database that already has them: every statement is "if not exists".
-- The RBAC tables (actions, pages, page_actions, roles, role_permissions, user_roles) are created and seeded
-- by scripts/migrate.py through seo_connect/rbac.py, so their seed data stays in one place.

create table if not exists users          (id text primary key, data jsonb not null, meta jsonb, created_at timestamptz not null default now(), updated_at timestamptz not null default now());
create table if not exists projects       (id text primary key, data jsonb not null, meta jsonb, created_at timestamptz not null default now(), updated_at timestamptz not null default now());
create table if not exists searches       (id text primary key, data jsonb not null, meta jsonb, created_at timestamptz not null default now(), updated_at timestamptz not null default now());
create table if not exists replies        (id text primary key, data jsonb not null, meta jsonb, created_at timestamptz not null default now(), updated_at timestamptz not null default now());
create table if not exists manual_answers (id text primary key, data jsonb not null, meta jsonb, created_at timestamptz not null default now(), updated_at timestamptz not null default now());
create table if not exists ai_answers     (id text primary key, data jsonb not null, meta jsonb, created_at timestamptz not null default now(), updated_at timestamptz not null default now());
create table if not exists audits         (id text primary key, data jsonb not null, meta jsonb, created_at timestamptz not null default now(), updated_at timestamptz not null default now());
create table if not exists settings       (id text primary key, data jsonb not null, meta jsonb, created_at timestamptz not null default now(), updated_at timestamptz not null default now());
create table if not exists cache          (id text primary key, data jsonb not null, meta jsonb, created_at timestamptz not null default now(), updated_at timestamptz not null default now());
create table if not exists blog_plans     (id text primary key, data jsonb not null, meta jsonb, created_at timestamptz not null default now(), updated_at timestamptz not null default now());
create table if not exists social_runs    (id text primary key, data jsonb not null, meta jsonb, created_at timestamptz not null default now(), updated_at timestamptz not null default now());
create table if not exists campaigns      (id text primary key, data jsonb not null, meta jsonb, created_at timestamptz not null default now(), updated_at timestamptz not null default now());
create table if not exists api_tokens     (id text primary key, data jsonb not null, meta jsonb, created_at timestamptz not null default now(), updated_at timestamptz not null default now());

create index if not exists users_updated_idx          on users (updated_at desc);
create index if not exists projects_updated_idx       on projects (updated_at desc);
create index if not exists searches_updated_idx       on searches (updated_at desc);
create index if not exists replies_updated_idx        on replies (updated_at desc);
create index if not exists manual_answers_updated_idx on manual_answers (updated_at desc);
create index if not exists ai_answers_updated_idx     on ai_answers (updated_at desc);
create index if not exists audits_updated_idx         on audits (updated_at desc);
create index if not exists settings_updated_idx       on settings (updated_at desc);
create index if not exists cache_updated_idx          on cache (updated_at desc);
create index if not exists blog_plans_updated_idx     on blog_plans (updated_at desc);
create index if not exists social_runs_updated_idx    on social_runs (updated_at desc);
create index if not exists campaigns_updated_idx      on campaigns (updated_at desc);
create index if not exists api_tokens_updated_idx     on api_tokens (updated_at desc);

create unique index if not exists users_email_key on users ((lower(data->>'email')));
