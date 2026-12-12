<?php
declare (strict_types=1);

namespace app\service;

class AccountStatusPolicy
{
    public const STATE_NORMAL = 'normal';
    public const STATE_COOLDOWN = 'cooldown';
    public const STATE_ERROR = 'error';

    public static function normalizeCooldownTimestamp($cooldownUntil, ?int $now = null): ?int
    {
        if ($cooldownUntil === null || $cooldownUntil === '' || !is_numeric($cooldownUntil)) {
            return null;
        }
        $now = $now ?? time();
        $untilTs = (int)$cooldownUntil;
        if ($untilTs > $now - 60 && $untilTs <= $now + 7 * 86400) {
            return $untilTs;
        }
        return null;
    }

    public static function normalizeMessage(
        string $message,
        ?string $accountState = null,
        $cooldownUntil = null,
        ?int $now = null,
        bool $wasNormal = false
    ): string {
        $normalized = trim($message);
        $now = $now ?? time();
        $state = $accountState !== null ? strtolower(trim($accountState)) : '';
        $isTemp = ($state === 'unknown') || self::isTemporaryUnavailable($normalized);

        if ($state === 'unknown' && !self::isTemporaryUnavailable($normalized)) {
            $normalized = '[暂不可用] ' . $normalized;
        }

        if ($isTemp && $wasNormal && strpos($normalized, '上次检测正常') === false) {
            $normalized .= '（上次检测正常）';
        }

        $untilTs = self::normalizeCooldownTimestamp($cooldownUntil, $now);
        if ($untilTs !== null) {
            $formatted = date('Y-m-d H:i:s', $untilTs);
            if (strpos($normalized, '后恢复检测') === false) {
                $normalized .= '（预计 ' . $formatted . ' 后恢复检测）';
            }
        }

        return $normalized;
    }

    public static function isTemporaryUnavailable(string $message): bool
    {
        if ($message === '') {
            return false;
        }
        return strpos($message, '[暂不可用]') !== false
            || stripos($message, 'HTTP 503') !== false
            || strpos($message, 'Apple 暂时不可用') !== false
            || strpos($message, '账号状态未确认') !== false;
    }

    public static function parseCooldownUntil(string $message, ?string $lastCheck = null, $storedCooldownUntil = null): ?int
    {
        if ($storedCooldownUntil !== null && $storedCooldownUntil !== '' && is_numeric($storedCooldownUntil)) {
            $ts = (int)$storedCooldownUntil;
            if ($ts > 0) {
                return $ts;
            }
        }

        if (preg_match('/预计\s*(\d{4}-\d{2}-\d{2}\s+\d{2}:\d{2}(?::\d{2})?)\s*后恢复检测/u', $message, $matches)) {
            $ts = strtotime($matches[1]);
            if ($ts !== false) {
                return $ts;
            }
        }

        if ($lastCheck !== null && $lastCheck !== '' && preg_match('/冷却\s*(\d+)\s*分钟/u', $message, $matches)) {
            $base = strtotime($lastCheck);
            $minutes = (int)$matches[1];
            if ($base !== false && $minutes > 0 && $minutes <= 7 * 1440) {
                return $base + $minutes * 60;
            }
        }

        return null;
    }

    public static function resolveAccountState($account, ?int $now = null, bool $keepNormalStatusOnCooldown = false): array
    {
        $now = $now ?? time();
        $message = (string)self::readField($account, 'message', '');
        $storedState = strtolower(trim((string)self::readField($account, 'account_state', '')));
        $storedCooldownUntil = self::readField($account, 'cooldown_until', null);
        $lastNormalCheck = self::readField($account, 'last_normal_check', null);
        $lastCheck = self::readField($account, 'last_check', null);
        $appstoreDisabled = !empty(self::readField($account, 'appstore_disabled', 0));
        $lastCheckStr = $lastCheck !== null ? (string)$lastCheck : null;
        $lastCheckTs = ($lastCheckStr !== null && $lastCheckStr !== '') ? strtotime($lastCheckStr) : false;
        $checkInterval = max(1, (int)self::readField($account, 'check_interval', 30));

        if ($appstoreDisabled) {
            return [
                'code' => self::STATE_ERROR,
                'label' => 'App Store 单禁',
                'share_label' => 'App Store 已禁用',
                'badge_class' => 'bg-red',
                'is_normal' => false,
                'share_status' => false,
                'is_cooldown' => false,
                'was_normal' => false,
                'cooldown_until' => null,
                'cooldown_until_ts' => null,
                'appstore_disabled' => true,
            ];
        }

        if ($message === '正常' && $lastCheckTs !== false && ($now - $lastCheckTs) < (($checkInterval + 2) * 60)) {
            return [
                'code' => self::STATE_NORMAL,
                'label' => '正常',
                'share_label' => '正常',
                'badge_class' => 'bg-green',
                'is_normal' => true,
                'share_status' => true,
                'is_cooldown' => false,
                'was_normal' => true,
                'cooldown_until' => null,
                'cooldown_until_ts' => null,
            ];
        }

        if ($storedState === 'unknown' || self::isTemporaryUnavailable($message)) {
            $cooldownTs = self::parseCooldownUntil($message, $lastCheckStr, $storedCooldownUntil);
            if ($cooldownTs === null && $lastCheckTs !== false) {
                $cooldownTs = $lastCheckTs + max($checkInterval + 2, 10) * 60;
            }
            if ($cooldownTs !== null && $now <= $cooldownTs + 120) {
                $wasNormal = ($lastNormalCheck !== null && (string)$lastNormalCheck !== '')
                    || strpos($message, '上次检测正常') !== false;
                $shareStatus = $keepNormalStatusOnCooldown && $wasNormal;
                if ($shareStatus) {
                    $shareLabel = '正常（限流冷却中，暂未复检）';
                } elseif ($wasNormal) {
                    $shareLabel = '暂不可用（冷却中，上次检测正常）';
                } else {
                    $shareLabel = '暂不可用（冷却中）';
                }
                return [
                    'code' => self::STATE_COOLDOWN,
                    'label' => '冷却中',
                    'share_label' => $shareLabel,
                    'badge_class' => 'bg-yellow',
                    'is_normal' => false,
                    'share_status' => $shareStatus,
                    'is_cooldown' => true,
                    'was_normal' => $wasNormal,
                    'cooldown_until' => date('Y-m-d H:i:s', $cooldownTs),
                    'cooldown_until_ts' => $cooldownTs,
                ];
            }
        }

        return [
            'code' => self::STATE_ERROR,
            'label' => '异常',
            'share_label' => '异常',
            'badge_class' => 'bg-red',
            'is_normal' => false,
            'share_status' => false,
            'is_cooldown' => false,
            'was_normal' => false,
            'cooldown_until' => null,
            'cooldown_until_ts' => null,
        ];
    }

    public static function resolveRecordState($record): array
    {
        $status = (bool)self::readField($record, 'status', false);
        if ($status) {
            return [
                'code' => 'success',
                'label' => '成功',
                'badge_class' => 'bg-green',
            ];
        }

        $message = (string)self::readField($record, 'message', '');
        if (self::isTemporaryUnavailable($message)) {
            return [
                'code' => self::STATE_COOLDOWN,
                'label' => '暂不可用',
                'badge_class' => 'bg-yellow',
            ];
        }

        return [
            'code' => 'failed',
            'label' => '失败',
            'badge_class' => 'bg-red',
        ];
    }

    public static function applyBackupFailover(array $items, callable $isBackupFn, callable $isUsableFn): array
    {
        if (empty($items)) {
            return [];
        }
        $primary = [];
        $backup = [];
        foreach ($items as $item) {
            if ($isBackupFn($item)) {
                $backup[] = $item;
            } else {
                $primary[] = $item;
            }
        }
        if (empty($primary) || empty($backup)) {
            return $items;
        }
        foreach ($primary as $item) {
            if ($isUsableFn($item)) {
                return $primary;
            }
        }
        $usableBackups = array_values(array_filter($backup, $isUsableFn));
        if (!empty($usableBackups)) {
            return $usableBackups;
        }
        return $primary;
    }

    private static function readField($source, string $key, $default = null)
    {
        if (is_array($source)) {
            return array_key_exists($key, $source) ? $source[$key] : $default;
        }
        if (is_object($source)) {
            if ($source instanceof \ArrayAccess && isset($source[$key])) {
                return $source[$key];
            }
            if (isset($source->$key)) {
                return $source->$key;
            }
        }
        return $default;
    }
}
