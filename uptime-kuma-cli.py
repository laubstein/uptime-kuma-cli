#!/usr/bin/env python3
"""
uptime-kuma-cli.py — Manage Uptime Kuma monitors via direct SQLite DB manipulation.

Workflow: stop container → write DB → start container.
Reads (--list, --export) do NOT stop/start the container — DB is opened read-only.

Usage:
  python3 uptime-kuma-cli.py --list
  python3 uptime-kuma-cli.py --add '{"name": "[vps01] foo.nl", "url": "https://foo.nl"}'
  python3 uptime-kuma-cli.py --batch-add '[{"name": "[vps01] foo.nl", "url": "https://foo.nl"}, ...]'
  python3 uptime-kuma-cli.py --delete <monitorID>
  python3 uptime-kuma-cli.py --delete-name "[vps01] foo.nl"
  python3 uptime-kuma-cli.py --batch-delete '[<id>, <id>, ...]'
  python3 uptime-kuma-cli.py --pause <monitorID>
  python3 uptime-kuma-cli.py --resume <monitorID>
  python3 uptime-kuma-cli.py --edit <monitorID> --json '{"name": "New Name"}'
  python3 uptime-kuma-cli.py --export            # dump all monitors as JSON
  python3 uptime-kuma-cli.py --import file.json  # import monitors from JSON file
  python3 uptime-kuma-cli.py --import-csv servers.txt --csv-type tcp --defaults '{"maxretries": 10}'
  # TCP CSV columns: hostname,group,type,port
  # Push CSV columns: name,group,token
"""

import sys
import json
import os
import argparse
import csv
import logging
import secrets
import shutil
import sqlite3
import string
import subprocess
import time
from types import SimpleNamespace

# ---------------------------------------------------------------------------
# Logging
# ---------------------------------------------------------------------------
log = logging.getLogger("kuma-cli")
log.setLevel(logging.WARNING)
_handler = logging.StreamHandler(sys.stderr)
_handler.setFormatter(logging.Formatter("[%(asctime)s.%(msecs)03d] %(levelname)s %(message)s", datefmt="%H:%M:%S"))
log.addHandler(_handler)

# ---------------------------------------------------------------------------
# Config
# ---------------------------------------------------------------------------
KUMA_DB = "/var/lib/docker/volumes/uptime-kuma_uptime-kuma-data/_data/kuma.db"
CONTAINER_NAME = "uptime-kuma"
DEFAULT_USER_ID = 1  # Uptime Kuma's default user ID
DOCKER_CMD = ["sudo", "/usr/bin/docker"]
CSV_IMPORT_DEFAULTS = {
    "type": "tcp",
    "port": 22,
    "maxretries": 10,
}
EDIT_FIELD_MAP = {
    "name": "name",
    "url": "url",
    "active": "active",
    "interval": "interval",
    "type": "type",
    "maxretries": "maxretries",
    "ignoreTls": "ignore_tls",
    "upsideDown": "upside_down",
    "maxredirects": "maxredirects",
    "retryInterval": "retry_interval",
    "resendInterval": "resend_interval",
    "method": "method",
    "hostname": "hostname",
    "port": "port",
    "keyword": "keyword",
    "description": "description",
    "parent": "parent",
}


def apply_runtime_config(args):
    global KUMA_DB, CONTAINER_NAME, DEFAULT_USER_ID, DOCKER_CMD

    KUMA_DB = args.db
    CONTAINER_NAME = args.container
    DEFAULT_USER_ID = args.default_user
    DOCKER_CMD = ["docker"] if args.docker_user else ["sudo", "/usr/bin/docker"]
    log.setLevel(logging.DEBUG if args.verbose else logging.WARNING)


def backup_db():
    if not os.path.exists(KUMA_DB):
        raise FileNotFoundError(f"DB not found: {KUMA_DB}")
    timestamp = time.strftime("%Y%m%d-%H%M%S")
    backup_path = f"{KUMA_DB}.bak-{timestamp}"
    shutil.copy2(KUMA_DB, backup_path)
    log.debug(f"Backup created: {backup_path}")
    return backup_path


# ---------------------------------------------------------------------------
# Docker helpers
# ---------------------------------------------------------------------------

def docker_stop():
    log.debug(f"Stopping container '{CONTAINER_NAME}'...")
    result = subprocess.run(
        [*DOCKER_CMD, "stop", CONTAINER_NAME],
        capture_output=True, text=True
    )
    if result.returncode != 0:
        print(f"ERROR: Failed to stop container: {result.stderr.strip()}", file=sys.stderr)
        sys.exit(1)
    # Brief pause to ensure DB is fully flushed
    time.sleep(1)
    log.debug("Container stopped.")


def docker_start():
    log.debug(f"Starting container '{CONTAINER_NAME}'...")
    result = subprocess.run(
        [*DOCKER_CMD, "start", CONTAINER_NAME],
        capture_output=True, text=True
    )
    if result.returncode != 0:
        print(f"ERROR: Failed to start container: {result.stderr.strip()}", file=sys.stderr)
        sys.exit(1)
    log.debug("Container started.")


class ContainerPaused:
    """Context manager: stops container on enter, starts on exit (even on error)."""
    def __enter__(self):
        docker_stop()
        try:
            self.backup_path = backup_db()
        except Exception:
            docker_start()
            raise
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        docker_start()
        return False  # don't suppress exceptions


# ---------------------------------------------------------------------------
# DB helpers
# ---------------------------------------------------------------------------

def open_db(readonly=False):
    if readonly:
        conn = sqlite3.connect(f"file:{KUMA_DB}?mode=ro", uri=True)
    else:
        conn = sqlite3.connect(KUMA_DB)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    return conn


def get_all_monitors(conn):
    cur = conn.execute(
        "SELECT id, name, url, active, type, interval, parent FROM monitor ORDER BY name"
    )
    return [dict(row) for row in cur.fetchall()]


# ---------------------------------------------------------------------------
# Monitor payload builder
# ---------------------------------------------------------------------------

def build_monitor_row(payload):
    """Map user-supplied dict to DB column values."""
    monitor_type = payload.get("type", "http").lower()
    type_map = {"https": "http", "tcp": "port"}
    monitor_type = type_map.get(monitor_type, monitor_type)

    accepted = payload.get("accepted_statuscodes", ["200-299"])

    return {
        "name": payload["name"],
        "active": int(payload.get("active", True)),
        "user_id": payload.get("user_id", DEFAULT_USER_ID),
        "interval": payload.get("interval", 60),
        "url": payload.get("url", ""),
        "type": monitor_type,
        "maxretries": payload.get("maxretries", 3),
        "ignore_tls": int(payload.get("ignoreTls", False)),
        "upside_down": int(payload.get("upsideDown", False)),
        "maxredirects": payload.get("maxredirects", 10),
        "accepted_statuscodes_json": json.dumps(accepted),
        "dns_resolve_type": payload.get("dns_resolve_type", "A"),
        "dns_resolve_server": payload.get("dns_resolve_server", "1.1.1.1"),
        "retry_interval": payload.get("retryInterval", 60),
        "resend_interval": payload.get("resendInterval", 0),
        "method": payload.get("method", "GET"),
        "hostname": payload.get("hostname"),
        "port": payload.get("port"),
        "keyword": payload.get("keyword"),
        "body": payload.get("body"),
        "headers": payload.get("headers"),
        "basic_auth_user": payload.get("basic_auth_user"),
        "basic_auth_pass": payload.get("basic_auth_pass"),
        "description": payload.get("description"),
        "parent": payload.get("parent"),
        "push_token": payload.get("push_token"),
    }


# ---------------------------------------------------------------------------
# DB operations
# ---------------------------------------------------------------------------

def insert_monitor(conn, payload):
    """Insert one monitor payload and return its new ID."""
    row = build_monitor_row(payload)
    columns = [k for k, v in row.items() if v is not None]
    placeholders = ", ".join("?" for _ in columns)
    values = [row[k] for k in columns]
    sql = f"INSERT INTO monitor ({', '.join(columns)}) VALUES ({placeholders})"
    cur = conn.execute(sql, values)
    return cur.lastrowid, row


def delete_monitor_dependencies(conn, monitor_id):
    """Delete rows tied to a monitor before deleting the monitor itself."""
    conn.execute("DELETE FROM monitor_notification WHERE monitor_id = ?", (monitor_id,))
    conn.execute("DELETE FROM monitor_tag WHERE monitor_id = ?", (monitor_id,))
    conn.execute("DELETE FROM monitor_group WHERE monitor_id = ?", (monitor_id,))
    conn.execute("DELETE FROM heartbeat WHERE monitor_id = ?", (monitor_id,))


def delete_monitor(conn, monitor_id):
    """Delete a monitor and its dependent rows. Return affected monitor rows."""
    delete_monitor_dependencies(conn, monitor_id)
    cur = conn.execute("DELETE FROM monitor WHERE id = ?", (monitor_id,))
    return cur.rowcount


def get_monitor_id_by_name(conn, name):
    row = get_monitor_by_name(conn, name)
    return row["id"] if row else None


def get_monitor_by_name(conn, name):
    cur = conn.execute("SELECT id, name, type FROM monitor WHERE name = ?", (name,))
    return cur.fetchone()


def get_existing_monitor_names(conn):
    return {r["name"] for r in conn.execute("SELECT name FROM monitor").fetchall()}


def ensure_group_monitor(conn, name):
    """Return a group monitor ID, creating the group when missing."""
    row = get_monitor_by_name(conn, name)
    if row:
        if row["type"] != "group":
            raise ValueError(f"Existing monitor is not a group: {name}")
        return row["id"], False

    group_id, _ = insert_monitor(conn, {
        "name": name,
        "type": "group",
        "active": True,
        "url": "",
        "maxretries": 0,
    })
    return group_id, True


def update_monitor(conn, monitor_id, updates):
    """Apply column updates to one monitor. Return affected monitor rows."""
    set_clause = ", ".join(f"{col} = ?" for col in updates)
    values = list(updates.values()) + [monitor_id]
    cur = conn.execute(f"UPDATE monitor SET {set_clause} WHERE id = ?", values)
    return cur.rowcount


# ---------------------------------------------------------------------------
# CSV import helpers
# ---------------------------------------------------------------------------

def generate_push_token():
    alphabet = string.ascii_letters + string.digits
    return "".join(secrets.choice(alphabet) for _ in range(32))


def validate_push_token(token, line_no):
    if len(token) != 32 or any(ch not in string.ascii_letters + string.digits for ch in token):
        raise ValueError(f"line {line_no}: token must be 32 characters [a-zA-Z0-9]")


def parse_defaults(raw):
    defaults = dict(CSV_IMPORT_DEFAULTS)
    if not raw:
        return defaults
    try:
        supplied = json.loads(raw)
    except json.JSONDecodeError as e:
        raise ValueError(f"Invalid defaults JSON: {e}") from e
    if not isinstance(supplied, dict):
        raise ValueError("Invalid defaults JSON: expected object")
    supplied.pop("name", None)
    supplied.pop("hostname", None)
    supplied.pop("parent", None)
    defaults.update(supplied)
    return defaults


def parse_int(value, field, line_no):
    try:
        return int(value)
    except (TypeError, ValueError) as e:
        raise ValueError(f"line {line_no}: invalid {field}: {value}") from e


def build_tcp_csv_payload(row, defaults, line_no):
    values = [value.strip() for value in row]
    if len(values) > 4:
        raise ValueError(f"line {line_no}: expected up to 4 columns")

    hostname = values[0] if values else ""
    if not hostname:
        raise ValueError(f"line {line_no}: hostname is required")

    group_name = values[1] if len(values) > 1 and values[1] else None
    monitor_type = values[2] if len(values) > 2 and values[2] else defaults.get("type", "tcp")
    port = values[3] if len(values) > 3 and values[3] else defaults.get("port", 22)
    port = parse_int(port, "port", line_no)
    monitor_name = f"{hostname} ({monitor_type.upper()}/{port})"

    payload = dict(defaults)
    payload.update({
        "name": monitor_name,
        "hostname": hostname,
        "type": monitor_type,
        "port": port,
    })
    return payload, group_name


def build_push_csv_payload(row, defaults, line_no):
    values = [value.strip() for value in row]
    if len(values) > 3:
        raise ValueError(f"line {line_no}: expected up to 3 columns")

    base_name = values[0] if values else ""
    if not base_name:
        raise ValueError(f"line {line_no}: name is required")

    group_name = values[1] if len(values) > 1 and values[1] else None
    token = values[2] if len(values) > 2 and values[2] else generate_push_token()
    validate_push_token(token, line_no)
    monitor_name = f"{base_name} (PUSH)"

    payload = {k: v for k, v in defaults.items() if k not in ("hostname", "port")}
    payload.update({
        "name": monitor_name,
        "type": "push",
        "push_token": token,
    })
    return payload, group_name


def build_csv_payload(row, defaults, line_no, csv_type):
    if csv_type == "tcp":
        return build_tcp_csv_payload(row, defaults, line_no)
    if csv_type == "push":
        return build_push_csv_payload(row, defaults, line_no)
    raise ValueError(f"Unsupported csv type: {csv_type}")


def parse_csv_import_file(path, defaults, csv_type):
    monitors = []
    failed = []
    with open(path, newline="") as f:
        reader = csv.reader(f)
        for line_no, row in enumerate(reader, start=1):
            if not row or all(not value.strip() for value in row):
                continue
            try:
                payload, group_name = build_csv_payload(row, defaults, line_no, csv_type)
                monitors.append({"payload": payload, "group": group_name, "line": line_no})
            except ValueError as e:
                failed.append({"line": line_no, "ok": False, "error": str(e)})
    return monitors, failed


def build_csv_import_plan(conn, monitors, initial_results):
    existing_names = get_existing_monitor_names(conn)
    results = list(initial_results)
    actions = []
    skipped = 0
    failed = len(results)
    planned_groups = set()

    for item in monitors:
        payload = item["payload"]
        group_name = item["group"]
        line_no = item["line"]
        name = payload["name"]

        if name in existing_names:
            skipped += 1
            results.append({
                "line": line_no,
                "name": name,
                "ok": True,
                "skipped": True,
                "reason": "already exists",
            })
            continue

        try:
            parent = None
            group_created = False
            if group_name:
                row = get_monitor_by_name(conn, group_name)
                if row:
                    if row["type"] != "group":
                        raise ValueError(f"Existing monitor is not a group: {group_name}")
                    parent = row["id"]
                elif group_name in planned_groups:
                    parent = None
                else:
                    group_created = True
                    planned_groups.add(group_name)

            actions.append({
                "item": item,
                "parent": parent,
                "createGroup": group_created,
            })
            result = {
                "line": line_no,
                "name": name,
                "ok": True,
                "planned": True,
                "group": group_name,
                "parent": parent,
                "createGroup": group_created,
            }
            if payload.get("push_token"):
                result["pushToken"] = payload["push_token"]
            results.append(result)
            existing_names.add(name)
        except Exception as e:
            failed += 1
            results.append({
                "line": line_no,
                "name": name,
                "ok": False,
                "group": group_name,
                "error": str(e),
            })

    return actions, results, skipped, failed, len(planned_groups)


# ---------------------------------------------------------------------------
# Commands
# ---------------------------------------------------------------------------

def cmd_list(args):
    """List all monitors (read-only, container stays up)."""
    conn = open_db(readonly=True)
    monitors = get_all_monitors(conn)
    conn.close()
    out = [
        {
            "id": m["id"],
            "name": m["name"],
            "url": m["url"],
            "active": bool(m["active"]),
            "type": m["type"],
            "parent": m["parent"],
        }
        for m in monitors
    ]
    print(json.dumps(out))


def cmd_export(args):
    """Export all monitors as full JSON (read-only)."""
    conn = open_db(readonly=True)
    cur = conn.execute("SELECT * FROM monitor ORDER BY id")
    rows = [dict(row) for row in cur.fetchall()]
    conn.close()
    print(json.dumps(rows, indent=2))


def cmd_add(args):
    raw = args.json or sys.stdin.read().strip()
    if not raw:
        print("ERROR: No input provided", file=sys.stderr)
        sys.exit(1)
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError as e:
        print(f"ERROR: Invalid JSON: {e}", file=sys.stderr)
        sys.exit(1)
    if not payload.get("name"):
        print("ERROR: 'name' is required", file=sys.stderr)
        sys.exit(1)

    with ContainerPaused():
        conn = open_db(readonly=False)
        new_id, row = insert_monitor(conn, payload)
        conn.commit()
        conn.close()

    out = {"ok": True, "monitorID": new_id, "name": row["name"], "url": row.get("url", "")}
    print(json.dumps(out))


def cmd_batch_add(args):
    """Add multiple monitors in one container stop/start cycle."""
    raw = args.json or sys.stdin.read().strip()
    if not raw:
        print("ERROR: No input provided", file=sys.stderr)
        sys.exit(1)
    try:
        monitors = json.loads(raw)
    except json.JSONDecodeError as e:
        print(f"ERROR: Invalid JSON: {e}", file=sys.stderr)
        sys.exit(1)
    if not isinstance(monitors, list) or not monitors:
        print("ERROR: Expected a non-empty JSON array", file=sys.stderr)
        sys.exit(1)

    results = []
    added = 0
    failed = 0

    with ContainerPaused():
        conn = open_db(readonly=False)
        for m in monitors:
            if not m.get("name"):
                log.warning(f"Skipping entry without 'name': {m}")
                failed += 1
                results.append({"name": m.get("name", "?"), "ok": False, "error": "missing name"})
                continue
            try:
                new_id, row = insert_monitor(conn, m)
                results.append({"name": m["name"], "url": m.get("url", ""), "ok": True, "monitorID": new_id})
                added += 1
                log.debug(f"Inserted '{m['name']}' → id={new_id}")
            except Exception as e:
                log.error(f"Failed to insert '{m.get('name', '?')}': {e}")
                failed += 1
                results.append({"name": m.get("name", "?"), "url": m.get("url", ""), "ok": False, "error": str(e)})
        conn.commit()
        conn.close()

    out = {"ok": failed == 0, "added": added, "failed": failed, "results": results}
    print(json.dumps(out))
    if failed > 0:
        sys.exit(1)


def cmd_delete(args):
    monitor_id = int(args.id)
    with ContainerPaused():
        conn = open_db(readonly=False)
        delete_monitor(conn, monitor_id)
        conn.commit()
        conn.close()
    print(json.dumps({"ok": True, "deleted": monitor_id}))


def cmd_delete_name(args):
    """Delete a monitor by exact name (useful when ID is unknown)."""
    name = args.name
    with ContainerPaused():
        conn = open_db(readonly=False)
        monitor_id = get_monitor_id_by_name(conn, name)
        if monitor_id is None:
            conn.close()
            print(json.dumps({"ok": False, "error": f"Monitor not found: {name}"}))
            sys.exit(1)
        delete_monitor(conn, monitor_id)
        conn.commit()
        conn.close()
    print(json.dumps({"ok": True, "deleted": monitor_id, "name": name}))


def cmd_batch_delete(args):
    """Delete multiple monitors by ID in one container stop/start cycle."""
    raw = args.json or sys.stdin.read().strip()
    try:
        ids = json.loads(raw)
    except json.JSONDecodeError as e:
        print(f"ERROR: Invalid JSON: {e}", file=sys.stderr)
        sys.exit(1)
    if not isinstance(ids, list):
        print("ERROR: Expected a JSON array of IDs", file=sys.stderr)
        sys.exit(1)

    deleted = []
    failed = []
    with ContainerPaused():
        conn = open_db(readonly=False)
        for mid in ids:
            try:
                mid = int(mid)
                delete_monitor(conn, mid)
                deleted.append(mid)
            except Exception as e:
                log.error(f"Failed to delete id={mid}: {e}")
                failed.append({"id": mid, "error": str(e)})
        conn.commit()
        conn.close()

    out = {"ok": len(failed) == 0, "deleted": deleted, "failed": failed}
    print(json.dumps(out))
    if failed:
        sys.exit(1)


def cmd_pause(args):
    monitor_id = int(args.id)
    with ContainerPaused():
        conn = open_db(readonly=False)
        update_monitor(conn, monitor_id, {"active": 0})
        conn.commit()
        conn.close()
    print(json.dumps({"ok": True, "paused": monitor_id}))


def cmd_resume(args):
    monitor_id = int(args.id)
    with ContainerPaused():
        conn = open_db(readonly=False)
        update_monitor(conn, monitor_id, {"active": 1})
        conn.commit()
        conn.close()
    print(json.dumps({"ok": True, "resumed": monitor_id}))


def cmd_edit(args):
    monitor_id = int(args.id)
    try:
        payload = json.loads(args.json)
    except json.JSONDecodeError as e:
        print(f"ERROR: Invalid JSON: {e}", file=sys.stderr)
        sys.exit(1)

    updates = {}
    invalid = []
    for user_key, val in payload.items():
        db_col = EDIT_FIELD_MAP.get(user_key)
        if db_col is None:
            invalid.append(user_key)
            continue
        if isinstance(val, bool):
            val = int(val)
        updates[db_col] = val

    if invalid:
        print(f"ERROR: Unsupported edit fields: {', '.join(sorted(invalid))}", file=sys.stderr)
        sys.exit(1)

    if not updates:
        print("ERROR: No valid fields to update", file=sys.stderr)
        sys.exit(1)

    with ContainerPaused():
        conn = open_db(readonly=False)
        update_monitor(conn, monitor_id, updates)
        conn.commit()
        conn.close()

    print(json.dumps({"ok": True, "monitorID": monitor_id, "updated": updates}))


def cmd_import(args):
    """Import monitors from a JSON file (same format as --export)."""
    if not os.path.exists(args.file):
        print(f"ERROR: File not found: {args.file}", file=sys.stderr)
        sys.exit(1)
    with open(args.file) as f:
        monitors = json.load(f)
    if not isinstance(monitors, list):
        print("ERROR: Expected a JSON array", file=sys.stderr)
        sys.exit(1)

    added = 0
    skipped = 0
    failed = 0

    with ContainerPaused():
        conn = open_db(readonly=False)
        existing_names = {r["name"] for r in conn.execute("SELECT name FROM monitor").fetchall()}
        for m in monitors:
            if m.get("name") in existing_names:
                log.debug(f"Skipping existing: {m['name']}")
                skipped += 1
                continue
            try:
                insert_monitor(conn, m)
                added += 1
            except Exception as e:
                log.error(f"Failed to import '{m.get('name', '?')}': {e}")
                failed += 1
        conn.commit()
        conn.close()

    print(json.dumps({"ok": failed == 0, "added": added, "skipped": skipped, "failed": failed}))


def cmd_import_csv(args):
    """Import monitors from a comma-separated TCP or push monitor file."""
    if not os.path.exists(args.file):
        print(f"ERROR: File not found: {args.file}", file=sys.stderr)
        sys.exit(1)
    try:
        defaults = parse_defaults(args.defaults)
    except ValueError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        sys.exit(1)

    monitors, results = parse_csv_import_file(args.file, defaults, args.csv_type)
    conn = open_db(readonly=True)
    actions, plan_results, skipped, failed, planned_groups = build_csv_import_plan(conn, monitors, results)
    conn.close()

    if args.dry_run:
        out = {
            "ok": failed == 0,
            "dryRun": True,
            "planned": len(actions),
            "skipped": skipped,
            "failed": failed,
            "groupsPlanned": planned_groups,
            "results": plan_results,
        }
        print(json.dumps(out))
        if failed:
            sys.exit(1)
        return

    added = 0
    groups_created = 0
    results = [r for r in plan_results if not r.get("planned")]

    if actions:
        with ContainerPaused():
            conn = open_db(readonly=False)
            for action in actions:
                item = action["item"]
                payload = item["payload"]
                group_name = item["group"]
                line_no = item["line"]
                name = payload["name"]

                try:
                    parent = action["parent"]
                    if group_name:
                        parent, created = ensure_group_monitor(conn, group_name)
                        if created:
                            groups_created += 1
                        payload["parent"] = parent

                    monitor_id, _ = insert_monitor(conn, payload)
                    added += 1
                    result = {
                        "line": line_no,
                        "name": name,
                        "ok": True,
                        "monitorID": monitor_id,
                        "group": group_name,
                        "parent": parent,
                    }
                    if payload.get("push_token"):
                        result["pushToken"] = payload["push_token"]
                    results.append(result)
                except Exception as e:
                    failed += 1
                    results.append({
                        "line": line_no,
                        "name": name,
                        "ok": False,
                        "group": group_name,
                        "error": str(e),
                    })
            conn.commit()
            conn.close()

    out = {
        "ok": failed == 0,
        "added": added,
        "skipped": skipped,
        "failed": failed,
        "groupsCreated": groups_created,
        "results": results,
    }
    print(json.dumps(out))
    if failed:
        sys.exit(1)


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main():
    parser = argparse.ArgumentParser(
        description="Uptime Kuma CLI — direct SQLite DB manipulation (stop→write→start)"
    )

    # Keep legacy flat flags for backwards compatibility
    parser.add_argument("--db", default=KUMA_DB, metavar="PATH")
    parser.add_argument("--container", default=CONTAINER_NAME, metavar="NAME")
    parser.add_argument("--default-user", dest="default_user", default=DEFAULT_USER_ID, type=int, metavar="ID")
    parser.add_argument("--docker-user", action="store_true")
    parser.add_argument("--list", action="store_true")
    parser.add_argument("--export", action="store_true")
    parser.add_argument("--add", dest="add_json", metavar="JSON", nargs="?", const="")
    parser.add_argument("--batch-add", dest="batch_json", metavar="JSON", nargs="?", const="")
    parser.add_argument("--delete", dest="delete_id", metavar="ID")
    parser.add_argument("--delete-name", dest="delete_name", metavar="NAME")
    parser.add_argument("--batch-delete", dest="batch_delete_json", metavar="JSON", nargs="?", const="")
    parser.add_argument("--pause", dest="pause_id", metavar="ID")
    parser.add_argument("--resume", dest="resume_id", metavar="ID")
    parser.add_argument("--edit", dest="edit_id", metavar="ID")
    parser.add_argument("--import", dest="import_file", metavar="FILE")
    parser.add_argument("--import-csv", dest="import_csv_file", metavar="FILE")
    parser.add_argument("--csv-type", choices=("tcp", "push"), default="tcp")
    parser.add_argument("--defaults", dest="defaults_json", metavar="JSON")
    parser.add_argument("--json", dest="json_payload", metavar="JSON")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--verbose", action="store_true")

    args = parser.parse_args()
    apply_runtime_config(args)

    if args.list:
        cmd_list(args)
    elif args.export:
        cmd_export(args)
    elif args.add_json is not None:
        cmd_add(SimpleNamespace(json=args.add_json or args.json_payload))
    elif args.batch_json is not None:
        cmd_batch_add(SimpleNamespace(json=args.batch_json or args.json_payload))
    elif args.delete_id:
        cmd_delete(SimpleNamespace(id=args.delete_id))
    elif args.delete_name:
        cmd_delete_name(SimpleNamespace(name=args.delete_name))
    elif args.batch_delete_json is not None:
        cmd_batch_delete(SimpleNamespace(json=args.batch_delete_json or args.json_payload))
    elif args.pause_id:
        cmd_pause(SimpleNamespace(id=args.pause_id))
    elif args.resume_id:
        cmd_resume(SimpleNamespace(id=args.resume_id))
    elif args.edit_id:
        if not args.json_payload:
            print("ERROR: --edit requires --json", file=sys.stderr)
            sys.exit(1)
        cmd_edit(SimpleNamespace(id=args.edit_id, json=args.json_payload))
    elif args.import_file:
        cmd_import(SimpleNamespace(file=args.import_file))
    elif args.import_csv_file:
        cmd_import_csv(SimpleNamespace(
            file=args.import_csv_file,
            defaults=args.defaults_json,
            dry_run=args.dry_run,
            csv_type=args.csv_type,
        ))
    else:
        parser.print_help()


if __name__ == "__main__":
    main()
