-- What changed in SILVER.WALMART_STORE_DIM in the most recent dbt build?
--
-- WALMART_STORE_DIM is SCD1 (dbt MERGEs into it and overwrites old values), so it keeps
-- no history of its own. This script uses Snowflake Time Travel to compare the table
-- now with how it looked just BEFORE the last MERGE that dbt ran into it.
--
-- Run it in a Snowsight worksheet (Run All).
-- Limits:
--   * The table is transient with 1 day of Time Travel, so this only works for a
--     build in the last 24 hours.
--   * The bronze STORE table can't be compared this way: dbt recreates it on every build
--     (create or replace), so its previous copy is not reachable with Time Travel.
--   * SCD1 never deletes, so 'removed' only appears after a --full-refresh.

use database PC_DBT_DB;

-- 1. Find the query id of the most recent successful MERGE into the store dim.
set last_merge = (
    select query_id
    from table(information_schema.query_history(
        end_time_range_start => dateadd('day', -1, current_timestamp()),
        result_limit         => 10000))
    where query_type = 'MERGE'
      and execution_status = 'SUCCESS'
      and query_text ilike '%merge into%silver.walmart_store_dim%'
    order by start_time desc
    limit 1
);

select $last_merge as last_merge_query_id;

-- 2. Compare the table before that MERGE with the table now, one row per store.
with before_load as (
    select store_id, dept_id, store_type, store_size
    from SILVER.WALMART_STORE_DIM before (statement => $last_merge)
),
after_load as (
    select store_id, dept_id, store_type, store_size
    from SILVER.WALMART_STORE_DIM
),
diff as (
    select
        coalesce(a.store_id, b.store_id) as store_id,
        coalesce(a.dept_id,  b.dept_id)  as dept_id,
        case
            when b.store_id is null then 'added'
            when a.store_id is null then 'removed'
            else 'changed'
        end                              as change_type,
        b.store_type                     as old_store_type,
        a.store_type                     as new_store_type,
        b.store_size                     as old_store_size,
        a.store_size                     as new_store_size
    from after_load a
    full outer join before_load b
        on a.store_id = b.store_id
       and a.dept_id  = b.dept_id
    where b.store_id is null
       or a.store_id is null
       or not equal_null(a.store_type, b.store_type)
       or not equal_null(a.store_size, b.store_size)
)
select
    store_id,
    change_type,
    count(*)                                   as dept_rows,
    listagg(dept_id, ', ') within group (order by dept_id) as dept_ids,
    any_value(old_store_type)                  as old_store_type,
    any_value(new_store_type)                  as new_store_type,
    any_value(old_store_size)                  as old_store_size,
    any_value(new_store_size)                  as new_store_size
from diff
group by store_id, change_type
order by store_id, change_type;
