<?php
declare (strict_types=1);

namespace app\service;

use app\model\User;
use think\facade\Cache;

class NotifyService
{
    public static function sendToUser(int $userId, string $title, string $content, string $dedupeKey = '', int $dedupeSeconds = 1800): bool
    {
        if ($userId <= 0) {
            return false;
        }
        if ($dedupeKey !== '' && $dedupeSeconds > 0) {
            $cacheKey = 'notify_dedupe_' . md5($userId . '|' . $dedupeKey);
            if (Cache::get($cacheKey)) {
                return false;
            }
            Cache::set($cacheKey, 1, $dedupeSeconds);
        }

        $user = (new User())->fetch($userId);
        if (!$user) {
            return false;
        }

        $sent = false;
        $text = "【{$title}】\n{$content}";

        if (!empty($user->tg_bot_token) && !empty($user->tg_chat_id)) {
            $url = 'https://api.telegram.org/bot' . rawurlencode((string)$user->tg_bot_token) . '/sendMessage';
            $sent = self::postForm($url, [
                'chat_id' => (string)$user->tg_chat_id,
                'text' => $text,
            ]) || $sent;
        }

        if (!empty($user->wx_pusher_id)) {
            $sent = self::postJson('https://www.pushplus.plus/send', [
                'token' => (string)$user->wx_pusher_id,
                'title' => $title,
                'content' => $content,
            ]) || $sent;
        }

        if (!empty($user->webhook)) {
            $sent = self::postJson((string)$user->webhook, [
                'title' => $title,
                'content' => $content,
                'text' => $text,
            ]) || $sent;
        }

        return $sent;
    }

    private static function postForm(string $url, array $payload): bool
    {
        return self::httpPost($url, http_build_query($payload), 'application/x-www-form-urlencoded');
    }

    private static function postJson(string $url, array $payload): bool
    {
        return self::httpPost($url, (string)json_encode($payload, JSON_UNESCAPED_UNICODE), 'application/json');
    }

    private static function httpPost(string $url, string $body, string $contentType): bool
    {
        try {
            $ctx = stream_context_create([
                'http' => [
                    'method' => 'POST',
                    'header' => "Content-Type: {$contentType}\r\n",
                    'content' => $body,
                    'timeout' => 5,
                    'ignore_errors' => true,
                ],
                'ssl' => [
                    'verify_peer' => true,
                    'verify_peer_name' => true,
                ],
            ]);
            return @file_get_contents($url, false, $ctx) !== false;
        } catch (\Throwable $e) {
            return false;
        }
    }
}
