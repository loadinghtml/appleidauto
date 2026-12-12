<?php
// +----------------------------------------------------------------------
// | 会话设置
// +----------------------------------------------------------------------

return [
    // session name
    'name'           => 'PHPSESSID',
    // SESSION_ID的提交变量,解决flash上传跨域
    'var_session_id' => '',
    // 驱动方式 支持file cache
    'type'           => 'file',
    // 存储连接标识 当type使用cache的时候有效
    'store'          => null,
    // 过期时间（默认 7 天 = 604800 秒，可通过 .env 的 SESSION_EXPIRE 自定义）
    'expire'         => (int)(env('session.expire') ?: env('SESSION_EXPIRE', 604800)),
    // 前缀
    'prefix'         => '',
];
