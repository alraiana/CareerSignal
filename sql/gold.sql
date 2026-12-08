-- GOLD LAYER: dimensional model (two stars) built from the silver tables.
--   Star 1 (occupations): dim_occupation, dim_skill  ->  fact_occupation_skill, fact_task_ai
--   Star 2 (layoffs):     dim_state, dim_month       ->  fact_layoff
--   Plus one pre-aggregated summary table for the app (denormalized on purpose).
-- Re-runnable: drops and rebuilds everything.

DROP TABLE IF EXISTS gold_group_summary;
DROP TABLE IF EXISTS fact_layoff;
DROP TABLE IF EXISTS fact_task_ai;
DROP TABLE IF EXISTS fact_occupation_skill;
DROP TABLE IF EXISTS dim_month;
DROP TABLE IF EXISTS dim_state;
DROP TABLE IF EXISTS dim_skill;
DROP TABLE IF EXISTS dim_occupation;

-- ---------- Dimensions ----------
CREATE TABLE dim_occupation (
  occupation_key   INT AUTO_INCREMENT PRIMARY KEY,
  onet_code        CHAR(10)     NOT NULL,
  soc_code         CHAR(7)      NOT NULL,
  title            VARCHAR(255) NOT NULL,
  major_group      CHAR(2)      NOT NULL,
  major_group_name VARCHAR(100) NOT NULL,
  observed_exposure DECIMAL(6,4) NULL,
  exposure_tier    VARCHAR(10)  NOT NULL,   -- Low / Medium / High (terciles of exposure) or Unknown
  UNIQUE KEY uq_dim_occ_onet (onet_code),
  INDEX idx_dim_occ_group (major_group)
);

INSERT INTO dim_occupation
  (onet_code, soc_code, title, major_group, major_group_name, observed_exposure, exposure_tier)
SELECT o.onet_code, o.soc_code, o.title, o.major_group, m.name, e.observed_exposure,
       CASE t.tier_no WHEN 1 THEN 'Low' WHEN 2 THEN 'Medium' WHEN 3 THEN 'High' ELSE 'Unknown' END
FROM onet_occupation o
JOIN soc_major_group m ON m.major_group = o.major_group
LEFT JOIN soc_exposure e ON e.soc_code = o.soc_code
LEFT JOIN (
  SELECT soc_code, NTILE(3) OVER (ORDER BY observed_exposure) AS tier_no
  FROM soc_exposure
) t ON t.soc_code = o.soc_code;

CREATE TABLE dim_skill (
  skill_key    INT AUTO_INCREMENT PRIMARY KEY,
  element_id   VARCHAR(20)  NOT NULL,
  element_name VARCHAR(255) NOT NULL,
  skill_type   VARCHAR(20)  NOT NULL,
  UNIQUE KEY uq_dim_skill_element (element_id)
);

INSERT INTO dim_skill (element_id, element_name, skill_type)
SELECT element_id, element_name, skill_type FROM skill;

CREATE TABLE dim_state (
  state_key  INT AUTO_INCREMENT PRIMARY KEY,
  state_code CHAR(2) NOT NULL,
  UNIQUE KEY uq_dim_state_code (state_code)
);

INSERT INTO dim_state (state_code) SELECT state_code FROM state;

CREATE TABLE dim_month (
  month_key  INT PRIMARY KEY,            -- YYYYMM, e.g. 202301
  month      DATE        NOT NULL,
  year       SMALLINT    NOT NULL,
  month_num  TINYINT     NOT NULL,
  quarter    TINYINT     NOT NULL,
  year_month_label CHAR(7) NOT NULL      -- e.g. 2023-01
);

INSERT INTO dim_month (month_key, month, year, month_num, quarter, year_month_label)
SELECT DISTINCT YEAR(month) * 100 + MONTH(month), month, YEAR(month), MONTH(month),
       QUARTER(month), DATE_FORMAT(month, '%Y-%m')
FROM layoff_state_month;

-- ---------- Facts ----------
CREATE TABLE fact_occupation_skill (
  occupation_key INT NOT NULL,
  skill_key      INT NOT NULL,
  importance     DECIMAL(5,2) NULL,
  skill_level    DECIMAL(5,2) NULL,
  PRIMARY KEY (occupation_key, skill_key),
  CONSTRAINT fk_fos_occ   FOREIGN KEY (occupation_key) REFERENCES dim_occupation (occupation_key),
  CONSTRAINT fk_fos_skill FOREIGN KEY (skill_key)      REFERENCES dim_skill (skill_key)
);

INSERT INTO fact_occupation_skill (occupation_key, skill_key, importance, skill_level)
SELECT d.occupation_key, s.skill_key, os.importance, os.level
FROM occupation_skill os
JOIN dim_occupation d ON d.onet_code  = os.onet_code
JOIN dim_skill      s ON s.element_id = os.element_id;

-- Grain: one O*NET task of one occupation. task_id is a degenerate dimension.
CREATE TABLE fact_task_ai (
  occupation_key     INT NOT NULL,
  task_id            INT NOT NULL,
  automation_share   DECIMAL(8,6) NULL,
  augmentation_share DECIMAL(8,6) NULL,
  penetration        DECIMAL(8,6) NULL,
  PRIMARY KEY (occupation_key, task_id),
  CONSTRAINT fk_fta_occ FOREIGN KEY (occupation_key) REFERENCES dim_occupation (occupation_key)
);

INSERT INTO fact_task_ai (occupation_key, task_id, automation_share, augmentation_share, penetration)
SELECT d.occupation_key, u.task_id, u.automation_share, u.augmentation_share, u.penetration
FROM task_ai_usage u
JOIN dim_occupation d ON d.onet_code = u.onet_code;

-- Grain: one state in one month.
CREATE TABLE fact_layoff (
  state_key        INT NOT NULL,
  month_key        INT NOT NULL,
  workers_affected DECIMAL(12,2) NOT NULL,
  PRIMARY KEY (state_key, month_key),
  CONSTRAINT fk_fl_state FOREIGN KEY (state_key) REFERENCES dim_state (state_key),
  CONSTRAINT fk_fl_month FOREIGN KEY (month_key) REFERENCES dim_month (month_key)
);

INSERT INTO fact_layoff (state_key, month_key, workers_affected)
SELECT ds.state_key, YEAR(l.month) * 100 + MONTH(l.month), l.workers_affected
FROM layoff_state_month l
JOIN dim_state ds ON ds.state_code = l.state_code;

-- ---------- Pre-aggregated summary (denormalized on purpose; the app reads this) ----------
CREATE TABLE gold_group_summary AS
SELECT g.major_group, g.name AS major_group_name,
       e.occupations_with_exposure, e.avg_exposure,
       t.tasks_with_data, t.avg_automation, t.avg_augmentation
FROM soc_major_group g
LEFT JOIN (
  SELECT LEFT(soc_code, 2) AS mg, COUNT(*) AS occupations_with_exposure,
         ROUND(AVG(observed_exposure), 4) AS avg_exposure
  FROM soc_exposure GROUP BY LEFT(soc_code, 2)
) e ON e.mg = g.major_group
LEFT JOIN (
  SELECT d.major_group AS mg, COUNT(*) AS tasks_with_data,
         ROUND(AVG(f.automation_share), 4)   AS avg_automation,
         ROUND(AVG(f.augmentation_share), 4) AS avg_augmentation
  FROM fact_task_ai f
  JOIN dim_occupation d ON d.occupation_key = f.occupation_key
  WHERE f.automation_share IS NOT NULL
  GROUP BY d.major_group
) t ON t.mg = g.major_group;

-- ---------- Row-count check (expected: 1016, 35, 36, 90, 31850, 18681, 3240) ----------
SELECT 'dim_occupation' AS tbl, COUNT(*) AS n FROM dim_occupation
UNION ALL SELECT 'dim_skill', COUNT(*) FROM dim_skill
UNION ALL SELECT 'dim_state', COUNT(*) FROM dim_state
UNION ALL SELECT 'dim_month', COUNT(*) FROM dim_month
UNION ALL SELECT 'fact_occupation_skill', COUNT(*) FROM fact_occupation_skill
UNION ALL SELECT 'fact_task_ai', COUNT(*) FROM fact_task_ai
UNION ALL SELECT 'fact_layoff', COUNT(*) FROM fact_layoff
UNION ALL SELECT 'gold_group_summary', COUNT(*) FROM gold_group_summary;
