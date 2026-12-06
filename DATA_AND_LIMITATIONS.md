# Data and limitations

The application combines **real public appliance model records** with **synthetic service operations**. The catalogue is used to select and identify appliance models. The service records demonstrate how software coordinates scheduling, estimates, reservations, and invoices; they are not observations from an appliance repair business.

## What is real

The model catalogue contains 5,990 records from the U.S. Environmental Protection Agency's public ENERGY STAR datasets: 4,815 refrigerator records, 754 dishwasher records, and 421 residential clothes-washer records. It was captured on December 6, 2026. Source identifiers and links are preserved in each model record.

See [the data documentation](data/README.md) for the precise datasets, field mapping, selection rules, record counts, and license information. [The provenance record](data/provenance.json) records snapshot evidence. [The preparation script](prepare_data.py) supplies the rebuild and verification workflow.

| Field or record | Meaning in this project |
| --- | --- |
| Brand and model number | Public reference values supplied by the source dataset |
| Appliance category | The project's mapping of each source dataset to refrigerator, dishwasher, or washer |
| Source dataset and source ID | The provenance key for the original product record |
| Annual electricity use | A source-reported model attribute when available, not measured household use |
| Model number containing wildcard characters | A literal source value that may identify a family or variant pattern; it is not expanded into invented model numbers |

The catalogue is a snapshot. A model's presence in the committed data does not establish current availability, current certification, ownership, warranty coverage, suitability for a repair, or a recommended purchase. The source record is the reference for product-specific interpretation. No ENERGY STAR logo or certification mark is used, and the application does not claim EPA endorsement.

## What is simulated

| Demonstration item | How it is used | What it cannot establish |
| --- | --- | --- |
| Customer and employee identities | Exercise ownership and role permissions | Real customers, employment, or consent |
| Appliance serial numbers and ownership | Distinguish assets linked to catalogue models | An actual installed appliance or verified serial number |
| Technician skills and working hours | Exercise assignment and appointment constraints | Professional qualification or actual availability |
| Issues, diagnosis notes, and repair outcomes | Exercise the service lifecycle | Product failure rates, defects, repair guidance, or brand quality |
| Parts and category grouping | Exercise inventory holds and consumption | Manufacturer part numbers or model-specific compatibility |
| Stock quantities, labor amounts, and part prices | Exercise arithmetic and transactional controls | Current market prices, inventory, quotes, or profitability |
| Approval notes and payment references | Exercise approval and invoice state transitions | Customer signatures, authorization to charge, or a processed payment |

The initial database seeds three demonstration assets: asset 1 is a refrigerator, asset 2 is a dishwasher, and asset 3 is a washer. Each selects the lexicographically smallest catalogue model ID in its category, giving reproducible references without selecting a brand for any claimed service characteristic.

Demonstration part codes begin with `DEMO-`. A part's category must match the job's appliance category, but this is a workflow rule for fictitious parts. It is not a fitment lookup. A real repair requires a separate, verified service and parts catalogue.

Creating a demonstration job against a real brand or model does not imply that the product failed. The issue and outcome text describe a scenario authored for the application.

## What the results can show

The reproducible demonstration and automated checks can show whether the implemented rules behave as intended for their stated cases: overlapping appointments are rejected, approval selects the current estimate, reserved stock is not double-allocated, cancelled jobs release holds, and invoices preserve approved amounts.

They cannot measure real operational savings, customer satisfaction, technician productivity, repair success, demand, or forecast accuracy. There is no historical repair dataset, learned routing model, prediction benchmark, or production deployment in this project. A demonstrated rule and a measured business outcome are different forms of evidence.

Catalogue coverage is also selective: the underlying sources describe products in the listed ENERGY STAR categories. They are not a census of all appliances, all manufacturers, all legacy models, or the installed appliance population. Cross-category energy values should not be treated as comparable repair scores or as a replacement recommendation.

## Scope before operational use

The repository is a local portfolio application. Its launch command uses Flask's development server bound to the local computer. It includes a business-logic boundary, transactional records, and demonstration access roles, but the supplied users and credentials are intended for local evaluation. Publishing the repository on GitHub does not host the application or turn its demonstration accounts into production identities.

A real service operation would need its own customer and asset records, verified parts compatibility and prices, staffing calendars, and policies for approval and billing. It would also need deployment-specific identity management, recovery procedures, access reviews, monitoring, and data retention decisions. Payment processing, tax calculation, warranty adjudication, purchase orders, refunds, and post-approval change orders are outside the implemented workflow.

Appointments use one service timezone and a fixed weekday working window. There is no travel-time calculation, fleet routing, holiday calendar, emergency queue, or customer notification service. SQLite serializes writes; the project makes no claim about multi-branch throughput or availability.

The source catalogue and the project's software have separate terms. Consult [data/README.md](data/README.md) for the source terms and [LICENSE](LICENSE) for the code license.
