#!/bin/sh
# Run the PostgreSQL tests through PgBouncer in Docker.
#
# Usage: scripts/pgbouncer_stand.sh POOL_MODE MAX_PREPARED_STATEMENTS [PYTEST ARGUMENTS]
# Example: scripts/pgbouncer_stand.sh transaction 200
# POOL_SIZE sets default_pool_size (default 5). In session mode, a test with N connections
# to one database needs POOL_SIZE of N or more.
#
# The script starts PostgreSQL and PgBouncer on a private network, runs the postgres
# parameter of the suite with the application connections through PgBouncer, and
# removes the containers and the network at exit.
set -eu

mode=${1:?pool mode: session or transaction}
prepared=${2:?max_prepared_statements, for example 0 or 200}
shift 2

network=backlog-stand-$$
config=$(mktemp -d)
trap 'docker rm -f "$network-pg" "$network-bouncer" >/dev/null 2>&1 || true;
      docker network rm "$network" >/dev/null 2>&1 || true; rm -rf "$config"' EXIT

cat > "$config/pgbouncer.ini" <<INI
[databases]
* = host=$network-pg port=5432

[pgbouncer]
listen_addr = 0.0.0.0
listen_port = 6432
auth_type = plain
auth_file = /etc/pgbouncer/userlist.txt
pool_mode = $mode
max_prepared_statements = $prepared
max_client_conn = 1000
# Each test has its own database, so PgBouncer keeps one pool per test. Close idle
# server connections soon, so that the pools of old tests do not fill PostgreSQL.
default_pool_size = ${POOL_SIZE:-5}
server_idle_timeout = 2
ignore_startup_parameters = extra_float_digits
INI
echo '"backlog" "backlog"' > "$config/userlist.txt"
chmod 644 "$config/pgbouncer.ini" "$config/userlist.txt"

docker network create "$network" >/dev/null
docker run -d --rm --name "$network-pg" --network "$network" -p 127.0.0.1::5432 \
    -e POSTGRES_USER=backlog -e POSTGRES_PASSWORD=backlog \
    postgres:17-alpine postgres -c fsync=off -c full_page_writes=off -c max_connections=300 >/dev/null
docker run -d --rm --name "$network-bouncer" --network "$network" -p 127.0.0.1::6432 \
    -v "$config:/etc/pgbouncer:ro" --entrypoint pgbouncer \
    edoburu/pgbouncer:latest /etc/pgbouncer/pgbouncer.ini >/dev/null

pg_port=$(docker port "$network-pg" 5432/tcp | head -1 | sed 's/.*://')
bouncer_port=$(docker port "$network-bouncer" 6432/tcp | head -1 | sed 's/.*://')
until docker exec "$network-pg" pg_isready -U backlog >/dev/null 2>&1; do sleep 0.2; done
docker run --rm --entrypoint pgbouncer edoburu/pgbouncer:latest --version | head -1
echo "pool_mode=$mode max_prepared_statements=$prepared"

POSTGRES_URL="postgresql://backlog:backlog@127.0.0.1:$pg_port/backlog" \
POSTGRES_POOLER_URL="postgresql://backlog:backlog@127.0.0.1:$bouncer_port/backlog" \
    uv run pytest -p no:cacheprovider -o addopts="" -q -k postgres "$@"
