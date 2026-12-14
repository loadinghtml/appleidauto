<?php

namespace App\Http\Controllers\User;

use App\Http\Controllers\Controller;
use App\Models\Knowledge;
use App\Models\User;
use App\Services\UserService;
use App\Utils\Helper;
use Exception;
use Illuminate\Http\Request;

class KnowledgeController extends Controller
{
    // 在使用文档中显示共享 Apple ID（适配新版 AppleIDAuto /shareapi/ 协议）
    // 分享页密码若没有请留空；若设置了密码，直接拼接在 URL 末尾：https://你的面板域名/shareapi/分享代码/密码
    // 文档可用占位符（X 为从 0 开始的数字序号）：
    //   {{apple_idX}}      账号邮箱
    //   {{apple_pwX}}      账号密码（冷却/异常时自动隐藏并显示友好提示）
    //   {{apple_statusX}}  实时状态（正常 / 冷却中 / App Store 已禁用 / 维护中）
    //   {{apple_timeX}}    上次检测时间
    //   {{apple_remarkX}}  前端备注（如“请勿登录 iCloud”）
    private $share_url = 'https://your-appleidauto-domain.com/shareapi/your-share-code';

    // 必须在 AppleIDAuto 对应分享页的「分享API域名白名单」中配置此来源（不含路径与末尾斜杠）
    // 留空时默认自动读取 config('v2board.app_url') 的协议+域名+端口
    private $share_origin = '';

    public function fetch(Request $request)
    {
        if ($request->input('id')) {
            $knowledge = Knowledge::where('id', $request->input('id'))
                ->where('show', 1)
                ->first();
            if (!$knowledge) {
                abort(500, __('Article does not exist'));
            }
            $knowledge = $knowledge->toArray();
            $user = User::find($request->user['id']);
            $userService = new UserService();
            if (!$userService->isAvailable($user)) {
                $this->formatAccessData($knowledge['body']);
            }
            $subscribeUrl = Helper::getSubscribeUrl("/api/v1/client/subscribe?token={$user['token']}");
            $knowledge['body'] = str_replace('{{siteName}}', config('v2board.app_name', 'V2Board'), $knowledge['body']);
            $knowledge['body'] = str_replace('{{subscribeUrl}}', $subscribeUrl, $knowledge['body']);
            $knowledge['body'] = str_replace('{{urlEncodeSubscribeUrl}}', urlencode($subscribeUrl), $knowledge['body']);
            $knowledge['body'] = str_replace(
                '{{safeBase64SubscribeUrl}}',
                str_replace(
                    array('+', '/', '='),
                    array('-', '_', ''),
                    base64_encode($subscribeUrl)
                ),
                $knowledge['body']
            );
            $this->apple($knowledge['body']);
            return response([
                'data' => $knowledge
            ]);
        }
        $builder = Knowledge::select(['id', 'category', 'title', 'updated_at'])
            ->where('language', $request->input('language'))
            ->where('show', 1)
            ->orderBy('sort', 'ASC');
        $keyword = $request->input('keyword');
        if ($keyword) {
            $builder = $builder->where(function ($query) use ($keyword) {
                $query->where('title', 'LIKE', "%{$keyword}%")
                    ->orWhere('body', 'LIKE', "%{$keyword}%");
            });
        }

        $knowledges = $builder->get()
            ->groupBy('category');
        return response([
            'data' => $knowledges
        ]);
    }

    private function formatAccessData(&$body)
    {
        while (strpos($body, '<!--access start-->') !== false) {
            $startPos = strpos($body, '<!--access start-->');
            $endPos = strpos($body, '<!--access end-->', $startPos);
            if ($endPos === false) {
                break;
            }
            $accessData = substr($body, $startPos, $endPos + strlen('<!--access end-->') - $startPos);
            $body = str_replace(
                $accessData,
                '<div class="v2board-no-access">' . __('You must have a valid subscription to view content in this area') . '</div>',
                $body
            );
        }
    }

    private function resolveShareOrigin()
    {
        $raw = trim((string)$this->share_origin);
        if ($raw === '') {
            $raw = trim((string)config('v2board.app_url', ''));
        }
        if ($raw === '' || !filter_var($raw, FILTER_VALIDATE_URL)) {
            return '';
        }
        $parts = parse_url($raw);
        if (empty($parts['scheme']) || empty($parts['host'])) {
            return '';
        }
        $origin = $parts['scheme'] . '://' . $parts['host'];
        if (!empty($parts['port'])) {
            $origin .= ':' . $parts['port'];
        }
        return preg_match('/[\r\n]/', $origin) ? '' : $origin;
    }

    private function classifyHttpError($httpCode, $remoteMsg)
    {
        if ($remoteMsg !== '') {
            if (strpos($remoteMsg, '禁用') !== false || strpos($remoteMsg, '关闭') !== false) {
                return '管理员已暂停共享账号分发，请稍后再试';
            }
            if (strpos($remoteMsg, '过期') !== false) {
                return '共享账号链接已过期，请联系管理员更新';
            }
            if (strpos($remoteMsg, '不存在') !== false) {
                return '共享账号配置无效，请联系管理员';
            }
        }
        if ($httpCode === 403 || $httpCode === 401) {
            return '共享账号接口访问受限，请联系管理员检查域名白名单配置';
        }
        if ($httpCode === 404) {
            return '共享账号配置无效，请联系管理员';
        }
        if ($httpCode >= 500) {
            return '共享账号服务繁忙，请稍后刷新重试';
        }
        return '暂时无法获取共享账号，请稍后刷新或联系管理员';
    }

    private function clearUnmatchedPlaceholders(&$body, $fallbackText)
    {
        $body = preg_replace('/\{\{apple_(?:id|pw|status|time|remark)\d+\}\}/', $fallbackText, $body);
    }

    private function apple(&$body)
    {
        // 仅当文章正文实际包含 {{apple_...}} 占位符时才发起外部请求，避免拖慢普通文档
        if (!is_string($body) || strpos($body, '{{apple_') === false) {
            return;
        }

        try {
            $url = trim((string)$this->share_url);
            $origin = $this->resolveShareOrigin();
            if ($url === '' || !filter_var($url, FILTER_VALIDATE_URL)
                || parse_url($url, PHP_URL_SCHEME) !== 'https' || $origin === '') {
                $this->clearUnmatchedPlaceholders($body, '共享账号服务未配置，请联系管理员');
                return;
            }

            $stream_opts = [
                'ssl' => [
                    'verify_peer' => true,
                    'verify_peer_name' => true,
                ],
                'http' => [
                    'method' => 'GET',
                    'timeout' => 5,
                    'ignore_errors' => true,
                    'follow_location' => 0,
                    'header' => [
                        'Origin: ' . $origin,
                        'Accept: application/json',
                    ],
                ],
            ];
            $result = @file_get_contents($url, false, stream_context_create($stream_opts));
            if ($result === false || !isset($http_response_header[0])
                || !preg_match('/^HTTP\/\S+\s+(\d{3})(?:\s|$)/', $http_response_header[0], $m)) {
                $this->clearUnmatchedPlaceholders($body, '共享账号服务暂时无响应，请稍后刷新重试');
                return;
            }

            $httpCode = (int)$m[1];
            $req = json_decode($result, true);
            $remoteMsg = is_array($req) && is_string($req['msg'] ?? null) ? trim($req['msg']) : '';

            if ($httpCode !== 200 || !is_array($req) || ($req['status'] ?? false) !== true
                || !isset($req['accounts']) || !is_array($req['accounts'])) {
                $this->clearUnmatchedPlaceholders($body, $this->classifyHttpError($httpCode, $remoteMsg));
                return;
            }

            $accounts = $req['accounts'];
            if (empty($accounts)) {
                $this->clearUnmatchedPlaceholders($body, '暂未开放共享账号');
                return;
            }

            foreach ($accounts as $i => $acc) {
                if (!is_array($acc)) {
                    continue;
                }
                $username = (string)($acc['username'] ?? '');
                $password = (string)($acc['password'] ?? '');
                $isHealthy = ($acc['status'] ?? false) === true;
                $state = (string)($acc['account_state'] ?? '');
                $statusLabel = (string)($acc['status_label'] ?? '');
                $cooldownUntil = (string)($acc['cooldown_until'] ?? '');
                $lastCheck = (string)($acc['last_check'] ?? '');
                $remark = (string)($acc['remark'] ?? '');

                if ($isHealthy) {
                    $displayPw = $password;
                    $displayStatus = $statusLabel !== '' ? $statusLabel : '正常';
                } elseif ($state === 'cooldown') {
                    $displayPw = 'Apple 限流冷却中，暂未复检'
                        . ($cooldownUntil !== '' ? '（预计 ' . $cooldownUntil . ' 恢复）' : '');
                    $displayStatus = '冷却中';
                } elseif ($statusLabel !== '' && stripos($statusLabel, 'App Store') !== false) {
                    $displayPw = '当前账号已被 App Store 禁用，正在等待更换';
                    $displayStatus = $statusLabel;
                } else {
                    $displayPw = '账号正在自动解锁维护中，请稍后刷新重试';
                    $displayStatus = $statusLabel !== '' ? $statusLabel : '维护中';
                }

                $body = str_replace("{{apple_id$i}}", htmlspecialchars($username, ENT_QUOTES, 'UTF-8'), $body);
                $body = str_replace("{{apple_pw$i}}", htmlspecialchars($displayPw, ENT_QUOTES, 'UTF-8'), $body);
                $body = str_replace("{{apple_status$i}}", htmlspecialchars($displayStatus, ENT_QUOTES, 'UTF-8'), $body);
                $body = str_replace("{{apple_time$i}}", htmlspecialchars($lastCheck, ENT_QUOTES, 'UTF-8'), $body);
                $body = str_replace("{{apple_remark$i}}", htmlspecialchars($remark, ENT_QUOTES, 'UTF-8'), $body);
            }

            // 清理超出返回数量的残留占位符（如文档写了 {{apple_id1}} 但当前仅返回 1 个账号）
            $this->clearUnmatchedPlaceholders($body, '暂无更多账号');
        } catch (Exception $error) {
            $this->clearUnmatchedPlaceholders($body, '共享账号服务暂时无响应，请稍后刷新重试');
        }
    }
}
