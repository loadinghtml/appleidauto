<?php
declare (strict_types=1);

namespace app\controller;

use app\BaseController;
use app\model\Account;
use app\model\Proxy;
use app\model\SharePage;
use app\model\UnlockRecord;
use app\model\User;
use Exception;
use think\response\Json;
use think\response\View;

class adminController extends BaseController
{
    public function index()
    {
        $account_count = $this->app->accountService->countAll();
        $share_count = $this->app->shareService->countAll();
        $user_count = $this->app->userService->countAll();
        return view('/admin/index', ['account_count' => $account_count, 'share_count' => $share_count, 'user_count' => $user_count]);
    }

    public function user()
    {
        $userList = $this->app->userService->fetchAll();
        return view('/admin/user', ['users' => $userList]);
    }

    public function userEdit($id)
    {
        $user = new User();
        $user = $user->fetch($id);
        if (!$user) {
            return alert("error", "用户不存在", "2000", "/admin/user");
        }
        return view('/admin/userDetail', ['user' => $user, 'action' => 'edit']);
    }

    public function userUpdate(): string
    {
        $user = new User();
        $user = $user->fetch($this->request->param('id'));
        if (!$user) {
            return alert("error", "用户不存在", "2000", "/admin/user");
        }
        try {
            $data = [
                'id' => $user->id,
                'username' => $this->request->param('username'),
                'password' => $this->request->param('password'),
                'tg_bot_token' => $this->request->param('tg_bot_token'),
                'tg_chat_id' => $this->request->param('tg_chat_id'),
                'wx_pusher_id' => $this->request->param('wx_pusher_id'),
                'webhook' => $this->request->param('webhook'),
                'is_admin' => $this->request->param('is_admin') == 'on' ? 1 : 0,
            ];
        } catch (Exception $e) {
            return alert("error", "参数错误", "2000", "/admin/user");
        }
        $result = $user->updateUser($data);
        return alert($result['status'] ? 'success' : 'error', $result['msg'], 2000, '/admin/user');
    }

    public function userDelete($id): Json
    {
        $user = new User();
        return json($user->deleteUser($id));
    }

    public function account(): View
    {
        $accountList = $this->app->accountService->fetchAll();
        return view('/admin/account', ['accounts' => $accountList]);
    }

    public function accountEdit($id)
    {
        $account = new Account();
        $account = $account->fetch($id);
        if (!$account) {
            return alert("error", "账号不存在", "2000", "/admin/account");
        }
        return view('/admin/accountDetail', ['account' => $account, 'action' => 'edit']);
    }

    public function accountUpdate($id = 0): string
    {
        try {
            $data = [
                'username' => $this->request->param('username'),
                'password' => $this->request->param('password'),
                'remark' => $this->request->param('remark'),
                'dob' => $this->request->param('dob'),
                'question1' => $this->request->param('question1'),
                'answer1' => $this->request->param('answer1'),
                'question2' => $this->request->param('question2'),
                'answer2' => $this->request->param('answer2'),
                'question3' => $this->request->param('question3'),
                'answer3' => $this->request->param('answer3'),
                'share_link' => $this->request->param('share_link'),
                'check_interval' => $this->request->param('check_interval'),
                'frontend_remark' => $this->request->param('frontend_remark'),
                'enable_check_password_correct' => $this->request->param('enable_check_password_correct') !== null,
                'enable_delete_devices' => $this->request->param('enable_delete_devices') !== null,
                'enable_auto_update_password' => $this->request->param('enable_auto_update_password') !== null,
                'enable_email_unlock' => $this->request->param('enable_email_unlock') !== null,
                'email_imap_host' => trim((string)$this->request->param('email_imap_host', '')),
                'email_imap_port' => max(1, (int)$this->request->param('email_imap_port', 993)),
                'email_imap_user' => trim((string)$this->request->param('email_imap_user', '')),
                'email_imap_pass' => (string)$this->request->param('email_imap_pass', ''),
                'enable_block_security_reset' => $this->request->param('enable_block_security_reset') !== null,
                'min_manual_unlock' => $this->request->param('min_manual_unlock'),
                'is_backup' => $this->request->param('is_backup') !== null ? 1 : 0,
                'enable' => $this->request->param('enable') !== null,
                'owner' => $this->request->param('owner'),
            ];
        } catch (Exception $e) {
            return alert("error", "参数错误", "2000", "/admin/account");
        }
        $account = new Account();
        switch ($this->request->param('action')) {
            case "edit":
                $result = $account->updateAccount($id, $data);
                return alert($result['status'] ? "success" : "error", $result['msg'], "2000", "/admin/account");
            default:
                return alert("error", "未知操作", "2000", "/admin/account");
        }
    }

    public function accountDelete($id): Json
    {
        $account = new Account();
        return json($account->deleteAccount($id));
    }

    public function share(): View
    {
        $shareList = $this->app->shareService->fetchAll();
        $shareURL = $this->request->domain() . "/share/";
        return view('/admin/share', ['shares' => $shareList, 'shareURL' => $shareURL]);
    }

    public function shareEdit($id)
    {
        $share = new SharePage();
        $share = $share->fetch($id);
        if (!$share) {
            return alert("error", "分享页面不存在", "2000", "/admin/share");
        }
        $userAccountList = $this->app->accountService->fetchIDByOwner($share->owner);
        return view('/admin/shareDetail', ['share' => $share, 'accounts' => $userAccountList, 'action' => 'edit']);
    }

    public function shareUpdate($id = 0): string
    {
        try {
            $account_list = $this->request->param('account_list');
            if (!is_array($account_list) || !$account_list || count(array_filter($account_list, 'is_scalar')) !== count($account_list)) {
                return alert("error", "请至少选择一个账号", "2000", "/admin/share" . ($id == 0 ? "" : "/$id"));
            }
            $accounts = implode(',', $account_list);
            $data = [
                'share_link' => $this->request->param('share_link'),
                'account_list' => $accounts,
                'enable' => $this->request->param('enable') === '1',
                'api_enable' => $this->request->param('api_enable') === '1',
                'api_allowed_origins' => $this->request->param('api_allowed_origins', ''),
                'password' => $this->request->param('password') == "" ? null : $this->request->param('password'),
                'owner' => $this->request->param('owner'),
                'html' => $this->request->param('html'),
                'remark' => $this->request->param('remark'),
                'expire' => $this->request->param('expire') == "" ? null : $this->request->param('expire'),
            ];
        } catch (Exception $e) {
            return alert("error", "参数错误", "2000", "/admin/share" . ($id == 0 ? "" : "/$id"));
        }
        $sharePage = new SharePage();
        switch ($this->request->param('action')) {
            case "edit":
                $sharePage = $sharePage->fetch($id);
                if (!$sharePage) {
                    return alert("error", "分享页面不存在", "2000", "/admin/share");
                }
                $result = $sharePage->updateSharePage($sharePage->id, $data);
                return alert($result['status'] ? "success" : "error", $result['msg'], "2000", "/admin/share");
            default:
                return alert("error", "未知操作", "2000", "/admin/share");
        }
    }

    public function shareDelete($id): Json
    {
        $sharePage = new SharePage();
        return json($sharePage->deleteSharePage($id));
    }

    public function proxy(): View
    {
        $proxyList = $this->app->proxyService->fetchAll();
        return view('/admin/proxy', ['proxies' => $proxyList]);
    }

    public function proxyEdit($id)
    {
        $proxy = new Proxy();
        $proxy = $proxy->fetch($id);
        if (!$proxy) {
            return alert("error", "代理不存在", "2000", "/admin/proxy");
        }
        $protocols = $this->app->proxyService->getProtocolList();
        return view('/admin/proxyDetail', ['proxy' => $proxy, 'action' => 'edit', 'protocols' => $protocols]);
    }

    public function proxyUpdate($id = 0): string
    {
        try {
            $data = [
                'protocol' => $this->request->param('protocol'),
                'content' => $this->request->param('content'),
                'status' => $this->request->param('status') !== null,
                'owner' => $this->request->param('owner'),
            ];
        } catch (Exception $e) {
            return alert("error", "参数错误", "2000", "/admin/proxy" . ($id == 0 ? "" : "/$id"));
        }
        $proxy = new Proxy();
        switch ($this->request->param('action')) {
            case "edit":
                $proxy = $proxy->fetch($id);
                if (!$proxy) {
                    return alert("error", "代理不存在", "2000", "/admin/proxy");
                }
                return $proxy->updateProxy($proxy->id, $data) ?
                    alert("success", "修改成功", "2000", "/admin/proxy") :
                    alert("error", "修改失败", "2000", "/admin/proxy");
            case "add":
                return $proxy->addProxy($data) ?
                    alert("success", "添加成功", "2000", "/admin/proxy") :
                    alert("error", "添加失败", "2000", "/admin/proxy");
            default:
                return alert("error", "未知操作", "2000", "/admin/proxy");
        }
    }

    public function proxyDelete($id): Json
    {
        $proxy = new Proxy();
        $result = [];
        $proxy = $proxy->fetch($id);
        if (!$proxy) {
            $result['msg'] = "代理不存在";
            $result['status'] = false;
        } else {
            $result['status'] = $proxy->deleteProxy($proxy->id);
            $result['msg'] = $result['status'] ? "删除成功" : "删除失败";
        }
        return json($result);
    }

    public function proxyToggle($id): Json
    {
        $proxy = (new Proxy())->fetch($id);
        if (!$proxy) {
            return json(['status' => false, 'msg' => '代理不存在']);
        }
        $enabled = $this->request->param('status') == '1' ? 1 : 0;
        $ok = $proxy->updateProxy($proxy->id, ['status' => $enabled]);
        return json([
            'status' => $ok,
            'enabled' => $enabled === 1,
            'msg' => $ok ? ($enabled === 1 ? '代理已启用' : '代理已禁用') : '状态更新失败'
        ]);
    }

    public function accountToggle($id): Json
    {
        $account = (new Account())->fetch($id);
        if (!$account) {
            return json(['status' => false, 'msg' => '账号不存在']);
        }
        $enabled = $this->request->param('status') == '1' ? 1 : 0;
        $account->enable = $enabled;
        $ok = (bool)$account->save();
        return json([
            'status' => $ok,
            'enabled' => $enabled === 1,
            'msg' => $ok ? ($enabled === 1 ? '账号已启用' : '账号已禁用') : '状态更新失败'
        ]);
    }

    public function shareToggle($id): Json
    {
        $sharePage = (new SharePage())->fetch($id);
        if (!$sharePage) {
            return json(['status' => false, 'msg' => '分享页不存在']);
        }
        $field = (string)$this->request->param('field', 'enable');
        if (!in_array($field, ['enable', 'api_enable'], true)) {
            return json(['status' => false, 'msg' => '无效的开关项']);
        }
        if ($field === 'api_enable' && !in_array('api_enable', $sharePage->getTableFields(), true)) {
            return json(['status' => false, 'msg' => '数据库缺少 api_enable 字段，请先执行 share_api_switch.sql']);
        }
        $enabled = $this->request->param('status') == '1' ? 1 : 0;
        $sharePage->$field = $enabled;
        $ok = (bool)$sharePage->save();
        $name = $field === 'api_enable' ? '分享 API ' : '分享页';
        return json([
            'status' => $ok,
            'field' => $field,
            'enabled' => $enabled === 1,
            'msg' => $ok ? ($enabled === 1 ? $name . '已开启' : $name . '已关闭') : '状态更新失败'
        ]);
    }

    public function accountRestart($id): string
    {
        $account = new Account();
        $account = $account->fetch($id);
        if (!$account) {
            return alert("error", "账号不存在", "2000", "/admin/account");
        }
        $backendResult = $this->app->backendService->restartTask($id);
        if ($backendResult['status']) {
            return alert("success", "重启成功", "2000", "/admin/account");
        } else {
            return alert("error", "重启失败：" . $backendResult['msg'], "2000", "/admin/account");
        }
    }

    public function accountResetCooldown($id): string
    {
        $account = new Account();
        $account = $account->fetch($id);
        if (!$account) {
            return alert("error", "账号不存在", "2000", "/admin/account");
        }
        $result = $account->resetCooldown($id);
        return alert($result['status'] ? "success" : "warning", $result['msg'], "2000", "/admin/account");
    }

    public function unlockRecord(): View
    {
        $unlockRecordList = $this->app->unlockService->fetchRecord();
        return view('/admin/unlockRecord', ['unlockRecords' => $unlockRecordList]);
    }

    public function clearUnlockRecord(): string
    {
        try {
            (new UnlockRecord())->truncate();
            return alert("success", "任务记录已清空", "2000", "/admin/record");
        } catch (Exception $e) {
            return alert("error", "清空失败", "2000", "/admin/record");
        }
    }

}
