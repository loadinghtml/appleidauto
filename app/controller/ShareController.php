<?php
declare (strict_types=1);

namespace app\controller;

use app\BaseController;
use app\service\AccountStatusPolicy;
use think\Request;
use think\response\View;

class ShareController extends BaseController
{
    public function index(Request $request): View
    {
        $share = $request->share;
        if (!$share) {
            return view('share/error', ['errorTitle' => '操作有误', 'errorMsg' => '非法请求']);
        }
        $accountList = $share->account_list;
        $accounts = [];
        foreach ($accountList as $accountID) {
            $account = $this->app->accountService->fetchInShare($accountID);
            if (!$account || $account->owner != $share->owner) {
                continue;
            } else {
                $keepStatusOnCooldown = (bool)env('SHARE_COOLDOWN_KEEP_STATUS', env('app.share_cooldown_keep_status', false));
                $state = AccountStatusPolicy::resolveAccountState($account, null, $keepStatusOnCooldown);
                $account->status = $state['share_status'];
                $account->account_state = $state['code'];
                $account->status_label = $state['share_label'];
                $account->status_badge = $state['badge_class'];
                $account->cooldown_until = $state['cooldown_until'];
                $account->cooldown_until_ts = $state['cooldown_until_ts'];
                $accounts[] = $account;
            }
        }
        $accounts = AccountStatusPolicy::applyBackupFailover(
            $accounts,
            static function ($acc) {
                return !empty($acc['is_backup']);
            },
            static function ($acc) {
                return !empty($acc->status);
            }
        );
        // 账号随机排序
        if (env("share_random")) {
            shuffle($accounts);
        }
        return view('share/result', ['accounts' => $accounts, 'html' => $share->html,
            'link' => $share->share_link, 'sharePassword' => $request->param('password', '')])
            ->header(['Cache-Control' => 'no-store']);
    }

    public function manualUnlock(Request $request): string
    {
        $id = $request->id;
        $link = $request->link;
        $account = $this->app->accountService->fetchInShare($id);
        if ($account) {
            $state = AccountStatusPolicy::resolveAccountState($account);
            if ($state['is_cooldown']) {
                $tip = 'Apple 限流冷却中，暂不可手动解锁';
                if (!empty($state['cooldown_until'])) {
                    $tip .= '（预计 ' . $state['cooldown_until'] . ' 后恢复检测）';
                }
                return alert('warning', $tip, 2000, '/share/' . $link);
            }
        }
        $result = $this->app->unlockService->unlock($id);
        if ($result['status']) {
            return alert('success', '任务已提交，稍后将会自动解锁', 2000, '/share/' . $link);
        } else {
            return alert('error', $result['msg'], 2000, '/share/' . $link);
        }
    }
}
