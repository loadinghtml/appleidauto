-- 已有 v2 数据库执行一次；新安装请使用 db/db.sql，无须重复执行此脚本。
-- 新增“优先使用邮件解锁（IMAP）”与“重置密保屏蔽”开关字段（默认均关闭，未执行此脚本时面板自动忽略新列不报错）。
ALTER TABLE `account`
  ADD COLUMN `enable_email_unlock` tinyint(1) NOT NULL DEFAULT '0',
  ADD COLUMN `email_imap_host` varchar(255) CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci DEFAULT '',
  ADD COLUMN `email_imap_port` int(10) unsigned NOT NULL DEFAULT '993',
  ADD COLUMN `email_imap_user` varchar(255) CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci DEFAULT '',
  ADD COLUMN `email_imap_pass` varchar(255) CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci DEFAULT '',
  ADD COLUMN `enable_block_security_reset` tinyint(1) NOT NULL DEFAULT '0';
