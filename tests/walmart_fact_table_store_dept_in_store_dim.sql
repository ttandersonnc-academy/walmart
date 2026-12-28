-- Foreign key test: every current fact row's (store_id, dept_id) must exist in
-- walmart_store_dim, whose key is that pair. The built-in relationships test
-- only checks one column, so the pair is checked here.
-- Returns one row per missing store/dept pair; the test fails if any are returned.

select
    f.store_id,
    f.dept_id,
    count(*) as fact_rows
from {{ ref('walmart_fact_table') }} f
left join {{ ref('walmart_store_dim') }} s
    on  s.store_id = f.store_id
    and s.dept_id  = f.dept_id
where f.vrsn_end_date is null
  and s.store_id is null
group by f.store_id, f.dept_id
