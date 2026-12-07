--- Q: How have layoffs changed year over year in each state?

WITH yearly AS (
  SELECT state_code, YEAR(month) AS yr, SUM(workers_affected) AS total
  FROM layoff_state_month
  WHERE month < '2026-01-01'
  GROUP BY state_code, YEAR(month)
)
SELECT state_code, yr, total,
       total - LAG(total) OVER (PARTITION BY state_code ORDER BY yr) AS change_vs_prior_year
FROM yearly
ORDER BY yr DESC, total DESC;

