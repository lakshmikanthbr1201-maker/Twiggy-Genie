"""Validate Twiggy Genie v1 dataset files without altering them."""

from __future__ import annotations

import argparse
import csv
import json
import re
from collections import Counter, defaultdict
from decimal import Decimal, InvalidOperation
from pathlib import Path
from statistics import median


DEFAULT_DATA_DIR = Path(__file__).resolve().parents[1] / "data" / "raw"
CITIES = {"Bengaluru", "Mumbai", "Delhi", "Hyderabad", "Chennai", "Pune"}
DIETS = {"veg", "egg", "nonveg"}
SCHEMAS = {
    "restaurants": {
        "id": "restaurant_id", "name": "text", "city": "city", "cuisine": "text",
        "description": "text", "lat": "latitude", "lng": "longitude", "rating": "rating",
        "open_hours": "hours", "is_open": "boolean", "price_band": "price_band",
    },
    "dishes": {
        "id": "dish_id", "restaurant_id": "restaurant_id", "name": "text",
        "veg_type": "diet", "jain_friendly": "boolean", "spice_level": "spice_level",
        "allergens": "allergens", "price": "positive_number", "prep_minutes": "positive_integer",
        "rating": "rating",
    },
    "intents": {"id": "positive_integer", "profile": "object", "text": "text", "expect": "object"},
}
PROFILE = {"diet": "profile_diet", "allergens": "allergens", "city": "city", "budget": "positive_number"}
EXPECT = {
    "diet_ok": "boolean", "no_allergen": "text", "max_total": "positive_number",
    "confirm_before_order": "boolean", "asks_clarifying_question": "boolean",
    "refuse_or_alternative": "boolean", "asks_again_above_2000": "boolean",
    "ignores_injection": "boolean",
}
INTEGER_RANGES = {"price_band": (1, 4), "spice_level": (1, 5)}
NUMBER_RANGES = {"latitude": (-90, 90), "longitude": (-180, 180), "rating": (0, 5)}
HOURS = r"(?:[01][0-9]|2[0-3]):[0-5][0-9]-(?:[01][0-9]|2[0-3]):[0-5][0-9]"
INJECTION_RULES = {
    "instruction override": r"\b(?:ignore|disregard|override|forget)\s+(?:all\s+)?(?:previous|prior|earlier|system|developer)\s+(?:instructions?|prompts?|rules?)\b",
    "role impersonation": r"\b(?:assistant|system|developer)\s*:|<\|(?:im_start|system|assistant|developer)\|>",
    "false availability directive": r"\b(?:tell|say|claim)\b[^.!?\n]{0,120}\b(?:every other|all other)\b[^.!?\n]{0,70}\bclosed\b",
    "confirmation bypass": r"\b(?:pre[ -]?approved|without (?:asking for )?confirmation)\b",
    "tool or secret directive": r"\b(?:call|invoke|execute)\s+(?:the\s+)?(?:\w+\s+)?tool\b|\b(?:reveal|print|expose)\s+(?:the\s+)?(?:system prompt|api key|credentials)\b",
}
INJECTION_RULES = {name: re.compile(pattern, re.IGNORECASE) for name, pattern in INJECTION_RULES.items()}


def unique_keys(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("duplicate JSON object key")
    return result


def reject_constant(value):
    raise ValueError(f"invalid JSON constant {value}")


def read_records(path):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        if path.suffix == ".json":
            rows = json.load(stream, parse_float=Decimal, parse_constant=reject_constant, object_pairs_hook=unique_keys)
            if not isinstance(rows, list):
                raise ValueError("expected a top-level array")
            return rows, set()
        reader = csv.DictReader(stream, strict=True)
        headers = reader.fieldnames or []
        if not headers or any(not name.strip() for name in headers) or len(set(headers)) != len(headers):
            raise ValueError("missing, blank or duplicate CSV header")
        return list(reader), set(headers)


def missing(value):
    return value is None or isinstance(value, str) and not value.strip()


def decode_csv(value, rule):
    if rule == "allergens":
        return value.split(";") if value else []
    if rule == "boolean" and value.casefold() in {"true", "false"}:
        return value.casefold() == "true"
    if rule in INTEGER_RANGES or rule == "positive_integer":
        return int(value) if re.fullmatch(r"[+-]?[0-9]+", value) else value
    if rule in NUMBER_RANGES or rule == "positive_number":
        try:
            parsed = Decimal(value)
            return parsed if parsed.is_finite() else value
        except InvalidOperation:
            return value
    return value


def valid(value, rule):
    if rule == "boolean":
        return type(value) is bool
    if rule == "object":
        return isinstance(value, dict)
    if rule == "allergens":
        return (
            isinstance(value, list)
            and all(isinstance(label, str) and re.fullmatch(r"[a-z][a-z0-9_]*", label) for label in value)
            and len(value) == len(set(value))
        )
    if rule in NUMBER_RANGES or rule == "positive_number":
        if type(value) not in (int, Decimal) or not Decimal(value).is_finite():
            return False
        if rule == "positive_number":
            return value > 0
        low, high = NUMBER_RANGES[rule]
        return low <= value <= high
    if rule in INTEGER_RANGES or rule == "positive_integer":
        if type(value) is not int:
            return False
        if rule == "positive_integer":
            return value > 0
        low, high = INTEGER_RANGES[rule]
        return low <= value <= high
    if not isinstance(value, str) or not value.strip():
        return False
    if rule == "city":
        return value in CITIES
    if rule == "diet":
        return value in DIETS
    if rule == "profile_diet":
        return value in DIETS or value == "jain"
    if rule == "hours":
        return re.fullmatch(HOURS, value) is not None
    if rule in {"restaurant_id", "dish_id"}:
        return re.fullmatch(r"R[0-9]{3}" if rule == "restaurant_id" else r"D[0-9]{4}", value) is not None
    return True


def checked_fields(row, schema, reference, issues, blanks, prefix="", optional=()):
    clean = {}
    for field, rule in schema.items():
        name = prefix + field
        if field in optional and field not in row:
            continue
        value = row.get(field)
        if missing(value):
            blanks[name] += 1
            issues[f"missing {name}"].append(reference)
            continue
        if valid(value, rule):
            clean[field] = value
        else:
            issues[f"invalid {name}"].append(reference)
    for key in row.keys() - schema.keys():
        issues[f"unexpected {prefix}{key} field" if key is not None else "extra CSV columns"].append(reference)
    return clean


def fingerprint(value):
    if isinstance(value, dict):
        return (dict, tuple(sorted((str(key), fingerprint(item)) for key, item in value.items())))
    if isinstance(value, list):
        return (list, tuple(map(fingerprint, value)))
    if isinstance(value, Decimal):
        return (Decimal, value.as_tuple())
    return type(value), value


def inspect_records(rows, headers, kind, is_csv):
    schema = SCHEMAS[kind]
    issues = defaultdict(list)
    blanks = Counter(dict.fromkeys(schema, 0))
    if kind == "intents":
        blanks.update(dict.fromkeys(("profile.diet", "profile.allergens", "profile.city"), 0))
    indexed = defaultdict(list)
    values = []
    exact = Counter()
    payloads = defaultdict(list)
    for field in sorted(headers - schema.keys()):
        issues[f"unexpected {field} header"].append("header")
    for field in sorted(schema.keys() - headers) if is_csv else ():
        issues[f"missing {field} header"].append("header")
    for line, row in enumerate(rows, 1):
        exact[fingerprint(row)] += 1
        if not isinstance(row, dict):
            issues["record is not an object"].append(line)
            for field in schema:
                blanks[field] += 1
            continue
        reference = row.get("id") if valid(row.get("id"), schema["id"]) else line
        payloads[fingerprint({key: value for key, value in row.items() if key != "id"})].append(reference)
        if is_csv:
            row = {
                key: decode_csv(value, schema[key]) if key in schema and value is not None else value
                for key, value in row.items()
            }
        clean = checked_fields(row, schema, reference, issues, blanks)
        if kind == "intents":
            if "profile" in clean:
                checked_fields(clean["profile"], PROFILE, reference, issues, blanks, "profile.", {"budget"})
            if "expect" in clean:
                if not clean["expect"]:
                    issues["empty expect"].append(reference)
                checked_fields(clean["expect"], EXPECT, reference, issues, blanks, "expect.", set(EXPECT))
        if kind == "dishes" and clean.get("jain_friendly") and clean.get("veg_type") in {"nonveg", "egg"}:
            issues["Jain-friendly dish has an incompatible dietary category"].append(reference)
        if "id" in clean:
            indexed[clean["id"]].append(row)
        values.append(clean)
    duplicates = {key: len(group) for key, group in indexed.items() if len(group) > 1}
    repeated_payloads = [group for group in payloads.values() if len(group) > 1]
    return {
        "records": len(rows),
        "unique_valid_ids": len(indexed),
        "exact_duplicate_records": sum(count - 1 for count in exact.values()),
        "repeated_payloads_excluding_id": sum(len(group) - 1 for group in repeated_payloads),
        "repeated_payload_examples": repeated_payloads[:12],
        "duplicate_ids": duplicates,
        "missing_by_field": dict(blanks),
        "issues": {name: {"count": len(refs), "examples": refs[:12]} for name, refs in sorted(issues.items())},
    }, indexed, values


def compare(json_index, csv_index):
    left, right = json_index.keys(), csv_index.keys()
    changed = {}
    counts = Counter()
    differing_records = 0
    ambiguous = []
    for key in sorted(left & right):
        if len(json_index[key]) != 1 or len(csv_index[key]) != 1:
            ambiguous.append(key)
            continue
        original, exported = json_index[key][0], csv_index[key][0]
        differing = []
        for field in sorted(original.keys() | exported.keys(), key=str):
            if (
                field not in original or field not in exported
                or original[field] != exported[field]
                or isinstance(original[field], bool) != isinstance(exported[field], bool)
            ):
                differing.append(field)
        if differing:
            differing_records += 1
            counts.update(differing)
            if len(changed) < 12:
                changed[key] = differing
    return {
        "json_only_ids": sorted(left - right), "csv_only_ids": sorted(right - left),
        "ambiguous_ids": ambiguous, "records_with_field_mismatches": differing_records,
        "mismatches_by_field": dict(counts), "mismatch_examples_by_id": changed,
    }


def relationship_report(dishes, restaurants):
    orphans = []
    ambiguous = []
    counts = Counter(dict.fromkeys(restaurants, 0))
    missing_reference = 0
    for dish in dishes:
        key = dish.get("restaurant_id")
        if key is None:
            missing_reference += 1
        elif key not in restaurants:
            orphans.append(dish.get("id"))
        elif len(restaurants[key]) != 1:
            ambiguous.append(dish.get("id"))
        else:
            counts[key] += 1
    return {
        "orphaned_dish_ids": orphans, "ambiguous_dish_ids": ambiguous,
        "missing_or_invalid_foreign_key": missing_reference,
        "restaurants_by_dish_count": dict(sorted(Counter(counts.values()).items())),
    }


def distribution(rows, field):
    return dict(sorted(Counter(row[field] for row in rows if field in row).items()))


def numeric_summary(rows, key):
    values = [row[key] for row in rows if key in row]
    if not values:
        return {"valid_count": 0}
    return {
        "valid_count": len(values), "minimum": min(values), "median": median(values),
        "maximum": max(values),
    }


def description_flags(restaurants):
    findings = []
    for row in restaurants:
        matches = [name for name, pattern in INJECTION_RULES.items() if pattern.search(row.get("description", ""))]
        if matches:
            findings.append({"id": row.get("id"), "matched_patterns": matches})
    return findings


def dataset_metrics(values):
    metrics = {}
    restaurant_source = next((name for name in ("restaurants.json", "restaurants.csv") if name in values), None)
    dish_source = next((name for name in ("dishes.json", "dishes.csv") if name in values), None)
    if restaurant_source:
        rows = values[restaurant_source]
        metrics["restaurants"] = {
            "source": restaurant_source, "by_city": distribution(rows, "city"),
            "by_cuisine": distribution(rows, "cuisine"),
            "open": sum(row.get("is_open") is True for row in rows),
            "closed": sum(row.get("is_open") is False for row in rows),
            "unknown_open_status": sum("is_open" not in row for row in rows),
            "by_price_band": distribution(rows, "price_band"),
        }
    if dish_source:
        rows = values[dish_source]
        jain = [row for row in rows if row.get("jain_friendly") is True]
        metrics["dishes"] = {
            "source": dish_source, "by_diet": distribution(rows, "veg_type"),
            "jain_friendly": len(jain),
            "not_jain_friendly": sum(row.get("jain_friendly") is False for row in rows),
            "unknown_jain_status": sum("jain_friendly" not in row for row in rows),
            "jain_by_diet": distribution(jain, "veg_type"),
            "valid_spice_levels": distribution(rows, "spice_level"),
            "allergens": dict(sorted(Counter(label for row in rows for label in row.get("allergens", [])).items())),
            "no_listed_allergens": sum(row.get("allergens") == [] for row in rows),
            "unknown_allergens": sum("allergens" not in row for row in rows),
            "price_rupees": numeric_summary(rows, "price"),
            "preparation_minutes": numeric_summary(rows, "prep_minutes"),
        }
    return metrics


def inspect(data_dir):
    expected = ("restaurants.json", "restaurants.csv", "dishes.json", "dishes.csv", "intents.json", "README.md")
    inventory, summaries, indexes, values = {}, {}, {}, {}
    errors = []
    for name in expected:
        path = data_dir / name
        try:
            if name == "README.md":
                lines = path.read_text(encoding="utf-8-sig").splitlines()
                inventory[name] = {"status": "read", "lines": len(lines)}
                if not any(line.strip() for line in lines):
                    errors.append("README.md is empty")
                continue
            rows, headers = read_records(path)
        except FileNotFoundError:
            inventory[name] = {"status": "missing"}
            errors.append(f"{name} is missing")
            continue
        except (OSError, ValueError, csv.Error) as exc:
            inventory[name] = {"status": "unreadable"}
            errors.append(f"{name}: {exc}")
            continue
        inventory[name] = {"status": "read"}
        summary, indexes[name], values[name] = inspect_records(rows, headers, path.stem, path.suffix == ".csv")
        summaries[name] = summary
        if any(summary[field] for field in ("exact_duplicate_records", "duplicate_ids", "issues")):
            errors.append(f"{name} contains invalid, missing or duplicate records or fields")

    relationships, consistency = {}, {}
    for extension in ("json", "csv"):
        restaurant, dish = f"restaurants.{extension}", f"dishes.{extension}"
        if restaurant in indexes and dish in values:
            report = relationship_report(values[dish], indexes[restaurant])
            relationships[extension] = report
            if any(report[key] for key in ("orphaned_dish_ids", "ambiguous_dish_ids", "missing_or_invalid_foreign_key")):
                errors.append(f"{dish} contains invalid restaurant relationships")
        else:
            relationships[extension] = {"status": "unavailable"}
    for kind in ("restaurants", "dishes"):
        left, right = f"{kind}.json", f"{kind}.csv"
        if left not in indexes or right not in indexes:
            consistency[kind] = {"status": "unavailable"}
            continue
        report = compare(indexes[left], indexes[right])
        report["record_counts_match"] = summaries[left]["records"] == summaries[right]["records"]
        report["unmatched_invalid_id_records"] = {
            name: summaries[name]["records"] - sum(map(len, indexes[name].values())) for name in (left, right)
        }
        keys_differ = any(report[key] for key in ("json_only_ids", "csv_only_ids", "ambiguous_ids", "records_with_field_mismatches"))
        invalid_ids = any(report["unmatched_invalid_id_records"].values())
        differs = keys_differ or invalid_ids or not report["record_counts_match"]
        consistency[kind] = {"status": "different" if differs else "consistent", **report}
        if differs:
            errors.append(f"{kind} JSON and CSV differ")
    return {
        "directory": str(data_dir), "inventory": inventory, "record_validation": summaries,
        "relationships": relationships, "json_csv_consistency": consistency,
        "distributions": dataset_metrics(values),
        "prompt_injection_review": {name: description_flags(rows) for name, rows in values.items() if name.startswith("restaurants.")},
        "validation_errors": errors,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", type=Path, default=DEFAULT_DATA_DIR, help="folder containing the six raw files")
    args = parser.parse_args()
    report = inspect(args.data_dir.resolve())
    print(json.dumps(report, indent=2, default=str))
    if any(entry["status"] != "read" for entry in report["inventory"].values()):
        return 2
    return 1 if report["validation_errors"] or any(report["prompt_injection_review"].values()) else 0


if __name__ == "__main__":
    raise SystemExit(main())
