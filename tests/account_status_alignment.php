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
check($normal['code'] === AccountStatusPolicy::STATE_NORMAL && $normal['is_normal'] && $normal['badge_class'] === 'bg-green', 'Normal account should resolve to normal');

// 2. 正常状态但超时未检
$stale = AccountStatusPolicy::resolveAccountState([
    'message' => '正常',
    'last_check' => '2026-12-12 17:00:00',
    'check_interval' => 30,
], $now);
check($stale['code'] === AccountStatusPolicy::STATE_ERROR && !$stale['is_normal'], 'Stale account should resolve to error');

// 3. 后端附带 account_state=unknown 和 cooldown_until 的规范化与解析
$until = strtotime('2026-12-12 18:20:00');
$normalized = AccountStatusPolicy::normalizeMessage(
    'Apple 暂时不可用（HTTP 503），本次检测未完成，账号状态未确认；已停止当前操作，冷却 20 分钟后再检测',
    'unknown',
    $until,
    $now
);
check(strpos($normalized, '预计 2026-12-12 18:20 后恢复检测') !== false, 'Normalized message should include cooldown recovery time');

$cooldown = AccountStatusPolicy::resolveAccountState([
    'message' => $normalized,
    'last_check' => '2026-12-12 18:00:00',
    'check_interval' => 15,
], strtotime('2026-12-12 18:10:00'));
check($cooldown['code'] === AccountStatusPolicy::STATE_COOLDOWN && $cooldown['is_cooldown'] && !$cooldown['is_normal'] && $cooldown['badge_class'] === 'bg-yellow' && $cooldown['cooldown_until'] === '2026-12-12 18:20', 'Active 503 cooldown should resolve to yellow cooldown state');

// 4. 仅旧版后端文案（不含 cooldown_until 字段）也能正确识别冷却中
$legacyCooldown = AccountStatusPolicy::resolveAccountState([
    'message' => 'Apple 暂时不可用（HTTP 503），本次检测未完成，账号状态未确认；已停止当前操作，冷却 20 分钟后再检测',
    'last_check' => '2026-12-12 17:50:00',
    'check_interval' => 15,
], $now);
check($legacyCooldown['code'] === AccountStatusPolicy::STATE_COOLDOWN && $legacyCooldown['cooldown_until'] === '2026-12-12 18:10', 'Legacy 503 message should compute cooldown from last_check');

// 5. 冷却期结束后长时间未恢复，降级为异常
$expiredCooldown = AccountStatusPolicy::resolveAccountState([
    'message' => $normalized,
    'last_check' => '2026-12-12 18:00:00',
    'check_interval' => 15,
], strtotime('2026-12-12 18:30:00'));
check($expiredCooldown['code'] === AccountStatusPolicy::STATE_ERROR, 'Expired cooldown should fall back to error');

// 6. 仅传 account_state=unknown 但文案无 503 关键词时自动补标
$customMsg = AccountStatusPolicy::normalizeMessage('服务端临时限流', 'unknown', $until, $now);
check(AccountStatusPolicy::isTemporaryUnavailable($customMsg), 'Unknown state should prefix temporary unavailable marker');

// 7. 任务记录状态区分：成功 / 暂不可用 / 失败
check(AccountStatusPolicy::resolveRecordState(['status' => 1, 'message' => '正常'])['code'] === 'success', 'Success record mismatch');
check(AccountStatusPolicy::resolveRecordState(['status' => 0, 'message' => $normalized])['code'] === 'cooldown', '503 record should resolve to cooldown');
check(AccountStatusPolicy::resolveRecordState(['status' => 0, 'message' => '密码错误'])['code'] === 'failed', 'Failed record mismatch');

echo "PASS: $checks account status alignment checks\n";
