<?php
declare (strict_types=1);

namespace app\middleware;

use app\model\SharePage;
use Closure;
use think\facade\Cache;
use think\facade\Session;

class Share
{
    public function handle($request, Closure $next)
    {
        $shareLink = $request->route('link');
        if (!$shareLink) {
            return view('share/error', ['errorTitle' => '页面不存在', 'errorMsg' => '此分享链接不存在']);
        }

        // 公开分享页单 IP 每分钟限频（默认 30 次/分钟，设为 0 关闭）
        $rateLimit = (int)env('SHARE_RATE_LIMIT', 30);
        if ($rateLimit > 0) {
            $ip = getUserIP() ?: 'unknown';
            $bucket = 'share_rl_' . md5($ip . '|' . date('YmdHi'));
            $hits = (int)Cache::get($bucket, 0) + 1;
            Cache::set($bucket, $hits, 70);
            if ($hits > $rateLimit) {
                return view('share/error', ['errorTitle' => '访问过于频繁', 'errorMsg' => '请求过于频繁，请 1 分钟后再试'])->code(429)->header(['Cache-Control' => 'no-store']);
            }
        }

        $share = new SharePage();
        $share = $share->fetchByLink($shareLink);
        if (!$share) {
            return view('share/error', ['errorTitle' => '页面不存在', 'errorMsg' => '此分享链接不存在']);
        }
        $error = $share->getAccessError();
        if ($error !== '') {
            return view('share/error', ['errorTitle' => '无法访问', 'errorMsg' => $error])->code(403)->header(['Cache-Control' => 'no-store']);
        }

        // 可选 Cloudflare Turnstile 人机验证（配置了站点密钥与私钥时自动生效）
        $siteKey = trim((string)env('TURNSTILE_SITE_KEY', ''));
        $secretKey = trim((string)env('TURNSTILE_SECRET_KEY', ''));
        if ($siteKey !== '' && $secretKey !== '' && $request->route('id') === null) {
            $verifiedUntil = (int)Session::get('share_turnstile_until', 0);
            if ($verifiedUntil < time()) {
                $token = trim((string)$request->param('cf-turnstile-response', ''));
                if ($token === '' || !$this->verifyTurnstile($secretKey, $token, getUserIP())) {
                    return view('share/turnstile', [
                        'link' => $shareLink,
                        'siteKey' => $siteKey,
                        'sharePassword' => (string)$request->param('password', ''),
                    ])->header(['Cache-Control' => 'no-store']);
                }
                Session::set('share_turnstile_until', time() + 7200);
            }
        }
        if ($share->password !== null && $share->password !== '') {
            if ($request->param('password') === null || $request->param('password') === '') {
                return view('share/password', ['link' => $shareLink])->header(['Cache-Control' => 'no-store']);
            }
            if (!is_string($request->param('password')) || !hash_equals((string)$share->password, $request->param('password'))) {
                return view('share/error', ['errorTitle' => '密码错误', 'errorMsg' => '分享链接密码错误']);
            }
        }
        if ($request->route('id') !== null) {
            $id = (int)$request->route('id');
            $account = (new \app\model\Account())->fetch($id);
            if (!in_array($id, $share->account_list, true) || !$account || !$account->enable || $account->owner != $share->owner) {
                return view('share/error', ['errorTitle' => '无权操作', 'errorMsg' => '账号不属于此分享页或已停用'])->code(403);
            }
            $request->id = $id;
            $request->link = $shareLink;
        }
        $request->share = $share;
        return $next($request);
    }

    private function verifyTurnstile(string $secretKey, string $token, string $ip): bool
    {
        try {
            $payload = [
                'secret' => $secretKey,
                'response' => $token,
            ];
            if ($ip !== '') {
                $payload['remoteip'] = $ip;
            }
            $ctx = stream_context_create([
                'http' => [
                    'method' => 'POST',
                    'header' => "Content-Type: application/x-www-form-urlencoded\r\n",
                    'content' => http_build_query($payload),
                    'timeout' => 5,
                    'ignore_errors' => true,
                ],
                'ssl' => [
                    'verify_peer' => true,
                    'verify_peer_name' => true,
                ],
            ]);
            $raw = @file_get_contents('https://challenges.cloudflare.com/turnstile/v0/siteverify', false, $ctx);
            if ($raw === false) {
                return false;
            }
            $data = json_decode($raw, true);
            return is_array($data) && !empty($data['success']);
        } catch (\Throwable $e) {
            return false;
        }
    }
}
