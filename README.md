# Uptime Kuma Batch Import CLI

Command-line helper for bulk-importing Uptime Kuma monitors from CSV files by
writing directly to the SQLite database.

> **Uptime Kuma project:** this tool manages data for
> [Uptime Kuma](https://github.com/louislam/uptime-kuma), the self-hosted
> monitoring project by Louis Lam and contributors.

Write commands stop the Docker container, create a timestamped database backup,
update SQLite, then start the container again. Read commands and `--dry-run`
open the database in read-only mode and do not restart the container.

## Credits

This project is based on the original gist by `rkok`:

https://gist.github.com/rkok/86a303f0e1f1eedfe821c90c315d42f2

## Uptime Kuma With Docker Compose

This repository includes a `docker-compose.yml` equivalent to:

```sh
docker run -d --restart=always -p 3001:3001 \
  -v "${PWD}/data:/app/data" \
  --name uptime-kuma \
  louislam/uptime-kuma:2
```

Start Uptime Kuma:

```sh
docker compose up -d
```

When using this compose setup, pass the database path explicitly:

```sh
./uptime-kuma-cli.py --db ./data/kuma.db --list
```

## Batch CSV Import

Always preview imports first:

```sh
./uptime-kuma-cli.py --import-csv tcp-servers.csv --csv-type tcp --dry-run
```

Then run the import:

```sh
./uptime-kuma-cli.py --import-csv tcp-servers.csv --csv-type tcp
```

For both CSV types, `group` is optional. If a group is provided and does not
exist, the CLI creates a `type=group` monitor and assigns imported monitors to it
through `parent`.

Duplicate monitor names are skipped.

### TCP CSV

Headerless format:

```txt
hostname,group,type,port
```

Example:

```txt
server1.local,LINUX,tcp,22
server2.local,LINUX
server3.local
```

TCP monitor names are generated as `hostname (TYPE/PORT)`, for example
`server1.local (TCP/22)`.

Defaults:

- `type`: `tcp`
- `port`: `22`
- `maxretries`: `10`

Override defaults:

```sh
./uptime-kuma-cli.py \
  --import-csv tcp-servers.csv \
  --csv-type tcp \
  --defaults '{"maxretries":10,"retryInterval":60}'
```

### Push CSV

Headerless format:

```txt
name,group,token
```

Example:

```txt
server1.local,PUSH,f4loBKoV6QqWyB1mt5jX8iOv439IiWQ8
server2.local,PUSH
server3.local
```

Push monitor names are generated as `name (PUSH)`, for example
`server1.local (PUSH)`.

When `token` is omitted, the CLI generates a random 32-character `[a-zA-Z0-9]`
token and returns it in the JSON output. Provided tokens must also be 32
alphanumeric characters.

```sh
./uptime-kuma-cli.py --import-csv push-servers.csv --csv-type push --dry-run
./uptime-kuma-cli.py --import-csv push-servers.csv --csv-type push
```

## Configuration

Useful options:

- `--db PATH`: path to `kuma.db`.
- `--container NAME`: Docker container name.
- `--default-user ID`: default user used when creating monitors.
- `--docker-user`: run Docker as current user instead of `sudo /usr/bin/docker`.
- `--verbose`: enable debug logs.

Example with explicit settings:

```sh
./uptime-kuma-cli.py \
  --db ./data/kuma.db \
  --container uptime-kuma \
  --docker-user \
  --import-csv tcp-servers.csv \
  --csv-type tcp \
  --dry-run
```

## Other Commands

```sh
./uptime-kuma-cli.py --list
./uptime-kuma-cli.py --export
./uptime-kuma-cli.py --pause 123
./uptime-kuma-cli.py --resume 123
./uptime-kuma-cli.py --delete 123
```

## Warning

This script manipulates Uptime Kuma's SQLite database directly. Keep backups of
`kuma.db` and prefer `--dry-run` before imports.

`--edit` only accepts supported monitor fields and rejects arbitrary database
column names.
