{{ config(
    materialized='table',
    transient=true,
    pre_hook=copy_csv(
        'FACT',
        ['Store','Date','Temperature','Fuel_Price','MarkDown1','MarkDown2','MarkDown3','MarkDown4','MarkDown5','CPI','Unemployment','IsHoliday'],
        var('fact_file_pattern')
    ),
    schema='BRONZE'
) }}

SELECT
    Store,
    Date,
    Temperature,
    Fuel_Price,
    MarkDown1,
    MarkDown2,
    MarkDown3,
    MarkDown4,
    MarkDown5,
    CPI,
    Unemployment,
    IsHoliday,
    INSERT_DTS,
    UPDATE_DTS,
    SOURCE_FILE_NAME,
    SOURCE_FILE_ROW_NUMBER
FROM {{ source('BRONZE', 'FACT') }}
