# Uptime Kuma CLI

Command-line helper for managing Uptime Kuma monitors by writing directly to the
SQLite database.

> **Uptime Kuma project:** this tool manages data for
> [Uptime Kuma](https://github.com/louislam/uptime-kuma), the self-hosted
> monitoring project by Louis Lam and contributors.

Write commands stop the Docker container, create a timestamped database backup,
update SQLite, then start the container again. Read commands open the database in
read-only mode and do not restart the container.

## Credits

This project is based on the original gist by `rkok`:

https://gist.github.com/rkok/86a303f0e1f1eedfe821c90c315d42f2

## Basic Usage

```sh
./uptime-kuma-cli.py --list
./uptime-kuma-cli.py --export
./uptime-kuma-cli.py --add '{"name":"site","url":"https://example.com"}'
./uptime-kuma-cli.py --pause 123
./uptime-kuma-cli.py --resume 123
./uptime-kuma-cli.py --delete 123
```

## Configuration

```sh
./uptime-kuma-cli.py \
  --db /var/lib/docker/volumes/uptime-kuma_uptime-kuma-data/_data/kuma.db \
  --container uptime-kuma \
  --default-user 1 \
  --list
```

Options:

- `--db PATH`: path to `kuma.db`.
- `--container NAME`: Docker container name.
- `--default-user ID`: default user used when creating monitors.
- `--docker-user`: run Docker as current user instead of `sudo /usr/bin/docker`.
- `--verbose`: enable debug logs.

## CSV Import

Use `--dry-run` to preview an import without stopping the container or writing to
the database.

TCP import uses this headerless format:

```txt
hostname,group,type,port
```

Example:

```txt
server1.local,LINUX,tcp,22
server2.local,LINUX
server3.local
```

Run:

```sh
./uptime-kuma-cli.py --import-csv tcp-servers.csv --csv-type tcp --dry-run
./uptime-kuma-cli.py --import-csv tcp-servers.csv --csv-type tcp
```

Push import uses this headerless format:

```txt
name,group,token
```

Example:

```txt
server1.local,PUSH,f4loBKoV6QqWyB1mt5jX8iOv439IiWQ8
server2.local,PUSH
server3.local
```

When `token` is omitted, the CLI generates a random 32-character `[a-zA-Z0-9]`
token and returns it in the JSON output. Provided tokens must also be 32
alphanumeric characters.

Run:

```sh
./uptime-kuma-cli.py --import-csv push-servers.csv --csv-type push --dry-run
./uptime-kuma-cli.py --import-csv push-servers.csv --csv-type push
```

CSV defaults can be overridden:

```sh
./uptime-kuma-cli.py --import-csv tcp-servers.csv --defaults '{"maxretries":10,"retryInterval":60}'
```

For both CSV types, if `group` is provided and does not exist, a `type=group`
monitor is created. Imported monitors receive `parent` with the group ID.

## Warning

This script manipulates Uptime Kuma's SQLite database directly. Keep backups of
`kuma.db` and prefer `--dry-run` before imports.

`--edit` only accepts supported monitor fields and rejects arbitrary database
column names.
