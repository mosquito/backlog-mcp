# Installation

Install backlog-mcp on your computer with uv, or run the HTTP server in a container or in
Kubernetes. The server in a container serves the [remote scenario](http.md); install the
package on each computer too when you want the `backlog` command there.

## On your computer with uv

The project requires Python 3.14 or later. [uv](https://docs.astral.sh/uv/) installs the
package and a suitable Python into an isolated environment:

```bash
uv tool install backlog-mcp
```

The package installs two commands: `backlog` and `backlog-mcp`. `uv tool dir --bin` prints the
directory that holds them; it must be on your `PATH`.

To upgrade to the latest release, or to remove the package:

```bash
uv tool upgrade backlog-mcp
uv tool uninstall backlog-mcp
```

Next steps:

- [Local MCP server over stdio](stdio.md): register the server with an agent on this computer.
- [Command line](cli.md): use the `backlog` command, with a local database or a remote server.

## In Docker

Each release publishes the image `ghcr.io/mosquito/backlog-mcp` for `linux/amd64` and
`linux/arm64`. The tags are the release version, for example `0.35.0`, and `latest`.

The image runs `backlog-mcp` over HTTP:

- It listens on `0.0.0.0`, port `3009`, inside the container.
- It keeps the database in `/data/backlog.sqlite3`. `/data` is a volume.
- It runs as the user `65532`, not as root.

Start it with a named volume and at least one Basic account:

```bash
docker run -d --name backlog \
  --restart unless-stopped \
  -p 127.0.0.1:3009:3009 \
  -v backlog-data:/data \
  -e BACKLOG_MCP_AUTH_BASIC='alice:secret' \
  ghcr.io/mosquito/backlog-mcp:latest
```

Open `http://127.0.0.1:3009/` for the browser interface. The MCP endpoint is
`http://127.0.0.1:3009/mcp`.

Configure the server with the `BACKLOG_MCP_*` variables; see
[Configuration file and environment](http.md#configuration-file-and-environment).
`BACKLOG_MCP_AUTH_BASIC` takes several accounts separated by spaces. The port is published on
`127.0.0.1` only. Put a reverse proxy with TLS in front of the container before you publish it
on other addresses, and give the public origin with `BACKLOG_MCP_HTTP_ALLOWED_ORIGIN`; see
[Reverse proxy and browser origins](http.md#reverse-proxy-and-browser-origins).

To build the image from a checkout, fetch the Git LFS files first, then run
`make docker-build`. The result is `backlog-mcp:local`. See [Development](development.md).

## In Kubernetes

The repository has a Helm chart in `charts/backlog-mcp`. Releases publish it as
`oci://ghcr.io/mosquito/charts/backlog-mcp`. The chart deploys one HTTP server:

- One replica with the `Recreate` strategy, because SQLite does not support several writers.
- A 1 GiB `ReadWriteOnce` volume for `/data`. The volume stays when you uninstall the release.
- HTTP only. Terminate TLS at the ingress.

The chart needs Kubernetes 1.25 or later and Helm 3.12 or later. It does not hold credentials:
create a Secret with the Basic accounts first.

```bash
kubectl create namespace backlog
kubectl -n backlog create secret generic backlog-mcp-auth \
  --from-literal=BACKLOG_MCP_AUTH_BASIC='alice:secret bob:another-secret'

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

Agents and the `backlog` command connect to `https://backlog.example/mcp?computer=<name>`. See
[One server for several computers](http.md#one-server-for-several-computers).
