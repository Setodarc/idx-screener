-- Run once in Supabase: SQL Editor > New query > paste > Run.

create table public.profiles (
  id uuid primary key references auth.users(id) on delete cascade,
  onboarded boolean not null default false,
  email_on boolean not null default true,
  push_on boolean not null default true,
  last_run_request timestamptz
);

create table public.user_keys (
  user_id uuid not null references auth.users(id) on delete cascade,
  provider text not null check (provider in ('qanvo','arthara','gemini')),
  cipher text not null,
  last4 text not null,
  updated_at timestamptz not null default now(),
  primary key (user_id, provider)
);

create table public.screeners (
  id uuid primary key default gen_random_uuid(),
  user_id uuid not null default auth.uid() references auth.users(id) on delete cascade,
  name text not null check (char_length(name) between 1 and 80),
  mode text not null check (mode in ('plain','rules')),
  query text check (char_length(query) <= 500),
  rules jsonb not null default '[]',
  enabled boolean not null default true,
  last_run_at timestamptz,
  last_count int,
  last_result jsonb,
  created_at timestamptz not null default now()
);

create table public.reports (
  user_id uuid not null references auth.users(id) on delete cascade,
  trade_date date not null,
  status text not null,
  summary jsonb not null,
  pdf_path text,
  created_at timestamptz not null default now(),
  primary key (user_id, trade_date)
);

create table public.push_subs (
  endpoint text primary key,
  user_id uuid not null default auth.uid() references auth.users(id) on delete cascade,
  p256dh text not null,
  auth text not null
);

-- Every new account gets a profile
create function public.handle_new_user() returns trigger
language plpgsql security definer set search_path = public as $$
begin
  insert into public.profiles (id) values (new.id);
  return new;
end $$;

create trigger on_auth_user_created after insert on auth.users
  for each row execute function public.handle_new_user();

-- Access rules: remove default access, then allow only what the app needs
alter table public.profiles  enable row level security;
alter table public.user_keys enable row level security;
alter table public.screeners enable row level security;
alter table public.reports   enable row level security;
alter table public.push_subs enable row level security;

revoke all on public.profiles, public.user_keys, public.screeners, public.reports, public.push_subs from anon, authenticated;
grant all on public.profiles, public.user_keys, public.screeners, public.reports, public.push_subs to service_role;

grant select on public.profiles to authenticated;
grant update (onboarded, email_on, push_on) on public.profiles to authenticated;
create policy prof_read on public.profiles for select to authenticated using (id = auth.uid());
create policy prof_update on public.profiles for update to authenticated using (id = auth.uid()) with check (id = auth.uid());

grant select (user_id, provider, last4, updated_at) on public.user_keys to authenticated;
create policy keys_read on public.user_keys for select to authenticated using (user_id = auth.uid());

grant select, delete on public.screeners to authenticated;
grant insert (name, mode, query, rules, enabled) on public.screeners to authenticated;
grant update (name, mode, query, rules, enabled) on public.screeners to authenticated;
create policy scr_own on public.screeners for all to authenticated using (user_id = auth.uid()) with check (user_id = auth.uid());

grant select on public.reports to authenticated;
create policy rep_read on public.reports for select to authenticated using (user_id = auth.uid());

grant select, insert, update, delete on public.push_subs to authenticated;
create policy push_own on public.push_subs for all to authenticated using (user_id = auth.uid()) with check (user_id = auth.uid());

-- Private PDF storage: each user can read only their own folder
insert into storage.buckets (id, name, public) values ('reports','reports',false) on conflict do nothing;
create policy report_files_read on storage.objects for select to authenticated
  using (bucket_id = 'reports' and (storage.foldername(name))[1] = auth.uid()::text);
