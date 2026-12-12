-- Pro features: backup account failover & App Store disabled detection
ALTER TABLE `account`
  ADD COLUMN `is_backup` tinyint(1) NOT NULL DEFAULT 0 COMMENT '是否为备用号（主号异常时自动顶替）',
  ADD COLUMN `appstore_disabled` tinyint(1) NOT NULL DEFAULT 0 COMMENT '是否被 App Store 单禁';
