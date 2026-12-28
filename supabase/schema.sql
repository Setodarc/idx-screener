-- Run once in Supabase: SQL Editor > New query > paste > Run.

create table public.invites (
  code text primary key default upper(substr(replace(gen_random_uuid()::text,'-',''),1,10)),
  grants_admin boolean not null default false,
  created_by uuid references auth.users(id) on delete set null,
  used_by uuid references auth.users(id) on delete set null,
  used_at timestamptz,
  created_at timestamptz not null default now()
);

create table public.profiles (
  id uuid primary key references auth.users(id) on delete cascade,
  is_admin boolean not null default false,
  onboarded boolean not null default false,
  email_on boolean not null default true,
  push_on boolean not null default true,
  last_run_request timestamptz
);

create table public.user_keys (
  user_id uuid not null references auth.users(id) on delete cascade,
  provider text not null check (provider in ('qanvo','arthara')),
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

-- Invite-only sign-up
create function public.handle_new_user() returns trigger
language plpgsql security definer set search_path = public as $$
declare inv public.invites;
begin
  select * into inv from public.invites
   where code = upper(trim(new.raw_user_meta_data->>'invite_code')) and used_by is null
   for update;
  if not found then raise exception 'invalid invite code'; end if;
  update public.invites set used_by = new.id, used_at = now() where code = inv.code;
  insert into public.profiles (id, is_admin) values (new.id, inv.grants_admin);
  return new;
end $$;

create trigger on_auth_user_created after insert on auth.users
  for each row execute function public.handle_new_user();

create function public.is_admin() returns boolean
language sql stable security definer set search_path = public as
$$ select coalesce((select is_admin from public.profiles where id = auth.uid()), false) $$;

-- Access rules: remove default access, then allow only what the app needs
alter table public.invites   enable row level security;
alter table public.profiles  enable row level security;
alter table public.user_keys enable row level security;
alter table public.screeners enable row level security;
alter table public.reports   enable row level security;
alter table public.push_subs enable row level security;

revoke all on public.invites, public.profiles, public.user_keys, public.screeners, public.reports, public.push_subs from anon, authenticated;
grant all on public.invites, public.profiles, public.user_keys, public.screeners, public.reports, public.push_subs to service_role;

grant select, delete on public.invites to authenticated;
grant insert (created_by) on public.invites to authenticated;
create policy inv_admin on public.invites for all to authenticated
  using (public.is_admin()) with check (public.is_admin() and created_by = auth.uid() and grants_admin = false);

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

-- Your own first invite code (use it to register; it makes you the owner)
insert into public.invites (grants_admin) values (true) returning code as your_owner_invite_code;
