<?php
declare (strict_types=1);

namespace app\service;

use app\model\Account;
use app\model\UnlockRecord;
use think\facade\Db;
use think\Service;

class ApiService extends Service
{
    private static ?array $accountTableFields = null;

    public function register(): void
    {
        $this->app->bind('apiService', ApiService::class);
    }

    public function updateAccount($username, $password, $status, $message, $accountState = null, $cooldownUntil = null, $proxyId = null): bool
    {
        $account = new Account();
        $account = $account->fetchByUsername($username);
        if (!$account) {
            return false;
        }
        if ($password !== null && $password !== '') {
            $account->password = $password;
        }
        $now = time();
        $nowStr = date('Y-m-d H:i:s', $now);
        $rawState = $accountState !== null ? strtolower(trim((string)$accountState)) : '';
        $isTemp = ($rawState === 'unknown') || AccountStatusPolicy::isTemporaryUnavailable((string)$message);
        if (self::$accountTableFields === null) {
            try {
                self::$accountTableFields = $account->getTableFields();
            } catch (\Throwable $e) {
                self::$accountTableFields = [];
            }
        }
        $fields = self::$accountTableFields;
        $hasLastNormal = in_array('last_normal_check', $fields, true);
        $prevMessage = (string)($account->message ?? '');
        $wasNormal = ($prevMessage === '正常')
            || strpos($prevMessage, '上次检测正常') !== false
            || ($hasLastNormal && !empty($account->last_normal_check));

        $normalizedMessage = AccountStatusPolicy::normalizeMessage(
            (string)$message,
            $accountState !== null ? (string)$accountState : null,
            $cooldownUntil,
            $now,
            $isTemp && $wasNormal
        );
        $untilTs = AccountStatusPolicy::normalizeCooldownTimestamp($cooldownUntil, $now);
        if ($isTemp && $untilTs === null) {
            $untilTs = AccountStatusPolicy::parseCooldownUntil($normalizedMessage, $nowStr);
        }
        if ($isTemp && $proxyId !== null && $proxyId !== '' && $untilTs !== null) {
            $this->app->proxyService->markProxyCooldown($proxyId, $untilTs);
        }

        if (in_array('account_state', $fields, true)) {
            if ($status && trim((string)$message) === '正常') {
                $account->account_state = AccountStatusPolicy::STATE_NORMAL;
            } elseif ($isTemp) {
                $account->account_state = 'unknown';
            } else {
                $account->account_state = AccountStatusPolicy::STATE_ERROR;
            }
        }
        if (in_array('cooldown_until', $fields, true)) {
            $account->cooldown_until = $isTemp ? $untilTs : null;
        }
        if ($hasLastNormal) {
            if ($status && trim((string)$message) === '正常') {
                $account->last_normal_check = $nowStr;
            } elseif ($isTemp && empty($account->last_normal_check) && $prevMessage === '正常' && !empty($account->last_check)) {
                $account->last_normal_check = $account->last_check;
            } elseif (!$isTemp && !$status) {
                $account->last_normal_check = null;
            }
        }

        $account->message = $normalizedMessage;
        $account->last_check = $nowStr;
        $record = new UnlockRecord();
        $record->addRecord([
            'account_id' => $account->id,
            'status' => $status,
            'type' => 'backend',
            'message' => $normalizedMessage
        ]);
        return $account->save();
    }

    public function getPassword($username): ?string
    {
        $account = new Account();
        $account = $account->fetchByUsername($username);
        if (!$account) {
            return null;
        }
        return $account->password;
    }

}
