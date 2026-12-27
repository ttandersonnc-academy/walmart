{#
    Current state of the Walmart fact: one row per store / dept / week, with
    the latest values from bronze. This is the source for the SCD2 snapshot
    `walmart_fact_table` (snapshots/walmart_fact_table.yml), which keeps the
    version history. Built as a view, so the snapshot always compares against
    what bronze holds right now.
#}
{{ config(
    materialized='view',
    schema='SILVER'
) }}

WITH fact AS (

    SELECT * FROM {{ ref('fact') }}

),

dept AS (

    SELECT * FROM {{ ref('silver_department') }}

)

SELECT
    d.store_id
    ,d.dept_id
    -- FK to walmart_date_dim; same YYYYMMDD formula as the dim
    ,TO_NUMBER(TO_CHAR(d.sales_date, 'YYYYMMDD'))  AS date_id
    ,f.date::DATE                                 AS store_date
    ,d.weekly_sales                               AS store_weekly_sales
    -- fact.csv writes missing values as 'NA'; TRY_TO_DECIMAL makes them NULL
    ,TRY_TO_DECIMAL(f.fuel_price, 6, 3)           AS fuel_price
    ,TRY_TO_DECIMAL(f.temperature, 6, 2)          AS store_temperature
    ,TRY_TO_DECIMAL(f.unemployment, 6, 3)         AS unemployment
    ,TRY_TO_DECIMAL(f.cpi, 12, 7)                 AS cpi
    ,TRY_TO_DECIMAL(f.markdown1, 18, 2)           AS markdown1
    ,TRY_TO_DECIMAL(f.markdown2, 18, 2)           AS markdown2
    ,TRY_TO_DECIMAL(f.markdown3, 18, 2)           AS markdown3
    ,TRY_TO_DECIMAL(f.markdown4, 18, 2)           AS markdown4
    ,TRY_TO_DECIMAL(f.markdown5, 18, 2)           AS markdown5
    ,f.source_file_name
    ,f.source_file_row_number
FROM fact f
JOIN dept d
    ON  f.store::NUMBER = d.store_id
    AND f.date::DATE    = d.sales_date
