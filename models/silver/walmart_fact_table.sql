{{ config(
    materialized='incremental',
    incremental_strategy='merge',
    unique_key=['store_id', 'dept_id', 'date_id'],
    merge_update_columns=['Store_Weekly_sales','Fuel_price','Store_temperature','Unemployment','CPI','Markdown1','Markdown2','Markdown3','Markdown4','Markdown5'],
    alias='walmart_fact_table',
    schema='SILVER'
) }}


WITH fact AS (

    SELECT * FROM {{ ref('fact') }}

),

dept AS (

    SELECT * FROM {{ ref('silver_department') }}

),

joined AS (
     SELECT DISTINCT 
        d.Store_id  
        ,Dept_id
        -- FK to walmart_date_dim; same YYYYMMDD formula as the dim
        ,TO_NUMBER(TO_CHAR(d.sales_date, 'YYYYMMDD')) AS date_id
        ,f.date::DATE AS store_date
        ,d.Weekly_sales as Store_Weekly_sales    -- already NUMBER(18,2) in silver_department
        ,TRY_TO_DECIMAL(f.Fuel_price, 6, 3)          AS Fuel_price
        ,TRY_TO_DECIMAL(f.Temperature, 6, 2)         AS Store_temperature
        ,TRY_TO_DECIMAL(f.Unemployment, 6, 3)        AS Unemployment
        ,TRY_TO_DECIMAL(f.CPI, 12, 7)                AS CPI
        ,TRY_TO_DECIMAL(f.Markdown1, 18, 2)          AS Markdown1
        ,TRY_TO_DECIMAL(f.Markdown2, 18, 2)          AS Markdown2
        ,TRY_TO_DECIMAL(f.Markdown3, 18, 2)          AS Markdown3
        ,TRY_TO_DECIMAL(f.Markdown4, 18, 2)          AS Markdown4
        ,TRY_TO_DECIMAL(f.Markdown5, 18, 2)          AS Markdown5
        ,f.source_file_name
        ,f.source_file_row_number        
        ,f.insert_dts as bronze_insert_dts
    FROM fact f
    JOIN dept d
        ON f.store::NUMBER = d.store_id
        and f.date::DATE = d.sales_date
    -- WHERE f.store = 1 
    ORDER BY 1,2,3         
)

SELECT DISTINCT
    Store_id
    ,Dept_id
    ,date_id
    ,Store_date
    ,Store_Weekly_sales
    ,Fuel_price
    ,Store_temperature
    ,Unemployment
    ,CPI
    ,Markdown1
    ,Markdown2
    ,Markdown3
    ,Markdown4
    ,Markdown5
    ,source_file_name
    ,source_file_row_number
    ,CURRENT_TIMESTAMP()::TIMESTAMP_NTZ          AS insert_dts
    ,CURRENT_TIMESTAMP()::TIMESTAMP_NTZ          AS update_dts
FROM joined


{% if is_incremental() %}
-- Only touch rows bronze has loaded since the last silver run
    WHERE bronze_insert_dts > (SELECT COALESCE(MAX(update_dts), '1900-01-01'::TIMESTAMP_NTZ) FROM {{ this }})
{% endif %}

