<?php
declare (strict_types=1);

namespace app\service;

use app\model\Proxy;
use think\facade\Db;
use think\Paginator;
use think\Service;

class ProxyService extends Service
{
    private static ?bool $hasCooldownColumn = null;

    public function register()
    {
        $this->app->bind('proxyService', ProxyService::class);
    }

    public static function hasCooldownColumn(): bool
    {
        if (self::$hasCooldownColumn === null) {
            try {
                self::$hasCooldownColumn = in_array('cooldown_until', (new Proxy())->getTableFields(), true);
            } catch (\Throwable $e) {
                self::$hasCooldownColumn = false;
            }
        }
        return self::$hasCooldownColumn;
    }

    public function getProtocolList(): array
    {
        return ['http', 'socks5', 'http+url', 'socks5+url'];
    }

    public function fetchByOwner($user_id): Paginator
    {
        return Db::name('proxy')->where('owner', $user_id)->paginate(25);
    }

    public function fetchAll(): Paginator
    {
        return Db::name('proxy')->paginate(25);
    }

    public function getAvailableProxy($userID): array
    {
        $now = time();
        $query = Db::name('proxy')
            ->field('id,protocol,content')
            ->where('status', 1)
            ->where('owner', $userID);
        if (self::hasCooldownColumn()) {
            $query->where(function ($sub) use ($now) {
                $sub->whereNull('cooldown_until')->whereOr('cooldown_until', '<=', $now);
            });
        }
        $result = $query
            ->order(['last_use' => 'asc', 'id' => 'asc'])
            ->find();
        if (!$result) {
            return [];
        }
        $proxy = new Proxy();
        $proxy->update(['last_use' => date('Y-m-d H:i:s')], ['id' => $result['id']]);
        return $result;
    }

    public function hasOtherHealthyProxy($userID, $excludeProxyId): bool
    {
        $now = time();
        $query = Db::name('proxy')
            ->where('status', 1)
            ->where('owner', $userID)
            ->where('id', '<>', (int)$excludeProxyId);
        if (self::hasCooldownColumn()) {
            $query->where(function ($sub) use ($now) {
                $sub->whereNull('cooldown_until')->whereOr('cooldown_until', '<=', $now);
            });
        }
        return $query->count() > 0;
    }

    public function markProxyCooldown($proxyId, ?int $cooldownUntil): void
    {
        if (!self::hasCooldownColumn() || !is_numeric($proxyId) || (int)$proxyId <= 0 || $cooldownUntil === null) {
            return;
        }
        $now = time();
        if ($cooldownUntil <= $now || $cooldownUntil > $now + 7 * 86400) {
            return;
        }
        try {
            Db::name('proxy')
                ->where('id', (int)$proxyId)
                ->update(['cooldown_until' => $cooldownUntil]);
        } catch (\Throwable $e) {
            // 忽略写入异常，不影响账号主流程
        }
    }
}
