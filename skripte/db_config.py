import json
import os
from pathlib import Path

import psycopg2


_config_path = Path(__file__).with_name("db_config.local.json")
try:
    with _config_path.open(encoding="utf-8") as file:
        _config = json.load(file)
except FileNotFoundError:
    _config = {}

DB_PASSWORD = _config.get("postgres_password", os.getenv("PGPASSWORD", "password"))
DB_HOST = os.getenv("PGHOST", "localhost")
DB_PORT = os.getenv("PGPORT", "5431")
DB_NAME = os.getenv("PGDATABASE", "robosim")
DB_USER = os.getenv("PGUSER", "postgres")


def connect_postgres():
    return psycopg2.connect(
        host=DB_HOST, port=DB_PORT, dbname=DB_NAME,
        user=DB_USER, password=DB_PASSWORD, connect_timeout=5,
    )


def external_db_credentials():
    if "external_db" not in _config:
        raise RuntimeError(f"Configure external_db in {_config_path.name}")
    return _config["external_db"]


def check_postgres():
    print(f"[DB] Prüfe {DB_HOST}:{DB_PORT}, Datenbank {DB_NAME}, Benutzer {DB_USER} ...")
    try:
        conn = connect_postgres()
    except psycopg2.Error as error:
        print(f"[DB] Verbindung fehlgeschlagen: {error}")
        return 1
    conn.close()
    print("[DB] Verbindung erfolgreich.")
    return 0


if __name__ == "__main__":
    raise SystemExit(check_postgres())
