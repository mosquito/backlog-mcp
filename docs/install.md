# Installation

Install backlog-mcp with uv, in Docker or in Kubernetes. The uv installation gives the
`backlog` command, the stdio server and the HTTP server. The container image and the Helm
chart run only the HTTP server; install the package with uv on each computer where you want
the `backlog` command.

## With uv

The project requires Python 3.14 or later. [uv](https://docs.astral.sh/uv/) installs the
package and a suitable Python into an isolated environment:

```bash
uv tool install backlog-tiny-mcp
```

For a PostgreSQL database, install the `postgres` extra: `uv tool install
'backlog-tiny-mcp[postgres]'`. See [Where the data lives](data.md#postgresql).

The database needs:

- SQLite: version 3.45 or newer in the `sqlite3` module of Python. The Python that uv installs
  has it; check another Python with `python -c "import sqlite3; print(sqlite3.sqlite_version)"`.
  An older SQLite stops the server at start.
- PostgreSQL: version 14 or newer, with the `pg_trgm` and `unaccent` extensions. The tests run
  on PostgreSQL 17.

The package on PyPI is `backlog-tiny-mcp`. The name `backlog-mcp` on PyPI belongs to another
project. The package installs two commands: `backlog` and `backlog-mcp`. `uv tool dir --bin` prints the
directory that holds them; it must be on your `PATH`.

To upgrade to the latest release, or to remove the package:

```bash
uv tool upgrade backlog-tiny-mcp
uv tool uninstall backlog-tiny-mcp
```

### Configuration file

`backlog` and `backlog-mcp` need no configuration file. To keep settings, write a TOML file. The
commands read these files in this order, and a later file overrides the keys that it sets:

| File | Scope |
| --- | --- |
| `/etc/backlog-mcp/config.toml` | Every user of the computer. |
| `~/.config/backlog-mcp/config.toml` (`$XDG_CONFIG_HOME/backlog-mcp/config.toml`) | Your user. |
| `.backlog-mcp.toml` in the working directory | One checkout. |
| The file that `--config FILE` names | One command. |

A missing file is skipped. Environment variables and command-line options override every file.

`--generate-config` writes a template with every option and its description. The options that
you give before it are written active; the others are written as comments:

```bash
mkdir -p ~/.config/backlog-mcp
backlog --computer laptop --generate-config ~/.config/backlog-mcp/config.toml
```

The command replaces an existing file. The data is in `~/.local/share/backlog-mcp/backlog.sqlite3`
(`$XDG_DATA_HOME/backlog-mcp/backlog.sqlite3`); the `database` key moves it.

To make every `backlog` command use a remote server, put the server URL and the credentials into
this file; see [Always use a remote server](cli.md#always-use-a-remote-server).
[Where the data lives](data.md) describes every key and the environment variables.

Next steps:

- [Local MCP server over stdio](stdio.md): register the server with an agent on this computer.
- [Command line](cli.md): use the `backlog` command, with a local database or a remote server.

### Run the HTTP server from the uv installation

The same installation runs the [remote server](http.md) on a host:

```bash
backlog-mcp --protocol=http --http-listen=0.0.0.0 --auth-basic=alice:secret
```

Run it under a service manager, such as a systemd unit, so that it starts again after a
restart. By default the server keeps the data in one SQLite file,
`~/.local/share/backlog-mcp/backlog.sqlite3` of the user that runs it. Give another path, or a
PostgreSQL URL, with `BACKLOG_MCP_DATABASE` or with `backlog --database PATH mcp`;
`backlog-mcp` does not accept the global option `--database`. See
[Where the data lives](data.md).

- With SQLite, keep the file on a local disk, back it up, and run one server for one file.
- With PostgreSQL, several servers can use the same database, for example behind one load
  balancer. Install the `postgres` extra.

To move an existing SQLite database into PostgreSQL, use `backlog mcp db dump` and
`backlog mcp db restore`; see [Dump and restore](data.md#dump-and-restore).

## In Docker

Each release publishes the image `ghcr.io/mosquito/backlog-mcp` for `linux/amd64` and
`linux/arm64`. The tags are the release version, for example `0.35.0`, and `latest`.

The image runs `backlog-mcp` over HTTP:

- It listens on `0.0.0.0`, port `3009`, inside the container.
- It keeps the database in `/data/backlog.sqlite3`. `/data` is a volume.
- It runs as the user `65532`, not as root.
- It includes the `postgres` extra, so it also takes a PostgreSQL URL.

### With SQLite

:::{warning}
The server keeps every project, task, comment and note in one SQLite file,
`/data/backlog.sqlite3`. Always mount a named volume or a host directory at `/data`.
Without a mount, Docker puts the file in an anonymous volume. `docker run --rm`,
`docker rm -v` and `docker compose down -v` delete that volume, and all the data with it.

Run one container for one database. SQLite allows one writing server; two containers on the
same volume corrupt or lock the data. Keep the volume on a local disk: SQLite locks are not
reliable on network file systems such as NFS.
:::

Start it with a named volume and at least one Basic account:

```bash
docker run -d --name backlog \
  --restart unless-stopped \
  -p 127.0.0.1:3009:3009 \
  -v backlog-data:/data \
  -e BACKLOG_MCP_AUTH_BASIC='alice:secret' \
  ghcr.io/mosquito/backlog-mcp:latest
```

### With PostgreSQL

Give a PostgreSQL URL in `BACKLOG_MCP_DATABASE`. Then several containers can serve the same
database, and `/data` needs no volume:

```bash
docker run -d --name backlog \
  --restart unless-stopped \
  -p 127.0.0.1:3009:3009 \
  -e BACKLOG_MCP_DATABASE='postgresql://backlog:PASSWORD@db.example:5432/backlog' \
  -e BACKLOG_MCP_AUTH_BASIC='alice:secret' \
  ghcr.io/mosquito/backlog-mcp:latest
```

See [Where the data lives](data.md#postgresql) for the PostgreSQL and PgBouncer settings.

### Use the server

Open `http://127.0.0.1:3009/` for the browser interface. The MCP endpoint is
`http://127.0.0.1:3009/mcp`.

Configure the server with the `BACKLOG_MCP_*` variables; see
[Configuration file and environment](http.md#configuration-file-and-environment).
`BACKLOG_MCP_AUTH_BASIC` takes several accounts as a list literal, such as
`'["alice:secret", "bob:another-secret"]'`. The port is published on
`127.0.0.1` only. Put a reverse proxy with TLS in front of the container before you publish it
on other addresses, and give the public origin with `BACKLOG_MCP_HTTP_ALLOWED_ORIGIN`; see
[Reverse proxy and browser origins](http.md#reverse-proxy-and-browser-origins).

To build the image from a checkout, fetch the Git LFS files first, then run
`make docker-build`. The result is `backlog-mcp:local`. See [Development](development.md).

## In Kubernetes

The repository has a Helm chart in `charts/backlog-mcp`. Releases publish it as
`oci://ghcr.io/mosquito/charts/backlog-mcp`. By default the chart deploys one HTTP server with
a SQLite database:

- One replica with the `Recreate` strategy, because SQLite does not support several writers.
- A 1 GiB `ReadWriteOnce` volume for `/data`. The volume stays when you uninstall the release.
- HTTP only. Terminate TLS at the ingress.

With PostgreSQL, the chart runs several replicas without a volume; see
[With PostgreSQL](#with-postgresql-in-kubernetes) below.

:::{warning}
The data is one SQLite file on that volume. Keep `persistence.enabled=true`, which is the
default. With `persistence.enabled=false`, `/data` is an `emptyDir`, and the next restart or
rescheduling of the Pod deletes all the data. With SQLite the chart refuses more than one
replica, because SQLite allows one writing server.

Choose a storage class with block or local storage. SQLite locks are not reliable on network
file systems such as NFS. To keep an existing volume, give its claim in
`persistence.existingClaim`; `persistence.storageClass` and `persistence.size` set a new one.
:::

The chart needs Kubernetes 1.25 or later and Helm 3.12 or later. It does not hold credentials:
create a Secret with the Basic accounts first.

```bash
kubectl create namespace backlog
kubectl -n backlog create secret generic backlog-mcp-auth \
  --from-literal=BACKLOG_MCP_AUTH_BASIC='["alice:secret", "bob:another-secret"]'

helm upgrade --install backlog-mcp oci://ghcr.io/mosquito/charts/backlog-mcp \
  --version 0.35.0 \
  --namespace backlog \
  --set auth.existingSecret=backlog-mcp-auth
```

The chart version equals the release version. The published chart already holds the image
digest of its release; set `image.digest` only for your own image.

To publish the server, enable the ingress in a values file and give the public origin:

```yaml
# values.yaml
auth:
  existingSecret: backlog-mcp-auth

http:
  allowedOrigin: https://backlog.example

ingress:
  enabled: true
  className: nginx
  hosts:
    - host: backlog.example
      paths:
        - path: /
          pathType: Prefix
  tls:
    - secretName: backlog-example-tls
      hosts:
        - backlog.example
```

```bash
helm upgrade --install backlog-mcp oci://ghcr.io/mosquito/charts/backlog-mcp \
  --version 0.35.0 \
  --namespace backlog \
  --values values.yaml
```

Redirect plain HTTP to HTTPS at the ingress, so that Basic credentials never travel without TLS.
The chart README in `charts/backlog-mcp/README.md` describes every value, storage options and
local images.

### With PostgreSQL in Kubernetes

Give the chart a Secret with the PostgreSQL URL. Then it creates no volume, and several
replicas share the database. The `database` values come with the first release after 0.35.0.

```bash
kubectl -n backlog create secret generic backlog-mcp-database \
  --from-literal=BACKLOG_MCP_DATABASE='postgresql://backlog:PASSWORD@postgres.backlog:5432/backlog'

helm upgrade --install backlog-mcp oci://ghcr.io/mosquito/charts/backlog-mcp \
  --namespace backlog \
  --set auth.existingSecret=backlog-mcp-auth \
  --set database.existingSecret=backlog-mcp-database \
  --set replicaCount=3 \
  --set strategy.type=RollingUpdate
```

With SQLite, the chart refuses `replicaCount` above 1 and `strategy.type=RollingUpdate`. See
[Where the data lives](data.md#postgresql) for the PostgreSQL and PgBouncer settings.

Agents and the `backlog` command connect to `https://backlog.example/mcp?computer=<name>`. See
[One server for several computers](http.md#one-server-for-several-computers).
