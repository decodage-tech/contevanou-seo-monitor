#!/bin/sh
set -eu
ENGINE_DB_INIT=$(cat /run/secrets/engine_db)
N8N_DB_INIT=$(cat /run/secrets/n8n_db)
export ENGINE_DB_INIT N8N_DB_INIT
psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname postgres <<'SQL'
\getenv engine_password ENGINE_DB_INIT
\getenv n8n_password N8N_DB_INIT
CREATE ROLE engine LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE PASSWORD :'engine_password';
CREATE ROLE n8n LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE PASSWORD :'n8n_password';
CREATE DATABASE engine OWNER engine;
CREATE DATABASE n8n OWNER n8n;
REVOKE CONNECT ON DATABASE engine,n8n FROM PUBLIC;
SQL
