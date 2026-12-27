{{ config(
    materialized='incremental',
    incremental_strategy='merge',
    unique_key='date_id',
    merge_update_columns=['isholiday', 'source_file_name', 'source_file_row_number', 'update_dts'],
    alias='walmart_date_dim',
    schema='SILVER'
) }}


WITH deptdate AS (

    SELECT * FROM {{ ref('department') }}

),

deduped AS (
    -- One row per week; every store/dept row repeats the date, keep the latest
    -- date_id is a smart key (YYYYMMDD) so it is the same on every run and
    -- the fact table can compute it from the date without a lookup
    -- Bronze passes every column through as text; cast to real types here
    SELECT TO_NUMBER(TO_CHAR(date::DATE, 'YYYYMMDD'))  AS date_id
        ,date::DATE                          AS Date
        ,isholiday::BOOLEAN                  AS Isholiday
        ,source_file_name                    AS source_file_name
        ,source_file_row_number              AS source_file_row_number
        ,INSERT_DTS                          AS bronze_insert_dts
    FROM deptdate
    QUALIFY ROW_NUMBER() OVER (
        PARTITION BY date
        ORDER BY bronze_insert_dts DESC,
                 source_file_name DESC,
                 source_file_row_number DESC
    ) = 1

)

SELECT
    date_id
    ,date
    ,Isholiday
    ,source_file_name
    ,source_file_row_number
    ,CURRENT_TIMESTAMP()::TIMESTAMP_NTZ          AS insert_dts
    ,CURRENT_TIMESTAMP()::TIMESTAMP_NTZ          AS update_dts
FROM deduped

{% if is_incremental() %}
-- Only touch rows bronze has loaded since the last silver run
  WHERE bronze_insert_dts > (SELECT COALESCE(MAX(update_dts), '1900-01-01'::TIMESTAMP_NTZ) FROM {{ this }})
{% endif %}

