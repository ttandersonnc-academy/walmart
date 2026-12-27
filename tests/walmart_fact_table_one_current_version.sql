-- SCD2 check: each store / dept / week has at most one current version
-- (vrsn_end_date IS NULL). Returns the keys that break that rule.
SELECT store_id, dept_id, date_id, COUNT(*) AS current_versions
FROM {{ ref('walmart_fact_table') }}
WHERE vrsn_end_date IS NULL
GROUP BY store_id, dept_id, date_id
HAVING COUNT(*) > 1
