<?php
// 应用公共文件
use think\facade\Db;
use think\facade\Request;

function alert($type, $message, $delay, $dest): string
{
    $delay = max(200, (int)$delay);
    $type = in_array($type, ['success', 'error', 'warning', 'info', 'question'], true) ? $type : 'info';
    $titleMap = [
        'success'  => '操作成功',
        'error'    => '操作失败',
        'warning'  => '提示',
        'info'     => '提示',
        'question' => '请检查',
    ];
    $colorMap = [
        'success'  => '#16a34a',
        'error'    => '#dc2626',
        'warning'  => '#d97706',
        'info'     => '#2563eb',
        'question' => '#2563eb',
    ];
    $bgMap = [
        'success'  => 'rgba(22, 163, 74, 0.12)',
        'error'    => 'rgba(220, 38, 38, 0.12)',
        'warning'  => 'rgba(217, 119, 6, 0.12)',
        'info'     => 'rgba(37, 99, 235, 0.12)',
        'question' => 'rgba(37, 99, 235, 0.12)',
    ];
    $iconSvgMap = [
        'success'  => '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round"><path d="M20 6L9 17l-5-5"/></svg>',
        'error'    => '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round"><path d="M18 6L6 18M6 6l12 12"/></svg>',
        'warning'  => '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round"><path d="M12 9v4m0 4h.01M10.29 3.86L1.82 18a2 2 0 001.71 3h16.94a2 2 0 001.71-3L13.71 3.86a2 2 0 00-3.42 0z"/></svg>',
        'info'     => '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="10"/><path d="M12 16v-4m0-4h.01"/></svg>',
        'question' => '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="10"/><path d="M9.09 9a3 3 0 015.83 1c0 2-3 3-3 3m.08 4h.01"/></svg>',
    ];

    $title = htmlspecialchars($titleMap[$type], ENT_QUOTES, 'UTF-8');
    $msgHtml = htmlspecialchars((string)$message, ENT_QUOTES, 'UTF-8');
    $destHtml = htmlspecialchars((string)$dest, ENT_QUOTES, 'UTF-8');
    $flags = JSON_HEX_TAG | JSON_HEX_AMP | JSON_HEX_APOS | JSON_HEX_QUOT | JSON_INVALID_UTF8_SUBSTITUTE;
    $destJson = json_encode((string)$dest, $flags);
    $accent = $colorMap[$type];
    $accentBg = $bgMap[$type];
    $iconSvg = $iconSvgMap[$type];

    return <<<HTML
<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>{$title}</title>
<style>
  * { box-sizing: border-box; margin: 0; padding: 0; }
  body {
    min-height: 100vh;
    display: flex;
    align-items: center;
    justify-content: center;
    padding: 20px;
    background: linear-gradient(135deg, #f5f7fb 0%, #eef2f9 100%);
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, "PingFang SC", "Microsoft YaHei", sans-serif;
    color: #0f172a;
  }
  .notice-card {
    width: 100%;
    max-width: 380px;
    background: #ffffff;
    border: 1px solid rgba(15, 23, 42, 0.06);
    border-radius: 18px;
    padding: 32px 28px 26px;
    text-align: center;
    box-shadow: 0 18px 45px rgba(15, 23, 42, 0.08);
    animation: cardIn .22s ease-out;
  }
  .notice-icon {
    width: 56px;
    height: 56px;
    margin: 0 auto 16px;
    border-radius: 50%;
    display: flex;
    align-items: center;
    justify-content: center;
    background: {$accentBg};
    color: {$accent};
  }
  .notice-icon svg { width: 28px; height: 28px; }
  .notice-title { font-size: 18px; font-weight: 700; margin-bottom: 8px; letter-spacing: -0.01em; }
  .notice-msg { font-size: 14px; color: #475569; line-height: 1.6; margin-bottom: 20px; word-break: break-word; }
  .notice-bar {
    height: 4px;
    background: #e2e8f0;
    border-radius: 999px;
    overflow: hidden;
    margin-bottom: 14px;
  }
  .notice-bar-fill {
    height: 100%;
    width: 100%;
    background: {$accent};
    transform-origin: left;
    animation: barShrink {$delay}ms linear forwards;
  }
  .notice-link {
    display: inline-block;
    font-size: 13px;
    color: #64748b;
    text-decoration: none;
    transition: color .15s ease;
  }
  .notice-link:hover { color: {$accent}; }
  @keyframes cardIn {
    from { opacity: 0; transform: translateY(8px) scale(0.98); }
    to { opacity: 1; transform: translateY(0) scale(1); }
  }
  @keyframes barShrink {
    from { transform: scaleX(1); }
    to { transform: scaleX(0); }
  }
</style>
</head>
<body>
  <div class="notice-card">
    <div class="notice-icon">{$iconSvg}</div>
    <div class="notice-title">{$title}</div>
    <div class="notice-msg">{$msgHtml}</div>
    <div class="notice-bar"><div class="notice-bar-fill"></div></div>
    <a class="notice-link" href="{$destHtml}">正在跳转，点击立即前往</a>
  </div>
  <script>
    setTimeout(function () { window.location.replace({$destJson}); }, {$delay});
  </script>
</body>
</html>
HTML;
}

function isMobile(): bool
{
    // 如果有HTTP_X_WAP_PROFILE则一定是移动设备
    if (isset($_SERVER['HTTP_X_WAP_PROFILE'])) {
        return true;
    }
    // 如果via信息含有wap则一定是移动设备,部分服务商会屏蔽该信息
    if (isset($_SERVER['HTTP_VIA'])) {
        // 找不到为flase,否则为true
        return (bool)stristr($_SERVER['HTTP_VIA'], "wap");
    }
    // 脑残法，判断手机发送的客户端标志,兼容性有待提高。其中'MicroMessenger'是电脑微信
    if (isset($_SERVER['HTTP_USER_AGENT'])) {
        $clientkeywords = array('nokia', 'sony', 'ericsson', 'mot', 'samsung', 'htc', 'sgh', 'lg', 'sharp', 'sie-', 'philips', 'panasonic', 'alcatel',
            'lenovo', 'iphone', 'ipod', 'blackberry', 'meizu', 'android', 'netfront', 'symbian', 'ucweb', 'windowsce', 'palm', 'operamini', 'operamobi',
            'openwave', 'nexusone', 'cldc', 'midp', 'wap', 'mobile', 'MicroMessenger');
        // 从HTTP_USER_AGENT中查找手机浏览器的关键字
        if (preg_match("/(" . implode('|', $clientkeywords) . ")/i", strtolower($_SERVER['HTTP_USER_AGENT']))) {
            return true;
        }
    }
    // 协议法，因为有可能不准确，放到最后判断
    if (isset ($_SERVER['HTTP_ACCEPT'])) {
        // 如果只支持wml并且不支持html那一定是移动设备
        // 如果支持wml和html但是wml在html之前则是移动设备
        if ((strpos($_SERVER['HTTP_ACCEPT'], 'vnd.wap.wml') !== false) && (strpos($_SERVER['HTTP_ACCEPT'], 'text/html') ===
                false || (strpos($_SERVER['HTTP_ACCEPT'], 'vnd.wap.wml') < strpos($_SERVER['HTTP_ACCEPT'], 'text/html')))) {
            return true;
        }
    }
    return false;
}

function random_str($length): string
{
    $str = null;
    $strPol = "ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789abcdefghijklmnopqrstuvwxyz";
    $max = strlen($strPol) - 1;
    for ($i = 0; $i < $length; $i++) {
        $str .= $strPol[rand(0, $max)];
    }
    return $str;
}

function isAdmin($id): bool
{
    $result = Db::name('user')->field('is_admin')->where('id', $id)->find();
    if ($result) {
        return $result['is_admin'];
    }
    return false;
}

function getUserIP(): string
{
    $ip = Request::ip();
    $ip = filter_var($ip, FILTER_VALIDATE_IP, FILTER_FLAG_IPV4 | FILTER_FLAG_IPV6);
    // 如果IP地址校验不通过，返回空字符串
    if (!$ip) {
        return '';
    }
    return $ip;
}

function csrf_token(): string
{
    return \app\service\CsrfToken::get();
}

function csrf_field(): string
{
    return '<input type="hidden" name="_csrf" value="' . csrf_token() . '">';
}

function safe_share_html($html): string
{
    return \app\service\ShareHtmlPolicy::clean((string)$html);
}

function account_status_meta($account): array
{
    return \app\service\AccountStatusPolicy::resolveAccountState($account);
}

function record_status_meta($record): array
{
    return \app\service\AccountStatusPolicy::resolveRecordState($record);
}
