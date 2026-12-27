{#
    Every change the walmart_fact_table snapshot has recorded, one row per
    store / dept / week per change, with old and new values side by side.

      change_type   updated  - a measure changed; old_* and new_* both filled
                    inserted - a key first appeared after the initial load
                    deleted  - a key disappeared from the source (old_* only)
      change_run    when the snapshot run recorded the change
      is_latest_run TRUE for changes from the most recent run that changed
                    anything

    After `dbt build`:  SELECT * FROM SILVER.WALMART_FACT_CHANGES WHERE is_latest_run;
    The initial load is not listed as changes.
#}
{{ config(
    materialized='view',
    schema='SILVER'
) }}

{%- set measures = ['store_weekly_sales', 'fuel_price', 'store_temperature', 'unemployment', 'cpi',
                    'markdown1', 'markdown2', 'markdown3', 'markdown4', 'markdown5'] -%}

WITH versions AS (

    SELECT
        *,
        ROW_NUMBER() OVER (PARTITION BY store_id, dept_id, date_id ORDER BY vrsn_start_date) AS version_no,
        LEAD(vrsn_start_date) OVER (PARTITION BY store_id, dept_id, date_id ORDER BY vrsn_start_date) AS next_vrsn_start_date
        {%- for m in measures %}
        ,LAG({{ m }}) OVER (PARTITION BY store_id, dept_id, date_id ORDER BY vrsn_start_date) AS prev_{{ m }}
        {%- endfor %}
    FROM {{ ref('walmart_fact_table') }}

),

initial_load AS (

    SELECT MIN(vrsn_start_date) AS initial_load_at FROM versions

),

changes AS (

    -- updated / inserted: a version that replaced an older one, or a key
    -- that first appeared after the initial load
    SELECT
        IFF(v.version_no > 1, 'updated', 'inserted')  AS change_type,
        v.vrsn_start_date                             AS change_run,
        v.store_id, v.dept_id, v.date_id, v.store_date
        {%- for m in measures %}
        ,v.prev_{{ m }}  AS old_{{ m }}
        ,v.{{ m }}       AS new_{{ m }}
        {%- endfor %}
    FROM versions v
    CROSS JOIN initial_load i
    WHERE v.version_no > 1
       OR v.vrsn_start_date > i.initial_load_at

    UNION ALL

    -- deleted: the last version of a key was ended and nothing replaced it
    SELECT
        'deleted'          AS change_type,
        v.vrsn_end_date    AS change_run,
        v.store_id, v.dept_id, v.date_id, v.store_date
        {%- for m in measures %}
        ,v.{{ m }}  AS old_{{ m }}
        ,NULL       AS new_{{ m }}
        {%- endfor %}
    FROM versions v
    WHERE v.vrsn_end_date IS NOT NULL
      AND v.next_vrsn_start_date IS NULL

)

SELECT
    change_type,
    change_run,
    change_run = MAX(change_run) OVER ()  AS is_latest_run,
    -- which measures differ, e.g. 'fuel_price, cpi' (blank for inserts/deletes)
    IFF(change_type = 'updated',
        ARRAY_TO_STRING(ARRAY_CONSTRUCT_COMPACT(
            {%- for m in measures %}
            IFF(EQUAL_NULL(old_{{ m }}, new_{{ m }}), NULL, '{{ m }}'){{ ',' if not loop.last }}
            {%- endfor %}
        ), ', '),
        NULL)                             AS changed_columns,
    store_id,
    dept_id,
    date_id,
    store_date
    {%- for m in measures %}
    ,old_{{ m }}
    ,new_{{ m }}
    {%- endfor %}
FROM changes
