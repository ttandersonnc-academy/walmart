{{ config(
    materialized='table',
    transient=true,
    pre_hook=copy_csv(
        'DEPARTMENT',
        ['STORE','DEPT','DATE','WEEKLY_SALES','ISHOLIDAY'],
        var('dept_file_pattern')
    ),
    schema='BRONZE'
) }}

SELECT
    STORE,
    DEPT,
    DATE,
    WEEKLY_SALES,
    ISHOLIDAY,
    INSERT_DTS,
    UPDATE_DTS,
    SOURCE_FILE_NAME,
    SOURCE_FILE_ROW_NUMBER
FROM {{ source('BRONZE', 'DEPARTMENT') }}
