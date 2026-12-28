# Walmart sales analysis: Snowflake + dbt

An ELT pipeline that loads weekly Walmart sales CSVs from S3 into Snowflake, models them into a star schema with dbt (two SCD1 dimensions and an SCD2 fact table), and produces sales reports in Python with Plotly.

```
S3 (raw CSVs) ──► Snowflake stage ──► BRONZE (raw, all text) ──► SILVER (typed star schema) ──► Python / Plotly reports
                                       copy_csv macro              dbt models + snapshot           reports/walmart_report.py
```

## Contents

- [Data sources](#data-sources)
- [Architecture](#architecture)
- [Star schema](#star-schema)
- [How SCD1 and SCD2 work here](#how-scd1-and-scd2-work-here)
- [Running the project](#running-the-project)
- [Tests](#tests)
- [Reports](#reports)
- [Extras](#extras)
- [Naming differences from the brief](#naming-differences-from-the-brief)
- [Project layout](#project-layout)

## Data sources

Three CSV files in `s3://ft-walmart-project/raw/`, read through the Snowflake stage `PC_DBT_DB.PUBLIC.WALMARTS3STAGE`:

| File | Grain | Columns |
|---|---|---|
| `department.csv` | store × dept × week (421,570 rows) | Store, Dept, Date, Weekly_Sales, IsHoliday |
| `stores.csv` | store (45 rows) | Store, Type, Size |
| `fact.csv` | store × week (8,190 rows) | Store, Date, Temperature, Fuel_Price, MarkDown1–5, CPI, Unemployment, IsHoliday |

The data covers 45 stores, 81 departments and 143 weeks, from 5 Feb 2010 to 26 Oct 2012.

## Architecture

### Bronze: raw landing (`models/bronze/`, schema `BRONZE`)

- Each bronze model has a `pre_hook` that calls the **`copy_csv` macro** (`macros/copy_csv.sql`). The macro:
  1. creates the landing table if it doesn't exist (every data column `VARCHAR`);
  2. deletes the old rows, but only if a matching file exists in the stage, so a missing file never empties the table;
  3. runs `COPY INTO … FORCE = TRUE`, adding audit columns `INSERT_DTS`, `UPDATE_DTS`, `SOURCE_FILE_NAME` and `SOURCE_FILE_ROW_NUMBER`.
- **Bronze keeps every column as text, exactly as it arrived.** No casting happens here, so a bad value (such as `NA` in the markdown columns) can never fail the load.
- Bronze tables are transient, because they can always be reloaded from S3.

### Silver: typed star schema (`models/silver/`, `snapshots/`, schema `SILVER`)

- All type casting happens in silver. `TRY_TO_DECIMAL` turns the `NA` values in `fact.csv` into `NULL`.
- Two SCD1 dimensions (incremental `MERGE` models) and one SCD2 fact table (a dbt snapshot).
- Every row keeps `source_file_name` and `source_file_row_number`, so it can be traced back to its CSV line.

| Object | Type | Purpose |
|---|---|---|
| `silver_department` (`SILVER.DEPARTMENT`) | incremental (SCD1) | Typed, de-duplicated weekly sales by store, dept and week |
| `walmart_date_dim` | incremental (SCD1) | Date dimension |
| `walmart_store_dim` | incremental (SCD1) | Store dimension |
| `walmart_fact_current` | view | Current state of every store / dept / week, the input to the snapshot |
| `walmart_fact_table` | snapshot (SCD2) | Fact table with full version history |
| `walmart_fact_changes` | view | One row per change in the fact table (see [Extras](#extras)) |

## Star schema

```
                 walmart_date_dim
                 (date_id PK)
                        │
walmart_store_dim ──────┼────── walmart_fact_table
(store_id, dept_id PK)        (store_id, dept_id, date_id FK; SCD2)
```

### `WALMART_DATE_DIM` (SCD1)

| Column | Type | Notes |
|---|---|---|
| `date_id` (PK) | NUMBER | Smart key `YYYYMMDD`, so it's stable between runs and the fact can compute it without a lookup |
| `date` | DATE | Week date |
| `isholiday` | BOOLEAN | Holiday week flag |
| `source_file_name`, `source_file_row_number` | | Lineage |
| `insert_dts`, `update_dts` | TIMESTAMP_NTZ | First insert / last update |

### `WALMART_STORE_DIM` (SCD1)

| Column | Type | Notes |
|---|---|---|
| `store_id` (PK) | NUMBER | |
| `dept_id` (PK) | NUMBER | |
| `store_type` | VARCHAR | A, B or C |
| `store_size` | NUMBER | Square feet |
| `source_file_name`, `source_file_row_number` | | Lineage |
| `insert_dts`, `update_dts` | TIMESTAMP_NTZ | First insert / last update |

### `WALMART_FACT_TABLE` (SCD2)

| Column | Type | Notes |
|---|---|---|
| `store_id`, `dept_id` (FK) | NUMBER | To `walmart_store_dim` |
| `date_id` (FK) | NUMBER | To `walmart_date_dim` |
| `store_date` | DATE | |
| `store_size` | NUMBER | Store size when this version was inserted |
| `store_weekly_sales` | NUMBER(18,2) | |
| `fuel_price` | NUMBER(6,3) | |
| `store_temperature` | NUMBER(6,2) | °F |
| `unemployment` | NUMBER(6,3) | |
| `cpi` | NUMBER(12,7) | |
| `markdown1` … `markdown5` | NUMBER(18,2) | `NULL` where the source had `NA` (markdowns start in Nov 2011) |
| `vrsn_start_date` | TIMESTAMP_NTZ | When this version became current |
| `vrsn_end_date` | TIMESTAMP_NTZ | When it was replaced; **`NULL` = current version** |
| `insert_dts`, `update_dts` | TIMESTAMP_NTZ | When this version was inserted |
| `scd_id` | VARCHAR | Unique id of each version |
| `source_file_name`, `source_file_row_number` | | Lineage |

To query the current state, filter on `WHERE vrsn_end_date IS NULL`.

## How SCD1 and SCD2 work here

**SCD1 (both dimensions): upsert.**
The models are `incremental` with `incremental_strategy='merge'` on the primary key. A changed value overwrites the old one and `update_dts` is refreshed, while `insert_dts` keeps the original insert time (`merge_update_columns` leaves it out). Each model de-duplicates to exactly one row per key before the merge.

**SCD2 (fact table): dbt snapshot** (`snapshots/walmart_fact_table.yml`).
On every run the snapshot compares `walmart_fact_current` with the current version of each `(store_id, dept_id, date_id)`:

| What happened in the CSVs | What the snapshot does |
|---|---|
| A measure changed (sales, fuel price, temperature, unemployment, CPI, markdowns) | Sets `vrsn_end_date` on the current row and inserts a new version with `vrsn_start_date` |
| A new store / dept / week appeared | Inserts it as its first version |
| A store / dept / week disappeared | Sets `vrsn_end_date` on its current row (`hard_deletes: invalidate`) |
| Nothing changed | Nothing |

- It uses the `check` strategy on the 10 measures only, so reloading identical files never creates new versions. `store_size`, `insert_dts` and the lineage columns are stored but don't trigger new versions.
- The snapshot table is **permanent, not transient** (`transient: false`). It holds history that can't be rebuilt from the CSVs, so it keeps Snowflake's 7-day Fail-safe.

## Running the project

### Prerequisites

- A Snowflake account with the stage `PC_DBT_DB.PUBLIC.WALMARTS3STAGE` and file format `CSVFormat`
- dbt (developed with dbt Fusion 2.0 and dbt Cloud)
- Python 3.10+ for the reports

### Connection

Add a `default` profile to `~/.dbt/profiles.yml`. **Never commit this file.**

```yaml
default:
  target: dev
  outputs:
    dev:
      type: snowflake
      account: <account-identifier>
      user: <user>
      private_key_path: <path to rsa_key.p8>   # or password: ...
      role: PC_DBT_ROLE
      warehouse: COMPUTE_WH
      database: PC_DBT_DB
      schema: BRONZE
      threads: 4
```

Check it with `dbt debug`.

### Load and build

| Command | When |
|---|---|
| `dbt build` | **Normal run.** Reloads all CSVs from S3, builds bronze and silver, takes the snapshot and runs every test, in dependency order. |
| `dbt build --full-refresh -s silver_department walmart_store_dim` | After **removing rows** from a CSV. SCD1 merges never delete, so the incremental tables need a rebuild. |
| `dbt snapshot` | Snapshot only. It does **not** reload the CSVs, so after uploading new files use `dbt build`. |

> ⚠️ Don't run `--full-refresh` on the snapshot: that would drop the version history.

## Tests

`dbt build` runs 35 tests (`dbt test` runs them on their own):

- **Not null / unique / accepted values** on keys and flags (`models/silver/schema.yml`, `snapshots/walmart_fact_table.yml`)
- **Foreign keys against the dimensions** (not bronze):
  - `walmart_fact_table.store_id` → `walmart_store_dim`
  - `walmart_fact_table.date_id` → `walmart_date_dim`
  - `silver_department.store_id` → `walmart_store_dim`
- **Singular tests** (`tests/`):
  - `walmart_fact_table_store_dept_in_store_dim`: every current fact `(store_id, dept_id)` exists in the store dimension
  - `walmart_fact_table_one_current_version`: no key has more than one current version
  - `walmart_fact_current_unique_key`: the snapshot input is unique on `(store_id, dept_id, date_id)`

## Reports

`reports/walmart_report.py` connects to Snowflake from Python, reusing the dbt profile above, so the script holds no credentials. It reads the star schema and writes one interactive HTML report.

```
pip install -r reports/requirements.txt
python reports/walmart_report.py
# → reports/output/walmart_sales_report.html  (git-ignored)
```

It has one chart for each required report:

| # | Report | Chart |
|---|---|---|
| 1 | Weekly sales by store and holiday | Average weekly sales per store, holiday vs normal weeks |
| 2 | Weekly sales by temperature and year | Average sales per store by 10 °F band, one line per year |
| 3 | Weekly sales by store size | Store size vs average weekly sales, coloured by type |
| 4 | Weekly sales by store type and month | Average weekly sales per store by month, one line per type |
| 5 | Markdown sales by year and store | Markdown 1–5 by year, with a store dropdown |
| 6 | Weekly sales by store type | Total sales per store, sorted and coloured by type |
| 7 | Fuel price by year | Average fuel price per week, with yearly averages |
| 8 | Weekly sales by year, month and date | Total weekly sales with holiday weeks marked, plus a zoom slider |
| 9 | Weekly sales by CPI | CPI vs store weekly sales |
| 10 | Department-wise weekly sales | Top 20 departments; the data table lists all 81 |

Fuel price, temperature, CPI and markdowns are per-store, per-week values that repeat on every department row. The report takes them once per store-week rather than summing them across departments.

## Extras

Beyond the brief:

- **`WALMART_FACT_CHANGES` view**: one row per change in the SCD2 fact table, with `change_type` (`updated` / `inserted` / `deleted`), `changed_columns`, the old and new value of each measure, and `is_latest_run` to filter to the most recent build.
  ```sql
  select * from SILVER.WALMART_FACT_CHANGES where is_latest_run;
  ```
- **`analyses/store_dim_changes.sql`**: uses Snowflake Time Travel to show what changed in the SCD1 store dimension in the last `dbt build`, which the dimension itself doesn't keep. Run it in Snowsight within 24 hours of the build.
- **Lineage columns** (`source_file_name`, `source_file_row_number`) on every table.

## Naming differences from the brief

The brief allows datatypes to change and fields to be added. These columns use different names, for consistency across the project:

| Brief | This project | Why |
|---|---|---|
| `Insert_date`, `Update_date` | `insert_dts`, `update_dts` | They are timestamps, not dates; same name in every table |
| `Temperature` | `store_temperature` | Matches the `store_` prefix on the other fact measures |
| `Store_Date` (date dimension) | `date` | The fact table has `store_date`; the date dimension holds the calendar date |
| `Isholiday` varchar | `isholiday` BOOLEAN | Type change allowed by the brief |

## Project layout

```
walmart_dbt/
├── dbt_project.yml          # project config and vars (database, schemas, stage, file patterns)
├── macros/
│   ├── copy_csv.sql         # S3 → bronze loader used as a pre_hook
│   └── generate_schema.sql  # use the custom schema name as-is (BRONZE / SILVER)
├── models/
│   ├── bronze/              # department, store, fact: raw text + audit columns
│   └── silver/              # silver_department, date/store dims, fact_current, fact_changes
├── snapshots/
│   └── walmart_fact_table.yml   # SCD2 fact table
├── tests/                   # singular data tests
├── analyses/
│   └── store_dim_changes.sql    # Time Travel diff of the store dimension
└── reports/
    ├── walmart_report.py    # Plotly report
    └── requirements.txt
```
