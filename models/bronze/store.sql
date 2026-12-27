{{ config(
    materialized='table',
    transient=true,
    pre_hook=copy_csv(
        'STORE',
        ['STORE','TYPE','SIZE'],
        var('store_file_pattern')
    ),
    schema='BRONZE'
) }}

SELECT
    STORE,
    TYPE,
    SIZE,
    INSERT_DTS,
    UPDATE_DTS,
    SOURCE_FILE_NAME,
    SOURCE_FILE_ROW_NUMBER
FROM {{ source('BRONZE', 'STORE') }}
