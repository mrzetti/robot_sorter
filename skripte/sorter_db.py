"""Datenbank für die Teststand-Steuerung und die lokale Auftragswarteschlange."""

import os
import sqlite3
from contextlib import closing, contextmanager
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
APP_DATA_DIR = Path(os.getenv("LOCALAPPDATA") or Path.home() / ".local/share") / "RobotSorter"
DEFAULT_SQLITE_PATH = APP_DATA_DIR / "robosim.sqlite3"
DB_BACKEND = os.getenv("ROBOSIM_DB_BACKEND", "postgres").strip().lower()
SQLITE = DB_BACKEND == "sqlite"
PARAM = "?" if SQLITE else "%s"
FIELD_COMMANDS = tuple(f"Feld_{number}" for number in range(1, 13))
GRID_COLUMNS = '"Würfel" VARCHAR(20), "Feld" INTEGER'


def sqlite_path(setting=None):
    if setting is None:
        setting = os.getenv("ROBOSIM_SQLITE_PATH", "")
    return (ROOT / Path(setting or DEFAULT_SQLITE_PATH).expanduser()).resolve()


def connect_sqlite(path, *, mode="rw", timeout=5):
    if mode == "rwc":
        path.parent.mkdir(parents=True, exist_ok=True)
    return sqlite3.connect(f"{path.as_uri()}?mode={mode}", uri=True, timeout=timeout)


def connect_database():
    if SQLITE:
        return connect_sqlite(sqlite_path())
    if DB_BACKEND == "postgres":
        from db_config import connect_postgres

        return connect_postgres()
    raise ValueError(f"Unbekannter ROBOSIM_DB_BACKEND: {DB_BACKEND!r}")


@contextmanager
def database_cursor():
    conn = connect_database()
    with closing(conn), conn, closing(conn.cursor()) as cursor:
        yield cursor


def create_tables(cursor, *, sqlite):
    id_type = "INTEGER" if sqlite else "SERIAL"
    command_id = "id INTEGER PRIMARY KEY," if sqlite else ""
    cursor.execute(f"""
        CREATE TABLE IF NOT EXISTS container_order (
            id {id_type} PRIMARY KEY,
            timestamp TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            red INTEGER, green INTEGER, blue INTEGER, yellow INTEGER
        )
    """)
    cursor.execute(f"""
        CREATE TABLE IF NOT EXISTS commands (
            {command_id}
            command VARCHAR(255),
            completed BOOLEAN DEFAULT FALSE,
            time VARCHAR(50)
        )
    """)


def check_sqlite_schema(cursor):
    cursor.execute('SELECT id, command, completed, commands."time" FROM commands LIMIT 0')
    cursor.execute('SELECT cube_init."Würfel", cube_init."Feld" FROM cube_init LIMIT 0')
    cursor.execute("SELECT id, timestamp, red, green, blue, yellow FROM container_order LIMIT 0")


def init_sqlite(cursor):
    cursor.execute("BEGIN IMMEDIATE")
    create_tables(cursor, sqlite=True)
    cursor.execute(f"CREATE TABLE IF NOT EXISTS cube_init ({GRID_COLUMNS})")
    check_sqlite_schema(cursor)


def init_db():
    if SQLITE:
        path = sqlite_path()
        print(f"[DB] SQLite: {path}")
        conn = connect_sqlite(path, mode="rwc")
        with closing(conn), conn, closing(conn.cursor()) as cursor:
            init_sqlite(cursor)
    else:
        with database_cursor() as cursor:
            create_tables(cursor, sqlite=False)
    print("[DB] Tabellen bereit")


def enqueue_field(field, path):
    if field not in FIELD_COMMANDS:
        raise ValueError(f"Ungültiger Feld-Auftrag: {field}")
    # Keep the GUI responsive if another process is holding the write lock.
    conn = connect_sqlite(path, mode="rwc", timeout=0.25)
    with closing(conn), conn, closing(conn.cursor()) as cursor:
        init_sqlite(cursor)
        cursor.execute(
            'INSERT INTO commands (command, "time") VALUES (?, CURRENT_TIMESTAMP)',
            (field,),
        )
        return cursor.lastrowid


def _insert_command(cursor, command):
    cursor.execute(
        f'INSERT INTO commands (command, completed, "time") VALUES ({PARAM}, FALSE, CURRENT_TIMESTAMP)',
        (command,),
    )


def insert_command(command):
    try:
        with database_cursor() as cursor:
            _insert_command(cursor, command)
        print(f"[DB] Command eingefuegt: {command}")
    except Exception as error:
        print(f"[DB] INSERT Fehler: {error}")


def save_container_order(order_dict):
    try:
        conn = connect_database()
    except Exception as error:
        print(f"[DB] Verbindung fehlgeschlagen: {error}")
        return
    with closing(conn), conn, closing(conn.cursor()) as cursor:
        cursor.execute(
            f"INSERT INTO container_order (red, green, blue, yellow) VALUES ({PARAM}, {PARAM}, {PARAM}, {PARAM})",
            tuple(order_dict.get(color) for color in ("red", "green", "blue", "yellow")),
        )
    print(f"[DB] Container-Reihenfolge gespeichert: {order_dict}")


def fetch_next_field_command():
    try:
        with database_cursor() as cursor:
            if SQLITE:
                placeholders = ", ".join("?" for _ in FIELD_COMMANDS)
                cursor.execute(f"""
                    SELECT command, id FROM commands
                    WHERE command IN ({placeholders}) AND completed = FALSE
                    ORDER BY id ASC LIMIT 1
                """, FIELD_COMMANDS)
            else:
                cursor.execute("""
                    SELECT command, "time" FROM commands
                    WHERE command ~ '^Feld_[0-9]+$' AND completed = FALSE
                    ORDER BY "time" ASC LIMIT 1
                """)
            return cursor.fetchone() or (None, None)
    except Exception as error:
        print(f"[DB] Poll-Fehler: {error}")
        return None, None


def mark_command_completed(command, key):
    try:
        with database_cursor() as cursor:
            if SQLITE:
                cursor.execute(
                    "UPDATE commands SET completed = TRUE WHERE id = ? AND completed = FALSE",
                    (key,),
                )
                if cursor.rowcount != 1:
                    raise RuntimeError(f"Offener SQLite-Auftrag #{key} wurde nicht gefunden.")
            else:
                cursor.execute("""
                    UPDATE commands SET completed = TRUE
                    WHERE command = %s AND "time" = %s AND completed = FALSE
                """, (command, key))
        print(f"[DB] Command '{command}' als erledigt markiert")
    except Exception as error:
        if SQLITE:
            raise RuntimeError(f"SQLite-Auftrag #{key} konnte nicht abgeschlossen werden: {error}") from error
        print(f"[DB] UPDATE Fehler: {error}")


def fetch_grid_color(feld):
    try:
        with database_cursor() as cursor:
            table = "cube_init" if SQLITE else "public.cube_init"
            cursor.execute(f'SELECT "Würfel" FROM {table} WHERE "Feld" = {PARAM}',
                           (int(feld.removeprefix("Feld_")),))
            row = cursor.fetchone()
            return row[0] if row else None
    except Exception as error:
        print(f"[DB] cube_init Lesefehler: {error}")
        return None


def write_cube_init(results):
    with database_cursor() as cursor:
        table = "cube_init" if SQLITE else "public.cube_init"
        if SQLITE:
            cursor.execute("DELETE FROM cube_init")
        else:
            cursor.execute("DROP TABLE IF EXISTS public.cube_init")
            cursor.execute(f"CREATE TABLE public.cube_init ({GRID_COLUMNS})")
        cursor.executemany(
            f'INSERT INTO {table} ("Würfel", "Feld") VALUES ({PARAM}, {PARAM})',
            [(row["Wuerfel"], row["Feld"]) for row in results],
        )
        if SQLITE:
            _insert_command(cursor, "update cube_init")
    print(f"[GRID] cube_init geschrieben ({len(results)} Zeilen)")
    if not SQLITE:
        insert_command("update cube_init")


def check_database():
    if DB_BACKEND == "postgres":
        from db_config import check_postgres

        return check_postgres()
    if not SQLITE:
        print(f"[DB] Unbekannter ROBOSIM_DB_BACKEND: {DB_BACKEND!r}")
        return 1

    try:
        path = sqlite_path()
        print(f"[DB] Prüfe SQLite-Datei: {path}")
        if not path.exists():
            print("[DB] Noch keine SQLite-Datenbank. Sie wird beim ersten Auftrag "
                  "oder beim Start der Steuerung angelegt.")
            return 1
        with closing(connect_sqlite(path, mode="ro")) as conn, closing(conn.cursor()) as cursor:
            check_sqlite_schema(cursor)
    except (OSError, sqlite3.Error, ValueError) as error:
        print(f"[DB] SQLite-Prüfung fehlgeschlagen: {error}")
        return 1
    print("[DB] SQLite-Datenbank lesbar, Tabellen vorhanden.")
    return 0


if __name__ == "__main__":
    raise SystemExit(check_database())
