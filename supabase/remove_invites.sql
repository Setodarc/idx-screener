-- Only if you ran the earlier schema.sql (with invite codes). Run once in the SQL Editor.
create or replace function public.handle_new_user() returns trigger
language plpgsql security definer set search_path = public as $$
begin
  insert into public.profiles (id) values (new.id);
  return new;
end $$;
drop table if exists public.invites;
drop function if exists public.is_admin();
alter table public.profiles drop column if exists is_admin;
