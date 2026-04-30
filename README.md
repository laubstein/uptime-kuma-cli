# Uptime Kuma CLI

CLI for managing Uptime Kuma monitors by writing directly to the SQLite
database.

> **Uptime Kuma project:** this CLI manages data for
> [Uptime Kuma](https://github.com/louislam/uptime-kuma), the self-hosted
> monitoring tool by Louis Lam and contributors.

Write commands stop the Docker container, update the database, then start the
container again. Read commands open the database in read-only mode and do not
restart the container.

## Credits

This project is based on the original gist by `rkok`:

https://gist.github.com/rkok/86a303f0e1f1eedfe821c90c315d42f2

This repository adds local organization, runtime parameters, CSV import support,
groups through `parent`, configurable defaults, and common database operation
helpers.

## Basic Usage

```sh
python3 uptime-kuma-cli.py --list
python3 uptime-kuma-cli.py --export
python3 uptime-kuma-cli.py --add '{"name":"site","url":"https://example.com"}'
python3 uptime-kuma-cli.py --delete 123
python3 uptime-kuma-cli.py --pause 123
python3 uptime-kuma-cli.py --resume 123
```

## Configuration

Defaults can be overridden with parameters:

```sh
python3 uptime-kuma-cli.py \
  --db /var/lib/docker/volumes/uptime-kuma_uptime-kuma-data/_data/kuma.db \
  --container uptime-kuma \
  --default-user 1 \
  --list
```

Parameters:

- `--db PATH`: path to `kuma.db`.
- `--container NAME`: Docker container name.
- `--default-user ID`: default user used when creating monitors.
- `--docker-user`: run Docker as the current user. By default, write commands
  use `sudo /usr/bin/docker`.
- `--verbose`: enable debug logs.

## CSV Import

TCP is the default CSV import type.

TCP headerless format:

```txt
hostname,group,type,port
```

Examples:

```txt
dfcdsrvv6471.srv.localhost,GRUPO1,tcp,22
dfcdsrvv6471.srv.local
```

Import:

```sh
python3 uptime-kuma-cli.py --import-csv servidores.txt
```

Explicit TCP import:

```sh
python3 uptime-kuma-cli.py --import-csv servers.txt --csv-type tcp
```

Push headerless format:

```txt
name,group,token
```

Examples:

```txt
HttpPush,GRUPO1,f4loBKoV6QqWyB1mt5jX8iOv439IiWQ8
HttpPushAutoToken,GRUPO1
HttpPushNoGroup
```

When `token` is omitted, a random 32-character `[a-zA-Z0-9]` token is
generated and returned in the JSON output. Provided tokens must also be 32
alphanumeric characters.

Push import:

```sh
python3 uptime-kuma-cli.py --import-csv push-monitors.txt --csv-type push
```

Preview without writing to the database or restarting the container:

```sh
python3 uptime-kuma-cli.py --import-csv servers.txt --dry-run
```

With custom defaults:

```sh
python3 uptime-kuma-cli.py --import-csv servers.txt --defaults '{"maxretries":10,"retryInterval":60}'
```

Internal CSV defaults:

- `type`: `tcp`
- `port`: `22`
- `maxretries`: `10`

If `group` is provided and does not exist, a `type=group` monitor is created.
The imported monitor receives `parent` with the group ID.

## Warning

This script manipulates Uptime Kuma's SQLite database directly. Write commands
create a timestamped `kuma.db.bak-*` backup before changing the database.

`--edit` only accepts supported monitor fields and rejects arbitrary database
column names.
