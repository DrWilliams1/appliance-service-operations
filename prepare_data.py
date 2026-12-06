"""Download, rebuild, and verify the public EPA appliance reference catalogue.

No API key or third-party package is needed. The default is an offline check.
Fresh downloads and offline rebuilds require a new output directory so they do
not silently replace the catalogue used by an existing service database.
"""

from __future__ import annotations

import argparse
from collections import Counter
import csv
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
import hashlib
import io
import json
from pathlib import Path
import shutil
import urllib.parse
import urllib.request


DATA_DIR = Path(__file__).resolve().parent / "data"
LICENSE_URL = "https://edg.epa.gov/EPA_Data_License.html"
API_BASE = "https://data.energystar.gov"
MAX_ROWS = 50000
FIELDS = ["model_id", "category", "brand", "model_number", "annual_kwh",
          "source_dataset", "source_id", "source_url"]
SOURCES = {
    "p5st-her9": {
        "category": "refrigerator",
        "title": "ENERGY STAR Certified Residential Refrigerators",
        "energy_field": "annual_energy_use_kwh_yr",
        "extra_fields": ["type", "markets", "additional_model_information"],
    },
    "q8py-6w3f": {
        "category": "dishwasher",
        "title": "ENERGY STAR Certified Residential Dishwashers",
        "energy_field": "annual_energy_use_kwh_year",
        "extra_fields": ["type", "markets", "additional_model_information"],
    },
    "bghd-e2wd": {
        "category": "washer",
        "title": "ENERGY STAR Certified Residential Clothes Washers",
        "energy_field": "annual_energy_use_kwh_year",
        "extra_fields": ["intended_market", "markets", "additional_model_information"],
    },
}
REFRIGERATOR_TYPES = {
    "Bottom Freezer", "Top Freezer", "Side-by-Side",
    "Freezerless and Single Door", "Compact Refrigerator",
}
EXCLUDED_REFRIGERATION_TYPES = {"Cooler", "Compact Cooler", "Upright Freezer", "Chest Freezer"}


def sha256(payload: bytes) -> str:
    return hashlib.sha256(payload).hexdigest()


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def timestamp_iso(value: int) -> str:
    return datetime.fromtimestamp(value, timezone.utc).isoformat(timespec="seconds")


def json_bytes(value: object) -> bytes:
    return (json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode("utf-8")


def api_url(dataset: str, **query: str) -> str:
    return f"{API_BASE}/resource/{dataset}.json?" + urllib.parse.urlencode(query)


def request_bytes(url: str) -> bytes:
    request = urllib.request.Request(url, headers={
        "User-Agent": "ApplianceServiceOperations/1.0 (public reference data)",
        "Accept": "application/json",
    })
    with urllib.request.urlopen(request, timeout=60) as response:
        return response.read()


def download_sources(destination: Path) -> dict:
    receipts = {"publisher": "U.S. Environmental Protection Agency", "sources": []}
    for dataset, config in SOURCES.items():
        metadata_url = f"{API_BASE}/api/views/{dataset}.json"
        before = json.loads(request_bytes(metadata_url))
        columns = {column["fieldName"] for column in before["columns"]}
        selected = ["pd_id", "brand_name", "model_number", config["energy_field"],
                    *config["extra_fields"]]
        if not set(selected) <= columns:
            raise ValueError(f"Source schema changed for {dataset}: missing {set(selected) - columns}")
        count_url = api_url(dataset, **{"$select": "count(*)"})
        count_before = int(json.loads(request_bytes(count_url))[0]["count"])
        if count_before >= MAX_ROWS:
            raise ValueError(f"{dataset} reached {MAX_ROWS} row safety limit; review pagination")
        query_url = api_url(dataset, **{
            "$select": ",".join(selected), "$order": "pd_id", "$limit": str(MAX_ROWS),
        })
        started = utc_now()
        raw = request_bytes(query_url)
        received = utc_now()
        rows = json.loads(raw)
        count_after = int(json.loads(request_bytes(count_url))[0]["count"])
        metadata_raw = request_bytes(metadata_url)
        after = json.loads(metadata_raw)
        if before["rowsUpdatedAt"] != after["rowsUpdatedAt"]:
            raise ValueError(f"{dataset} changed during download; retry into a new directory")
        if not isinstance(rows, list) or not rows or not (count_before == len(rows) == count_after):
            raise ValueError(f"Incomplete {dataset} response: {count_before}, {len(rows)}, {count_after}")
        license_url = after["metadata"]["custom_fields"]["Common Core"]["License"]
        if license_url != LICENSE_URL:
            raise ValueError(f"Review changed data license before redistributing {dataset}")
        raw_file = f"{dataset}.source.json"
        metadata_file = f"{dataset}.metadata.json"
        (destination / raw_file).write_bytes(raw)
        (destination / metadata_file).write_bytes(metadata_raw)
        receipts["sources"].append({
            "dataset": dataset, "category": config["category"], "title": after["name"],
            "landing_url": f"{API_BASE}/d/{dataset}", "query_url": query_url,
            "count_query_url": count_url, "metadata_url": metadata_url,
            "query_fields": selected, "download_started_at_utc": started,
            "retrieved_at_utc": received, "source_rows_updated_at_utc": timestamp_iso(after["rowsUpdatedAt"]),
            "source_metadata_updated_at_utc": timestamp_iso(after["viewLastModified"]),
            "rows_updated_at_unchanged_during_download": True,
            "row_count_before": count_before, "row_count_after": count_after,
            "raw_file": raw_file, "raw_sha256": sha256(raw),
            "metadata_file": metadata_file, "metadata_sha256": sha256(metadata_raw),
            "license_url": license_url,
        })
    (destination / "source_receipts.json").write_bytes(json_bytes(receipts))
    return receipts


def transform_sources(source_dir: Path) -> tuple[list[dict], list[dict]]:
    """Validate every raw record; filter non-refrigerators and preserve strings."""
    models, summaries = [], []
    for dataset, config in SOURCES.items():
        rows = json.loads((source_dir / f"{dataset}.source.json").read_bytes())
        seen, excluded, included, missing_energy = set(), Counter(), 0, 0
        for row in rows:
            for key in ("pd_id", "brand_name", "model_number"):
                if not isinstance(row.get(key), str) or not row[key].strip():
                    raise ValueError(f"{dataset}: missing or invalid {key}: {row!r}")
            source_id = row["pd_id"]
            if not source_id.isdigit() or source_id in seen:
                raise ValueError(f"{dataset}: duplicate or invalid source ID {source_id!r}")
            seen.add(source_id)
            energy = row.get(config["energy_field"], "")
            if energy:
                try:
                    number = Decimal(energy)
                except (InvalidOperation, TypeError) as error:
                    raise ValueError(f"{dataset}:{source_id}: invalid annual energy") from error
                if not number.is_finite() or number < 0:
                    raise ValueError(f"{dataset}:{source_id}: invalid annual energy")
            if config["category"] == "refrigerator":
                product_type = row.get("type", "")
                if product_type in EXCLUDED_REFRIGERATION_TYPES:
                    excluded[product_type] += 1
                    continue
                if product_type not in REFRIGERATOR_TYPES:
                    raise ValueError(f"Review new refrigeration type {product_type!r}")
            if config["category"] == "washer" and row.get("intended_market") != "Residential":
                raise ValueError(f"Review washer intended market {row.get('intended_market')!r}")
            included += 1
            missing_energy += not bool(energy)
            source_url = api_url(dataset, **{"$where": f"pd_id={source_id}"})
            models.append({
                "model_id": f"{dataset}:{source_id}", "category": config["category"],
                "brand": row["brand_name"], "model_number": row["model_number"],
                "annual_kwh": energy, "source_dataset": dataset, "source_id": source_id,
                "source_url": source_url,
            })
        summaries.append({"dataset": dataset, "category": config["category"],
                          "source_rows": len(rows), "included_rows": included,
                          "excluded_by_type": dict(sorted(excluded.items())),
                          "included_missing_annual_kwh": missing_energy})
    models.sort(key=lambda row: (row["category"], row["brand"].casefold(),
                                 row["model_number"], row["model_id"]))
    if len({row["model_id"] for row in models}) != len(models):
        raise ValueError("Duplicate normalized model IDs")
    return models, summaries


def csv_bytes(models: list[dict]) -> bytes:
    buffer = io.StringIO(newline="")
    writer = csv.DictWriter(buffer, fieldnames=FIELDS, lineterminator="\n")
    writer.writeheader()
    writer.writerows(models)
    return buffer.getvalue().encode("utf-8")


def build_catalogue(directory: Path) -> dict:
    models, summaries = transform_sources(directory)
    output = csv_bytes(models)
    (directory / "models.csv").write_bytes(output)
    provenance = {
        "schema_version": 1,
        "publisher": "U.S. Environmental Protection Agency",
        "license_url": LICENSE_URL,
        "license_scope": "EPA standard public-domain data terms; source trademarks are not licensed by this project.",
        "source_receipts_sha256": sha256((directory / "source_receipts.json").read_bytes()),
        "models_sha256": sha256(output), "model_count": len(models),
        "category_counts": dict(sorted(Counter(row["category"] for row in models).items())),
        "datasets": summaries,
        "selection": "All captured rows with required identifiers; exclude Cooler, Compact Cooler, Upright Freezer and Chest Freezer from the refrigeration dataset. Washer intended_market must be Residential.",
        "sorting": "category, brand.casefold(), model_number, model_id",
        "transformations": "Map source annual-energy field to annual_kwh; retain original brand, model number and numeric strings. Namespace EPA pd_id with dataset ID. Do not expand model wildcards or fill missing energy values.",
        "coverage": "Models or model families in these ENERGY STAR datasets at retrieval; all listed markets retained. Not a complete appliance-market census.",
        "operational_data": "Customers, technicians, serial numbers, service events, inventory, parts compatibility and prices are not supplied by EPA. Demonstration operations are simulated.",
    }
    (directory / "provenance.json").write_bytes(json_bytes(provenance))
    return provenance


def verify_data(directory: Path = DATA_DIR) -> dict:
    receipts_raw = (directory / "source_receipts.json").read_bytes()
    receipts = json.loads(receipts_raw)
    provenance = json.loads((directory / "provenance.json").read_bytes())
    if sha256(receipts_raw) != provenance["source_receipts_sha256"]:
        raise ValueError("Source receipt hash mismatch")
    if {entry["dataset"] for entry in receipts["sources"]} != set(SOURCES):
        raise ValueError("Source set differs from specified datasets")
    for receipt in receipts["sources"]:
        for file_key, hash_key in (("raw_file", "raw_sha256"), ("metadata_file", "metadata_sha256")):
            if sha256((directory / receipt[file_key]).read_bytes()) != receipt[hash_key]:
                raise ValueError(f"Source checksum mismatch: {receipt[file_key]}")
        raw_rows = json.loads((directory / receipt["raw_file"]).read_bytes())
        if not (receipt["row_count_before"] == len(raw_rows) == receipt["row_count_after"]):
            raise ValueError("Source row-count mismatch")
        metadata = json.loads((directory / receipt["metadata_file"]).read_bytes())
        if metadata["metadata"]["custom_fields"]["Common Core"]["License"] != LICENSE_URL:
            raise ValueError("Unexpected source license")
        if timestamp_iso(metadata["rowsUpdatedAt"]) != receipt["source_rows_updated_at_utc"]:
            raise ValueError("Source update timestamp mismatch")
    models, summaries = transform_sources(directory)
    expected = csv_bytes(models)
    actual = (directory / "models.csv").read_bytes()
    if actual != expected or sha256(actual) != provenance["models_sha256"]:
        raise ValueError("models.csv does not match the frozen EPA source records")
    if summaries != provenance["datasets"] or len(models) != provenance["model_count"]:
        raise ValueError("Catalogue reconciliation mismatch")
    counts = dict(sorted(Counter(row["category"] for row in models).items()))
    if counts != provenance["category_counts"]:
        raise ValueError("Category reconciliation mismatch")
    return {"status": "passed", "model_count": len(models), "category_counts": counts,
            "models_sha256": sha256(actual), "source_records_verified": sum(row["source_rows"] for row in summaries)}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--download", action="store_true", help="Fetch a new live snapshot; requires --output")
    mode.add_argument("--rebuild", action="store_true", help="Rebuild from frozen source files into --output")
    mode.add_argument("--verify", action="store_true", help="Verify frozen sources and derived CSV (default)")
    parser.add_argument("--source-dir", type=Path, default=DATA_DIR)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if args.download or args.rebuild:
        if args.output is None:
            parser.error("--download and --rebuild require a new --output directory")
        if args.output.exists() and any(args.output.iterdir()):
            parser.error("Output directory must be empty; existing snapshots are preserved")
        args.output.mkdir(parents=True, exist_ok=True)
        if args.download:
            download_sources(args.output)
        else:
            verify_data(args.source_dir)
            for filename in ["source_receipts.json", *[f"{dataset}.{kind}.json" for dataset in SOURCES for kind in ("source", "metadata")]]:
                shutil.copyfile(args.source_dir / filename, args.output / filename)
        build_catalogue(args.output)
        report = verify_data(args.output)
    else:
        if args.output:
            parser.error("--output is only used with --download or --rebuild")
        report = verify_data(args.source_dir)
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
