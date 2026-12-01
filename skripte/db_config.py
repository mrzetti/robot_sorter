import json
from pathlib import Path


_config_path = Path(__file__).with_name("db_config.local.json")
try:
    with _config_path.open(encoding="utf-8") as file:
        _config = json.load(file)
except FileNotFoundError:
    _config = {}

DB_PASSWORD = _config.get("postgres_password")


def external_db_credentials():
    if "external_db" not in _config:
        raise RuntimeError(f"Configure external_db in {_config_path.name}")
    return _config["external_db"]
