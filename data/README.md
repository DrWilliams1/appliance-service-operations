# Real appliance reference data

This catalogue contains **5,990 real EPA ENERGY STAR model or model-family records**, downloaded on **December 6, 2026**. It supplies brand/model selection and published annual energy values to the service application. The project retains the exact selected-field API responses so every imported row can be checked offline.

| Source | Dataset ID | Source rows | Included rows |
|---|---|---:|---:|
| [Residential refrigerators](https://data.energystar.gov/d/p5st-her9) | `p5st-her9` | 5,011 | 4,815 |
| [Residential dishwashers](https://data.energystar.gov/d/q8py-6w3f) | `q8py-6w3f` | 754 | 754 |
| [Residential clothes washers](https://data.energystar.gov/d/bghd-e2wd) | `bghd-e2wd` | 421 | 421 |
| **Total** | | **6,186** | **5,990** |

The refrigerator source also includes 60 coolers, 131 compact coolers, four upright freezers, and one chest freezer. These 196 records remain in the source evidence but are excluded from the application's refrigerator category. Every remaining record is included; no random sampling or brand preference is applied. All listed markets are retained, including Canada-only models. The catalogue spans 289 distinct source brand strings.

## What is real and what is simulated

**Real reference fields:** EPA unique identifiers, brands, model strings, product category derived from the source list, and annual energy values. The current snapshot has no missing annual energy values; the importer leaves a blank if a future source record omits one.

**Simulated operations:** customers, technicians, appliance ownership and serial numbers, service requests, appointments, estimates, parts, stock, invoices, and prices. The EPA catalogue contains none of those records. The application does not infer failure rates, repair costs, repair suitability, parts compatibility, or actual household consumption from energy-efficiency records.

These are source model records, not 5,990 unique physical appliances or necessarily 5,990 retail SKUs. The same brand/model string can appear under more than one EPA ID. Some model numbers identify a family: 2,272 included model strings contain `*`. Wildcards and additional model information are retained in the source evidence; the application does not expand them into invented model numbers. Actual service work requires confirming the unit's complete model/serial label and the manufacturer's service information.

## Files and fields

| File | Purpose |
|---|---|
| `models.csv` | Deterministic catalogue imported by the application |
| `*.source.json` | Exact EPA API response bytes containing selected fields, including excluded rows |
| `*.metadata.json` | Exact source metadata response bytes, including publisher, field definitions, and license link |
| `source_receipts.json` | Query URLs, retrieval times, source update times, before/after counts, and SHA-256 hashes |
| `provenance.json` | Transformation rules, inclusion counts, receipt hash, and catalogue hash |

| CSV column | Meaning |
|---|---|
| `model_id` | Stable key in the form `dataset_id:pd_id` |
| `category` | `refrigerator`, `dishwasher`, or `washer` |
| `brand` | Original source `brand_name` string |
| `model_number` | Original source model string, including wildcards |
| `annual_kwh` | Source annual energy-use value in kWh/year, retained as a decimal string |
| `source_dataset` | Socrata dataset identifier |
| `source_id` | EPA `pd_id` |
| `source_url` | Public API query for that source identifier |

`annual_kwh` maps from `annual_energy_use_kwh_yr` for refrigerators and `annual_energy_use_kwh_year` for dishwashers and washers. These values reflect the source's testing assumptions; they are not observed consumption for the demonstration customers. Do not rank unrelated appliance categories by this field.

Rows are ordered by category, case-insensitive brand, original model string, and model ID. The pipeline rejects absent identifiers, duplicate source IDs, invalid energy values, unexpected product types, or changed required fields. It verifies that each source's row count and `rowsUpdatedAt` remain unchanged around its download. This reduces partial-refresh risk; it is not a provider-guaranteed transactional snapshot across all three datasets.

## Reproduce and refresh

Run these commands from the project root with Python 3.11 or newer. Only the standard library is required for data preparation.

```bash
# Verify all 6,186 frozen source records and the exact derived CSV.
python prepare_data.py

# Rebuild byte-identical catalogue/provenance files without network access.
python prepare_data.py --rebuild --output rebuilt_data

# Download a new snapshot into a new, empty directory.
python prepare_data.py --download --output refreshed_data
```

The commands refuse to overwrite a nonempty output directory. Refreshing data does not migrate existing service databases. Review the new snapshot and preserve old source keys before changing a running application's catalogue. Source APIs are public and require no paid service or API key; availability and schema can change.

Retrieval timestamps and source `rowsUpdatedAt` timestamps have separate fields in `source_receipts.json`. For this snapshot, the source updates occurred on December 6, 2026 between 14:12 and 14:28 UTC, and downloads completed between 19:54 and 19:55 UTC. A source URL may show changed or removed records later; the committed evidence represents the captured snapshot.

## Attribution and use

Source: **U.S. Environmental Protection Agency, ENERGY STAR certified product datasets**. Each captured dataset's metadata links the [EPA standard open data license](https://edg.epa.gov/EPA_Data_License.html), which describes EPA-produced data as public domain unless otherwise specified and supplies its data-use terms. The application's software license does not replace these source terms.

EPA's [API guidance](https://www.energystar.gov/products/spec/energy_star_api_user_essentials_pd) encourages developer use of the product APIs and separately addresses certification-mark permissions. This project uses text attribution and source links, not the ENERGY STAR logo. It does not imply EPA endorsement or certify a specific physical appliance. Product and brand names remain their owners' trademarks.
