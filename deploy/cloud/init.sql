-- Initialize only an empty cloud producer volume. Restore both existing source
-- databases into these databases before starting the Python services.
\getenv producer_password PRODUCER_DB_PASSWORD
SELECT format('CREATE ROLE fh_producer LOGIN PASSWORD %L', :'producer_password') \gexec
CREATE DATABASE football_betting OWNER fh_producer;
CREATE DATABASE football_heritage OWNER fh_producer;
