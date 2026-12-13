"""Freeze the public SQLite DDL from the ORM without opening a project DB."""
from pathlib import Path
import argparse

from sqlalchemy import create_engine
from mathbank.database import Base
from mathbank.db_migrations import LATEST_SCHEMA_VERSION, REQUIRED_TABLES

DDL = Path(__file__).resolve().parents[1] / "crates/storage/src/schema16.sql"


def render():
    engine = create_engine("sqlite://")
    try:
        Base.metadata.create_all(engine)
        with engine.connect() as db:
            statements = db.exec_driver_sql(
                "SELECT type,name,sql FROM sqlite_schema WHERE sql IS NOT NULL "
                "AND type IN ('table','index') ORDER BY type DESC,name"
            ).all()
        assert LATEST_SCHEMA_VERSION == 16
        assert {row.name for row in statements if row.type == "table"} == REQUIRED_TABLES
        return "\n\n".join(
            "\n".join(line.expandtabs(4).rstrip() for line in statement.sql.splitlines()) + ";"
            for statement in statements
        ) + "\n"
    finally:
        engine.dispose()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--write", action="store_true")
    schema = render()
    if parser.parse_args().write:
        DDL.write_text(schema, encoding="utf-8", newline="\n")
    elif schema != DDL.read_text(encoding="utf-8"):
        raise SystemExit("Rust schema does not match the schema 16 ORM")
