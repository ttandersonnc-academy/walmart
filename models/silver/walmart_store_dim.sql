{{ config(
    materialized='incremental',
    incremental_strategy='merge',
    unique_key=['store_id', 'dept_id'],
    merge_update_columns=['store_type','store_size','update_dts'],
    alias='walmart_store_dim',
    schema='SILVER'
) }}


WITH dept AS (

    SELECT * FROM {{ ref('department') }}

),

str AS (

    SELECT * FROM {{ ref('store') }}

),

joined AS (

     -- Bronze department passes columns through as text; cast to real types
     -- here. The store casts match bronze store and keep this model working
     -- if bronze store stops casting too.
     SELECT DISTINCT
        s.store::NUMBER as store_id,
        d.dept::NUMBER as dept_id,
        s.type::VARCHAR as store_type,
        s.size::NUMBER as store_size,
        d.SOURCE_FILE_NAME as source_file_name,
        d.SOURCE_FILE_ROW_NUMBER as source_file_row_number,
        d.insert_dts as bronze_insert_dts,
        -- Where the store row came from, to pick the latest store row below
        s.insert_dts as store_insert_dts,
        s.SOURCE_FILE_NAME as store_source_file_name,
        s.SOURCE_FILE_ROW_NUMBER as store_source_file_row_number
    FROM str s
    LEFT JOIN dept d
        ON d.STORE::NUMBER = s.STORE::NUMBER

),

deduped AS (

    -- Exactly one row per key (store_id, dept_id), as the MERGE requires.
    -- Partition by the key only: if store_type or store_size were in the
    -- partition, two versions of a store (e.g. two stores files with different
    -- sizes) would both survive and the MERGE would fail on duplicate keys.
    -- The latest store row wins, then the latest department row.
    SELECT *
    FROM joined
    QUALIFY ROW_NUMBER() OVER (
        PARTITION BY store_id, dept_id
        ORDER BY store_insert_dts DESC,
                 store_source_file_name DESC,
                 store_source_file_row_number DESC,
                 bronze_insert_dts DESC,
                 source_file_name DESC,
                 source_file_row_number DESC
    ) = 1

)

SELECT DISTINCT
    store_id 
    ,dept_id
    ,store_type
    ,store_size
    ,source_file_name
    ,source_file_row_number
    ,CURRENT_TIMESTAMP()::TIMESTAMP_NTZ          AS insert_dts
    ,CURRENT_TIMESTAMP()::TIMESTAMP_NTZ          AS update_dts
FROM deduped

{% if is_incremental() %}
-- Only touch rows bronze has loaded since the last silver run
    WHERE bronze_insert_dts > (SELECT COALESCE(MAX(update_dts), '1900-01-01'::TIMESTAMP_NTZ) FROM {{ this }})
{% endif %}

