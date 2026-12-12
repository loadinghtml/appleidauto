-- 已有 v2 数据库执行一次；新安装请使用 db/db.sql，无须重复执行此脚本。
-- 未执行此脚本时面板仍可正常运行（自动降级为从 message 解析冷却信息）。
ALTER TABLE `account`
  ADD COLUMN `account_state` varchar(16) CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci DEFAULT NULL,
  ADD COLUMN `cooldown_until` int(10) unsigned DEFAULT NULL,
  ADD COLUMN `last_normal_check` datetime DEFAULT NULL;
