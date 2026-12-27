{{ config(
    materialized='incremental',
    incremental_strategy='merge',
    unique_key=['store_id', 'dept_id','store_date'],
    merge_update_columns=['Store_Weekly_sales','Fuel_price','Store_temperature','Unemployment','CPI','Markdown1','Markdown2','Markdown3','Markdown4','Markdown5'],
    alias='walmart_fact_table',
    schema='SILVER'
) }}


WITH fact AS (

    SELECT * FROM {{ ref('fact') }}

),

dept AS (

    SELECT * FROM {{ ref('department') }}

),

joined AS (
     SELECT DISTINCT 
        d.Store_id  
        ,Dept_id
        ,f.date AS store_date
        ,Weekly_sales as Store_Weekly_sales
        ,Fuel_price
        ,Temperature as Store_temperature
        ,Unemployment
        ,CPI
        ,Markdown1
        ,Markdown2
        ,Markdown3
        ,Markdown4
        ,Markdown5
        ,f.source_file_name
        ,f.source_file_row_number        
        ,f.insert_dts as bronze_insert_dts
    FROM fact f
    JOIN PC_DBT_DB.SILVER.DEPARTMENT d
        ON f.store = d.store_id      
        and f.date = d.sales_date
    -- WHERE f.store = 1 
    ORDER BY 1,2,3         
)

SELECT DISTINCT
    Store_id
    ,Dept_id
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

