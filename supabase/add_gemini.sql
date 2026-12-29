-- Run once in the SQL Editor to allow saving a Gemini key.
alter table public.user_keys drop constraint if exists user_keys_provider_check;
alter table public.user_keys add constraint user_keys_provider_check check (provider in ('qanvo','arthara','gemini'));
