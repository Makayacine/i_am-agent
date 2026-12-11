-- The app's database role: it can read every table and change nothing.
-- Run once as the database owner, after creating the role with a long random password:
--     create role app_reader login password '...';
grant connect on database neondb to app_reader;
grant usage on schema public to app_reader;
grant select on all tables in schema public to app_reader;

-- pipeline.ingest drops and recreates the clean tables on every run. This grants SELECT on the new ones.
alter default privileges in schema public grant select on tables to app_reader;

-- Every session starts read-only, and no query runs longer than 5 seconds.
alter role app_reader set default_transaction_read_only = on;
alter role app_reader set statement_timeout = '5s';
