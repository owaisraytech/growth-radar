# Data contract

Version 1.0. Generated from `src/radar/ingest/contract.py` by `radar contract --out docs/data-contract.md`. Do not edit by hand.

Put one CSV per table in a folder (UTF-8, header row, ISO dates `YYYY-MM-DD`, `.` as decimal separator) and run `radar load <folder>`.

## `customers.csv`

One row per fictional customer site.

Primary key: `customer_id`

| Column | Type | Nulls | Allowed values / rule | Description |
|---|---|---|---|---|
| `customer_id` | VARCHAR | no |  | Customer key. |
| `name` | VARCHAR | no |  | Fictional customer name. |
| `industry` | VARCHAR | no | Life sciences, Chemicals, Specialty chemicals, Refining, LNG & gas, Power, Data centres, Sustainable fuels | Customer industry. |
| `country` | VARCHAR | no | UK, IE, DE, NL, BE, FR, IT, ES, CH, NO, SE, PL | Country code. |
| `installed_base` | VARCHAR | no | None, Small, Large | How much of our equipment the customer already runs. |

## `orders.csv`

One row per booked order line.

Primary key: `order_id`

| Column | Type | Nulls | Allowed values / rule | Description |
|---|---|---|---|---|
| `order_id` | VARCHAR | no |  | Order line key. *Added: Lets every alert link back to exact rows.* |
| `date` | DATE | no |  | Booking date. |
| `country` | VARCHAR | no | UK, IE, DE, NL, BE, FR, IT, ES, CH, NO, SE, PL | Country code. |
| `business_unit` | VARCHAR | no | Process Systems, Field Devices, Test & Safety | Business unit; fixed by product line. |
| `product_line` | VARCHAR | no | Control systems & software, Measurement instruments, Valves & actuators, Test & measurement, Safety & productivity tools | Product line. |
| `industry` | VARCHAR | no | Life sciences, Chemicals, Specialty chemicals, Refining, LNG & gas, Power, Data centres, Sustainable fuels | Customer industry. |
| `customer_id` | VARCHAR | no |  | Customer key (customers.customer_id). |
| `order_type` | VARCHAR | no | Greenfield project, Site expansion, Maintenance & spares | Type of order. |
| `value` | DOUBLE | no | >= 0 | Order value in EUR (units x net_price). |
| `units` | INTEGER | no | >= 1 | Units ordered. |
| `list_price` | DOUBLE | no | >= 0 | List price per unit in EUR. |
| `net_price` | DOUBLE | no | >= 0 | Price per unit after discount, in EUR. |
| `unit_cost` | DOUBLE | no | >= 0 | Standard cost per unit in EUR. *Added: Needed to show margin (story 2: 'margin looks fine').* |
| `salesperson_id` | VARCHAR | no |  | Salesperson key. |

## `sales.csv`

Invoiced value by month. Variance to plan is measured on this table.

Primary key: `month, customer_id, product_line, order_type`

| Column | Type | Nulls | Allowed values / rule | Description |
|---|---|---|---|---|
| `month` | DATE | no | first day of month | First day of the invoice month. |
| `country` | VARCHAR | no | UK, IE, DE, NL, BE, FR, IT, ES, CH, NO, SE, PL | Country code. |
| `business_unit` | VARCHAR | no | Process Systems, Field Devices, Test & Safety | Business unit; fixed by product line. |
| `product_line` | VARCHAR | no | Control systems & software, Measurement instruments, Valves & actuators, Test & measurement, Safety & productivity tools | Product line. |
| `industry` | VARCHAR | no | Life sciences, Chemicals, Specialty chemicals, Refining, LNG & gas, Power, Data centres, Sustainable fuels | Customer industry. |
| `customer_id` | VARCHAR | no |  | Customer key (customers.customer_id). |
| `order_type` | VARCHAR | no | Greenfield project, Site expansion, Maintenance & spares | Type of order. |
| `invoiced_value` | DOUBLE | no |  | Invoiced value in EUR. |

## `plan.csv`

Monthly sales target by country and product line.

Primary key: `month, country, product_line`

| Column | Type | Nulls | Allowed values / rule | Description |
|---|---|---|---|---|
| `month` | DATE | no | first day of month | First day of the plan month. |
| `country` | VARCHAR | no | UK, IE, DE, NL, BE, FR, IT, ES, CH, NO, SE, PL | Country code. |
| `product_line` | VARCHAR | no | Control systems & software, Measurement instruments, Valves & actuators, Test & measurement, Safety & productivity tools | Product line. |
| `plan_value` | DOUBLE | no | >= 0 | Target invoiced value in EUR. |

## `quotes.csv`

One row per quote sent to a customer.

Primary key: `quote_id`

| Column | Type | Nulls | Allowed values / rule | Description |
|---|---|---|---|---|
| `quote_id` | VARCHAR | no |  | Quote key. *Added: Lets alerts link back to exact rows.* |
| `date` | DATE | no |  | Date the quote was sent. |
| `customer_id` | VARCHAR | no |  | Customer key (customers.customer_id). *Added: Needed to find quotes by customer, country and product line (stories 2, 4, 6).* |
| `country` | VARCHAR | no | UK, IE, DE, NL, BE, FR, IT, ES, CH, NO, SE, PL | Country code. *Added: Needed to find quotes by customer, country and product line (stories 2, 4, 6).* |
| `product_line` | VARCHAR | no | Control systems & software, Measurement instruments, Valves & actuators, Test & measurement, Safety & productivity tools | Product line. *Added: Needed to find quotes by customer, country and product line (stories 2, 4, 6).* |
| `industry` | VARCHAR | no | Life sciences, Chemicals, Specialty chemicals, Refining, LNG & gas, Power, Data centres, Sustainable fuels | Customer industry. *Added: Needed to find quotes by customer, country and product line (stories 2, 4, 6).* |
| `order_type` | VARCHAR | no | Greenfield project, Site expansion, Maintenance & spares | Type of order. *Added: Needed to find quotes by customer, country and product line (stories 2, 4, 6).* |
| `value` | DOUBLE | no | >= 0 | Quoted value in EUR. |
| `outcome` | VARCHAR | no | Won, Lost, Open | Won, Lost or still Open. |
| `loss_reason` | VARCHAR | yes | Price, Lead time, Technical fit, Incumbent supplier, Project cancelled | Main reason given for a lost quote. |
| `days_to_follow_up` | INTEGER | yes | >= 0 | Days between sending the quote and first follow-up. |
| `salesperson_id` | VARCHAR | no |  | Salesperson key. *Added: Needed to find quotes by customer, country and product line (stories 2, 4, 6).* |

## `signals.csv`

External market signals (fictional news) about a customer or an industry.

Primary key: `signal_id`

| Column | Type | Nulls | Allowed values / rule | Description |
|---|---|---|---|---|
| `signal_id` | VARCHAR | no |  | Signal key. *Added: Lets alerts link back to exact rows.* |
| `date` | DATE | no |  | Date the signal was published. |
| `customer_id` | VARCHAR | yes |  | Customer key (customers.customer_id). |
| `industry` | VARCHAR | yes | Life sciences, Chemicals, Specialty chemicals, Refining, LNG & gas, Power, Data centres, Sustainable fuels | Customer industry. |
| `country` | VARCHAR | no | UK, IE, DE, NL, BE, FR, IT, ES, CH, NO, SE, PL | Country the signal relates to. |
| `type` | VARCHAR | no | New plant, Expansion, Funding, Safety incident, Shutdown | Kind of signal. |
| `headline` | VARCHAR | no |  | Fictional news headline. |
| `est_value` | DOUBLE | yes | >= 0 | Estimated investment value in EUR, if known. |

## Cross-table rules

- `customer_id` must exist in `customers.csv` (errors).
- `country` and `industry` on orders, sales and quotes must match the customer (errors).
- `business_unit` must match the product line (errors).
- A signal needs a `customer_id` or an `industry` (errors).
- `value` should equal `units x net_price` within 1% (warning).
- `net_price` should not exceed `list_price` (warning).
- Lost quotes should have a `loss_reason`; won and open quotes should not (warning).
- Extra columns are ignored (warning).
