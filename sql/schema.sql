-- CareerSignal relational model (MySQL 8). Normalized, 8 tables.
-- Run once against the `careersignal` database.

CREATE TABLE IF NOT EXISTS state (
  state_code CHAR(2) PRIMARY KEY
);

-- WARN layoffs: workers affected per state per month (36-state complete panel, 2019-01..2026-06).
-- Missing state-months are simply absent (no data), never zero.
CREATE TABLE IF NOT EXISTS layoff_state_month (
  state_code      CHAR(2)       NOT NULL,
  month           DATE          NOT NULL,
  workers_affected DECIMAL(12,2) NOT NULL,
  PRIMARY KEY (state_code, month),
  CONSTRAINT fk_layoff_state FOREIGN KEY (state_code) REFERENCES state (state_code),
  CONSTRAINT chk_layoff_nonneg CHECK (workers_affected >= 0)
);

-- O*NET detailed occupations (8-character code, e.g. 11-1011.00). Many onet_codes per soc_code.
CREATE TABLE IF NOT EXISTS onet_occupation (
  onet_code   CHAR(10)     PRIMARY KEY,
  soc_code    CHAR(7)      NOT NULL,
  major_group CHAR(2)      NOT NULL,
  title       VARCHAR(255) NOT NULL,
  description TEXT,
  INDEX idx_onet_soc (soc_code)
);

-- Anthropic observed AI exposure, one row per 6-digit SOC code.
CREATE TABLE IF NOT EXISTS soc_exposure (
  soc_code          CHAR(7)      PRIMARY KEY,
  title             VARCHAR(255) NOT NULL,
  observed_exposure DECIMAL(6,4) NOT NULL,
  CONSTRAINT chk_exposure_range CHECK (observed_exposure BETWEEN 0 AND 1)
);

CREATE TABLE IF NOT EXISTS skill (
  element_id   VARCHAR(20)  PRIMARY KEY,
  element_name VARCHAR(255) NOT NULL,
  skill_type   ENUM('essential', 'transferable') NOT NULL
);

-- Many-to-many between occupations and skills, with O*NET importance (1-5) and level (0-7).
CREATE TABLE IF NOT EXISTS occupation_skill (
  onet_code  CHAR(10)    NOT NULL,
  element_id VARCHAR(20) NOT NULL,
  importance DECIMAL(5,2),
  level      DECIMAL(5,2),
  PRIMARY KEY (onet_code, element_id),
  CONSTRAINT fk_os_occ   FOREIGN KEY (onet_code)  REFERENCES onet_occupation (onet_code),
  CONSTRAINT fk_os_skill FOREIGN KEY (element_id) REFERENCES skill (element_id)
);

CREATE TABLE IF NOT EXISTS task (
  onet_code CHAR(10) NOT NULL,
  task_id   INT      NOT NULL,
  task_text TEXT     NOT NULL,
  task_type VARCHAR(20),
  PRIMARY KEY (onet_code, task_id),
  CONSTRAINT fk_task_occ FOREIGN KEY (onet_code) REFERENCES onet_occupation (onet_code)
);

-- Anthropic task-level usage patterns, matched to O*NET tasks by normalized task text.
-- automation_share = directive + feedback_loop; augmentation_share = task_iteration + validation + learning.
CREATE TABLE IF NOT EXISTS task_ai_usage (
  onet_code          CHAR(10) NOT NULL,
  task_id            INT      NOT NULL,
  feedback_loop      DECIMAL(8,6),
  directive          DECIMAL(8,6),
  task_iteration     DECIMAL(8,6),
  validation         DECIMAL(8,6),
  learning           DECIMAL(8,6),
  filtered           DECIMAL(8,6),
  automation_share   DECIMAL(8,6),
  augmentation_share DECIMAL(8,6),
  penetration        DECIMAL(8,6),
  PRIMARY KEY (onet_code, task_id),
  CONSTRAINT fk_usage_task FOREIGN KEY (onet_code, task_id) REFERENCES task (onet_code, task_id)
);

-- Rejection records 
CREATE TABLE IF NOT EXISTS rejected_record (
  reject_id   BIGINT AUTO_INCREMENT PRIMARY KEY,
  source      VARCHAR(30)  NOT NULL,
  table_name  VARCHAR(50)  NOT NULL,
  reason      VARCHAR(80)  NOT NULL,
  row_key     VARCHAR(255) NOT NULL,
  detail      VARCHAR(255) NULL,
  rejected_at TIMESTAMP    NOT NULL DEFAULT CURRENT_TIMESTAMP,
  INDEX idx_reject_reason (table_name, reason);
