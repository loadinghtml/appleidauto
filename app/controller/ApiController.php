<?php
declare (strict_types=1);

namespace app\controller;

use app\BaseController;
use app\model\Account;
use app\model\Proxy;
use app\model\SharePage;
use app\service\AccountStatusPolicy;
use think\response\Json;

class ApiController extends BaseController
{
    public function getTaskList(): Json
    {
        $account = new Account();
        $task_list = $account->getTaskList();
        return json(['code' => 200, 'msg' => '获取成功', 'status' => true, 'data' => $task_list]);
    }

    public function getTaskInfo(): Json
    {
        if (!$this->request->param('id')) {
            return json(['code' => 400, 'msg' => '缺少TaskID']);
        }
        $account = new Account();
        $account_info = $account->fetch($this->request->param('id'));
        if (!$account_info) {
            return json(['code' => 404, 'status' => false, 'msg' => 'TaskID不存在']);
        }
        $data = array(
            'username' => $account_info->username,
            'password' => $account_info->password,
            // dob转为字符串，格式为mmddyyyy
            'dob' => date('mdY', strtotime($account_info->dob)),
            'q1' => $account_info->question1,
            'q2' => $account_info->question2,
            'q3' => $account_info->question3,
            'a1' => $account_info->answer1,
            'a2' => $account_info->answer2,
            'a3' => $account_info->answer3,
            'check_interval' => $account_info->check_interval,
            'webdriver' => env('WEBDRIVER', ''),
            'enable' => $account_info->enable,
            'fail_retry' => env('FAIL_RETRY'),
        );
        // 获取可选参数
        if ($account_info->enable_check_password_correct) {
            $data['check_password_correct'] = true;
        }
        if ($account_info->enable_delete_devices) {
            $data['enable_delete_devices'] = true;
        }
        if ($account_info->enable_auto_update_password) {
            $data['enable_auto_update_password'] = true;
        }
        if (!empty($account_info->enable_email_unlock)) {
            $data['enable_email_unlock'] = true;
            $data['email_imap_host'] = (string)($account_info->email_imap_host ?? '');
            $data['email_imap_port'] = (int)($account_info->email_imap_port ?? 993);
            $data['email_imap_user'] = (string)($account_info->email_imap_user ?? '');
            $data['email_imap_pass'] = (string)($account_info->email_imap_pass ?? '');
        }
        if (!empty($account_info->enable_block_security_reset)) {
            $data['enable_block_security_reset'] = true;
        }
        if (env('task_headless', false)) {
            $data['task_headless'] = true;
        }
        $data['notify_on_503'] = (bool)env('ALERT_NOTIFY_ON_503', false);
        // 处理通知参数
        $notify_params = $this->app->userService->getNotifyMethods($account_info->owner);
        if (!empty($notify_params)) {
            if ($notify_params['tg_bot_token'] != "") {
                $data['tg_bot_token'] = $notify_params['tg_bot_token'];
            }
            if ($notify_params['tg_chat_id'] != "") {
                $data['tg_chat_id'] = $notify_params['tg_chat_id'];
            }
            if ($notify_params['wx_pusher_id'] != "") {
                $data['wx_pusher_id'] = $notify_params['wx_pusher_id'];
            }
            if ($notify_params['webhook'] != "") {
                $data['webhook'] = $notify_params['webhook'];
            }
        }
        // 处理代理参数
        if (env('enable_proxy_pool', false)) {
            $proxy = $this->app->proxyService->getAvailableProxy($account_info->owner);
            if ($proxy) {
                $data['proxy_id'] = $proxy['id'];
                $data['proxy_protocol'] = $proxy['protocol'];
                $data['proxy_content'] = $proxy['content'];
                $data['has_other_proxy'] = $this->app->proxyService->hasOtherHealthyProxy($account_info->owner, $proxy['id']);
            }
        }
        return json(['code' => 200, 'msg' => '获取成功', 'status' => true, 'data' => $data]);
    }

    public function updateAccount(): json
    {
        if (!$this->request->param('username')
            || !$this->request->param('status')
            || !$this->request->param('message')) {
            return json(['code' => 400, 'msg' => '缺少参数', 'status' => false]);
        }
        $result = $this->app->apiService->updateAccount(
            $this->request->param('username'),
            $this->request->param('password'),
            $this->request->param('status') == 'True',
            $this->request->param('message'),
            $this->request->param('account_state'),
            $this->request->param('cooldown_until'),
            $this->request->param('proxy_id'),
            $this->request->param('appstore_disabled'),
            $this->request->param('ip')
        );
        if ($result) {
            return json(['code' => 200, 'msg' => '更新成功', 'status' => true]);
        } else {
            return json(['code' => 500, 'msg' => '更新失败', 'status' => false]);
        }
    }

    public function getPassword(): json
    {
        if (!$this->request->param('username')) {
            return json(['code' => 400, 'msg' => '缺少用户名', 'status' => false]);
        }
        $password = $this->app->apiService->getPassword($this->request->param('username'));
        if (!$password) {
            return json(['code' => 404, 'msg' => '用户不存在', 'status' => false]);
        }
        return json(['code' => 200, 'msg' => '获取成功', 'status' => true, 'data' => ['password' => $password]]);
    }

    public function checkApi(): json
    {
        return json(['code' => 200, 'msg' => 'API正常', 'version' => 2]);
    }

    public function randomSharePagePassword(): json
    {
        $id = $this->request->param('id');
        if (!$id) {
            return json(['code' => 400, 'msg' => '缺少分享页ID', 'status' => false]);
        }
        $share_page = new SharePage();
        $share_page = $share_page->fetch($id);
        if (!$share_page) {
            return json(['code' => 404, 'msg' => '分享页不存在', 'status' => false]);
        }
        $share_page->password = random_str(8);
        if ($share_page->save()) {
            return json(['code' => 200, 'msg' => '更新成功', 'status' => true, 'data' => ['password' => $share_page->password]]);
        } else {
            return json(['code' => 500, 'msg' => '更新失败', 'status' => false]);
        }
    }

    public function reportProxyError(): json
    {
        if (!env('PROXY_AUTO_DISABLE') || !env('ENABLE_PROXY_POOL')) {
            return json(['code' => 406, 'msg' => '代理池未启用或代理自动禁用', 'status' => false]);
        }
        $id = $this->request->param('id');
        if (!$id) {
            return json(['code' => 400, 'msg' => '缺少代理ID', 'status' => false]);
        }
        $proxy = new Proxy();
        $proxy_info = $proxy->fetch($id);
        if (!$proxy_info) {
            return json(['code' => 404, 'msg' => '代理不存在', 'status' => false]);
        }
        if ($proxy_info->updateUse($id) && $proxy_info->setDisable($id)) {
            if (!$this->app->proxyService->hasOtherHealthyProxy($proxy_info->owner, $id)) {
                \app\service\NotifyService::sendToUser(
                    (int)$proxy_info->owner,
                    '代理池全部不可用告警',
                    "代理 #{$id}（{$proxy_info->protocol}）已自动禁用，当前代理池内已无可用健康代理，请尽快检查或补充代理。",
                    'proxy_pool_empty',
                    1800
                );
            }
            return json(['code' => 200, 'msg' => '报告成功', 'status' => true]);
        }
        return json(['code' => 500, 'msg' => '报告失败', 'status' => false]);
    }

    public function getBackendApi(): json
    {
        $data['enable'] = env('backend.enable_api');
        if ($data['enable']) {
            $data['listen_ip'] = env('backend.listen_ip');
            $data['listen_port'] = env('backend.listen_port');
            $data['token'] = env('backend.token');
        }
        return json(['code' => 200, 'msg' => '获取成功', 'status' => true, 'data' => $data]);
    }

    public function getSharepage($link, $password = ""): json
    {
        // 来源、启停状态、有效期和密码统一由 ShareApi 中间件校验。
        $share_page = $this->request->share;
        if (!$share_page) {
            return json(['code' => 403, 'msg' => '非法请求', 'status' => false], 403, ['Cache-Control' => 'no-store']);
        }
        $accounts = [];
        foreach ($share_page->account_list as $accountID) {
            $account = new Account();
            $account = $account->fetch($accountID);
            if (!$account || !$account->enable || $account->owner != $share_page->owner) {
                continue;
            }
            $keepStatusOnCooldown = (bool)env('SHARE_COOLDOWN_KEEP_STATUS', env('app.share_cooldown_keep_status', false));
            $state = AccountStatusPolicy::resolveAccountState($account, null, $keepStatusOnCooldown);
            $accounts[] = [
                'id' => $account->id,
                'username' => $account->username,
                'password' => $account->password,
                'status' => $state['share_status'],
                'account_state' => $state['code'],
                'status_label' => $state['share_label'],
                'cooldown_until' => $state['cooldown_until'],
                'cooldown_until_ts' => $state['cooldown_until_ts'],
                'last_check' => $account->last_check,
                'remark' => $account->frontend_remark,
                '_is_backup' => !empty($account['is_backup']),
            ];
        }
        $accounts = AccountStatusPolicy::applyBackupFailover(
            $accounts,
            static function ($item) {
                return !empty($item['_is_backup']);
            },
            static function ($item) {
                return ($item['status'] ?? false) === true;
            }
        );
        foreach ($accounts as &$item) {
            unset($item['_is_backup']);
        }
        unset($item);
        if (env("share_random")) {
            shuffle($accounts);
        }
        return json(['code' => 200, 'msg' => '获取成功', 'status' => true, 'accounts' => $accounts]);
    }

    public function disableAccount($username): json
    {
        if (!$username) {
            return json(['code' => 400, 'msg' => '缺少用户名', 'status' => false]);
        }
        return json($this->app->accountService->disableAccount($username));
    }
}
