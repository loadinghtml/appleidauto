<?php
declare (strict_types=1);

// Run: php tests/account_status_alignment.php
require dirname(__DIR__) . '/app/service/AccountStatusPolicy.php';

use app\service\AccountStatusPolicy;

$checks = 0;
function check(bool $condition, string $message): void
{
    global $checks;
    $checks++;
    if (!$condition) {
        fwrite(STDERR, "FAIL: $message\n");
        exit(1);
    }
}

$now = strtotime('2026-12-12 18:00:00');

// 1. 正常状态（检测间隔内）
$normal = AccountStatusPolicy::resolveAccountState([
    'message' => '正常',
    'last_check' => '2026-12-12 17:45:00',
    'check_interval' => 30,
], $now);
check($normal['code'] === AccountStatusPolicy::STATE_NORMAL && $normal['is_normal'] && $normal['share_status'] && $normal['badge_class'] === 'bg-green', 'Normal account should resolve to normal');

// 2. 正常状态但超时未检
$stale = AccountStatusPolicy::resolveAccountState([
    'message' => '正常',
    'last_check' => '2026-12-12 17:00:00',
    'check_interval' => 30,
], $now);
check($stale['code'] === AccountStatusPolicy::STATE_ERROR && !$stale['is_normal'] && !$stale['share_status'], 'Stale account should resolve to error');

// 3. 后端附带 account_state=unknown 和 cooldown_until（精确到秒）且保留上次正常标记
$until = strtotime('2026-12-12 18:20:30');
$normalized = AccountStatusPolicy::normalizeMessage(
    'Apple 暂时不可用（HTTP 503），本次检测未完成，账号状态未确认；已停止当前操作，冷却 20 分钟后再检测',
    'unknown',
    $until,
    $now,
    true
);
check(strpos($normalized, '上次检测正常') !== false, 'Normalized message should record previous normal state');
check(strpos($normalized, '预计 2026-12-12 18:20:30 后恢复检测') !== false, 'Normalized message should include second-precision cooldown recovery time');

$cooldownDefault = AccountStatusPolicy::resolveAccountState([
    'message' => $normalized,
    'last_check' => '2026-12-12 18:00:00',
    'check_interval' => 15,
], strtotime('2026-12-12 18:10:00'), false);
check(
    $cooldownDefault['code'] === AccountStatusPolicy::STATE_COOLDOWN
    && $cooldownDefault['is_cooldown']
    && !$cooldownDefault['share_status']
    && $cooldownDefault['was_normal']
    && $cooldownDefault['badge_class'] === 'bg-yellow'
    && $cooldownDefault['cooldown_until'] === '2026-12-12 18:20:30'
    && $cooldownDefault['cooldown_until_ts'] === $until,
    'Default cooldown should keep share_status=false while exposing second-precision timestamp'
);

// 4. 开启 SHARE_COOLDOWN_KEEP_STATUS 时，上次正常的账号冷却期保留 share_status=true
$cooldownKeep = AccountStatusPolicy::resolveAccountState([
    'message' => $normalized,
    'last_check' => '2026-12-12 18:00:00',
    'check_interval' => 15,
], strtotime('2026-12-12 18:10:00'), true);
check($cooldownKeep['code'] === AccountStatusPolicy::STATE_COOLDOWN && $cooldownKeep['share_status'] === true, 'Keep-status mode should preserve boolean share_status=true for previously normal accounts');

// 5. 结构化数据库列优先于 message 文本
$structured = AccountStatusPolicy::resolveAccountState([
    'message' => '临时限流',
    'account_state' => 'unknown',
    'cooldown_until' => $until,
    'last_normal_check' => '2026-12-12 17:30:00',
    'last_check' => '2026-12-12 18:00:00',
    'check_interval' => 15,
], strtotime('2026-12-12 18:10:00'), true);
check($structured['code'] === AccountStatusPolicy::STATE_COOLDOWN && $structured['cooldown_until_ts'] === $until && $structured['share_status'] === true, 'Structured DB columns should take precedence over message parsing');

// 6. 仅旧版后端文案（不含 cooldown_until 字段）也能正确识别冷却中
$legacyCooldown = AccountStatusPolicy::resolveAccountState([
    'message' => 'Apple 暂时不可用（HTTP 503），本次检测未完成，账号状态未确认；已停止当前操作，冷却 20 分钟后再检测',
    'last_check' => '2026-12-12 17:50:00',
    'check_interval' => 15,
], $now);
check($legacyCooldown['code'] === AccountStatusPolicy::STATE_COOLDOWN && $legacyCooldown['cooldown_until'] === '2026-12-12 18:10:00', 'Legacy 503 message should compute cooldown from last_check');

// 7. 冷却期结束后长时间未恢复，降级为异常
$expiredCooldown = AccountStatusPolicy::resolveAccountState([
    'message' => $normalized,
    'last_check' => '2026-12-12 18:00:00',
    'check_interval' => 15,
], strtotime('2026-12-12 18:30:00'));
check($expiredCooldown['code'] === AccountStatusPolicy::STATE_ERROR && !$expiredCooldown['share_status'], 'Expired cooldown should fall back to error');

// 8. 任务记录状态区分：成功 / 暂不可用 / 失败
check(AccountStatusPolicy::resolveRecordState(['status' => 1, 'message' => '正常'])['code'] === 'success', 'Success record mismatch');
check(AccountStatusPolicy::resolveRecordState(['status' => 0, 'message' => $normalized])['code'] === 'cooldown', '503 record should resolve to cooldown');
check(AccountStatusPolicy::resolveRecordState(['status' => 0, 'message' => '密码错误'])['code'] === 'failed', 'Failed record mismatch');

echo "PASS: $checks account status alignment checks\n";
