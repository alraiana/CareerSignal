--- Q1: How have layoffs changed year over year in each state?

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

-- Q2: Which occupations have the highest observed AI exposure?  (window function)
SELECT soc_code, title, observed_exposure,
       RANK() OVER (ORDER BY observed_exposure DESC) AS exposure_rank
FROM soc_exposure
ORDER BY exposure_rank
LIMIT 20;

-- Q3: How does AI exposure vary across occupation groups?  (CTE + join)
WITH grp AS (
  SELECT LEFT(soc_code, 2) AS major_group,
         COUNT(*) AS occupations,
         AVG(observed_exposure) AS avg_exposure
  FROM soc_exposure
  GROUP BY LEFT(soc_code, 2)
)
SELECT m.name AS occupation_group, g.occupations, ROUND(g.avg_exposure, 4) AS avg_exposure
FROM grp g
JOIN soc_major_group m ON m.major_group = g.major_group
ORDER BY g.avg_exposure DESC;

-- Q4: Is AI use in each occupation group closer to automation or augmentation?  (3-table join)
SELECT m.name AS occupation_group, COUNT(*) AS tasks_with_data,
       ROUND(AVG(u.automation_share), 3)   AS avg_automation,
       ROUND(AVG(u.augmentation_share), 3) AS avg_augmentation
FROM task_ai_usage u
JOIN onet_occupation o ON o.onet_code = u.onet_code
JOIN soc_major_group m ON m.major_group = o.major_group
WHERE u.automation_share IS NOT NULL
GROUP BY m.name
HAVING COUNT(*) >= 30
ORDER BY avg_automation DESC;
