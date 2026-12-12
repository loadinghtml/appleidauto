-- 已有 v2 数据库执行一次；新安装请使用 db/db.sql，无须重复执行此脚本。
-- 为代理表增加 HTTP 503 冷却截止时间戳，使代理池自动跳过冷却中的代理。
ALTER TABLE `proxy`
  ADD COLUMN `cooldown_until` int(10) unsigned DEFAULT NULL;
