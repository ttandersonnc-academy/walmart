-- The snapshot needs exactly one source row per store / dept / week.
-- Returns the keys that appear more than once in walmart_fact_current.
SELECT store_id, dept_id, date_id, COUNT(*) AS n
FROM {{ ref('walmart_fact_current') }}
GROUP BY store_id, dept_id, date_id
HAVING COUNT(*) > 1
