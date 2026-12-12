-- 已有 v2 数据库执行一次；新安装请使用 db/db.sql，无须重复执行此脚本。
-- 为分享页增加独立的 API 开关（默认开启，不影响原有分享页行为）。
ALTER TABLE `share`
  ADD COLUMN `api_enable` tinyint(1) NOT NULL DEFAULT '1';
