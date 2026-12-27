"""Seed the Twiggy Genie v1 catalog into a migrated PostgreSQL database."""

import argparse
from collections.abc import Sequence
import json
from pathlib import Path

from pydantic import ValidationError
from sqlalchemy import Table, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.engine import Connection, Engine
from sqlalchemy.exc import SQLAlchemyError

from backend.config import Settings, postgres_url
from backend.database import make_engine
from backend.inspect_dataset import inspect_records, read_records, relationship_report
from backend.models import Dish, Restaurant


EXPECTED_COUNTS = {"restaurants": 120, "dishes": 3000}


class SeedError(Exception):
    """Dataset or persisted catalog does not meet the seed contract."""


def load_catalog(data_dir: Path) -> tuple[list[dict], list[dict]]:
    catalog = {}
    indexes = {}
    for kind, expected_count in EXPECTED_COUNTS.items():
        path = data_dir / f"{kind}.json"
        try:
            rows, headers = read_records(path)
        except (OSError, ValueError) as exc:
            raise SeedError(f"{path.name}: {exc}") from None
        if len(rows) != expected_count:
            raise SeedError(f"{path.name}: expected {expected_count} records, found {len(rows)}.")
        summary, indexes[kind], _ = inspect_records(rows, headers, kind, is_csv=False)
        issues = summary["issues"].copy()
        if kind == "dishes" and "invalid spice_level" in issues:
            zeros = sum(
                isinstance(row, dict) and type(row.get("spice_level")) is int and row["spice_level"] == 0
                for row in rows
            )
            # The Step 1 inspector still reports 0 against the source README.
            if zeros == issues["invalid spice_level"]["count"]:
                issues.pop("invalid spice_level")
        if issues or summary["duplicate_ids"] or summary["unique_valid_ids"] != expected_count:
            raise SeedError(f"{path.name}: invalid or duplicate records. {issues or summary['duplicate_ids']}")
        catalog[kind] = sorted(rows, key=lambda row: row["id"])

    links = relationship_report(catalog["dishes"], indexes["restaurants"])
    orphans = links["orphaned_dish_ids"]
    if orphans:
        raise SeedError(f"dishes.json: {len(orphans)} dishes reference absent restaurants, e.g. {orphans[:5]}.")
    return catalog["restaurants"], catalog["dishes"]


def seed_table(connection: Connection, table: Table, rows: Sequence[dict]) -> dict:
    ids = [row["id"] for row in rows]
    statement = insert(table).on_conflict_do_nothing(index_elements=[table.c.id]).returning(table.c.id)
    inserted = len(connection.execute(statement, rows).scalars().all())
    persisted = {
        row["id"]: row
        for row in connection.execute(select(table).where(table.c.id.in_(ids))).mappings()
    }
    if len(persisted) != len(rows):
        raise SeedError(f"{table.name}: verified {len(persisted)} of {len(rows)} expected IDs.")
    for row in rows:
        stored = persisted[row["id"]]
        changed = [field for field, value in row.items() if stored[field] != value]
        if changed:
            raise SeedError(f"{table.name}: existing or stored record {row['id']} differs in {', '.join(changed)}.")
    return {"inserted": inserted, "already_present": len(rows) - inserted, "verified": len(persisted)}


def seed_catalog(engine: Engine, data_dir: Path) -> dict:
    restaurants, dishes = load_catalog(data_dir)
    with engine.begin() as connection:
        return {
            "restaurants": seed_table(connection, Restaurant.__table__, restaurants),
            "dishes": seed_table(connection, Dish.__table__, dishes),
        }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", type=Path, help="folder containing the v1 JSON dataset")
    args = parser.parse_args()
    try:
        settings = Settings()
        engine = make_engine(postgres_url(settings.database_url))
        try:
            result = seed_catalog(engine, args.data_dir or settings.seed_data_dir)
        finally:
            engine.dispose()
    except (SeedError, ValidationError, ValueError) as exc:
        parser.exit(1, f"Seed failed: {exc}\n")
    except SQLAlchemyError as exc:
        state = getattr(getattr(exc, "orig", None), "sqlstate", None)
        diagnostic = f"{type(exc).__name__}, SQLSTATE {state}" if state else type(exc).__name__
        parser.exit(1, f"Seed failed ({diagnostic}). Verify database connectivity and apply migrations first.\n")
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
