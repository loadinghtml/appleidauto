<?php
declare (strict_types=1);

namespace app\model;

use think\Container;
use think\facade\Db;
use think\Model;

/**
 * @mixin Model
 */
class Account extends Model
{
    protected $table = 'account';
    protected $pk = 'id';

    private function filterOptionalColumns(array $data): array
    {
        $optional = [
            'enable_email_unlock',
            'email_imap_host',
            'email_imap_port',
            'email_imap_user',
            'email_imap_pass',
            'enable_block_security_reset',
            'is_backup',
            'appstore_disabled',
        ];
        try {
            $tableFields = $this->getTableFields();
        } catch (\Throwable $e) {
            $tableFields = [];
        }
        foreach ($optional as $col) {
            if (!in_array($col, $tableFields, true)) {
                unset($data[$col]);
            }
        }
        return $data;
    }

    function addAccount($data): array
    {
        if ($this->fetchByUsername($data['username'])) {
            return ['status' => false, 'msg' => '账号已存在'];
        }
        $account = new Account();
        $data['message'] = "未执行任务";
        $data = $this->filterOptionalColumns($data);
        $account = $account->create($data);
        $backendService = Container::getInstance()->make('backendService');
        $backendResult = $backendService->addTask($account->id);
        $result = [];
        if ($backendResult['status']) {
            $result['status'] = true;
            $result['msg'] = '添加成功';
        } else {
            $result['status'] = true;
            $result['msg'] = '添加成功，但后端接口调用失败：' . $backendResult['msg'];
        }
        return $result;
    }

    function fetchByUsername($username)
    {
        return $this->where('username', $username)->find();
    }

    function deleteAccount($id): array
    {
        $account = $this->fetch($id);
        if (!$account) {
            return ['status' => false, 'msg' => '账号不存在'];
        }
        $result = [];
        $result['status'] = Db::transaction(function () use ($account, $id) {
            $pages = Db::table('share')->field('id, account_list')
                ->where('owner', $account->owner)->lock(true)->select();
            foreach ($pages as $page) {
                $ids = array_map('intval', explode(',', $page['account_list']));
                if (!in_array((int)$id, $ids, true)) {
                    continue;
                }
                $remaining = array_diff($ids, [(int)$id]);
                if (!$remaining) {
                    Db::table('share')->where('id', $page['id'])->delete();
                } else {
                    Db::table('share')->where('id', $page['id'])
                        ->update(['account_list' => implode(',', $remaining)]);
                }
            }
            if (!$account->delete()) {
                throw new \RuntimeException('删除账号失败');
            }
            return true;
        });
        // 通知后端接口
        if ($result['status']) {
            $backendService = Container::getInstance()->make('backendService');
            $backendResult = $backendService->removeTask($id);
            if ($backendResult['status']) {
                $result['msg'] = '删除成功';
            } else {
                $result['status'] = false;
                $result['msg'] = '删除成功，但后端接口错误：' . $backendResult['msg'];
            }
        } else {
            $result['msg'] = '删除失败';
        }
        return $result;
    }

    function fetch($id)
    {
        return $this->where('id', $id)->find();
    }

    function updateAccount($id, $data): array
    {
        $account = $this->fetch($id);
        if (!$account) {
            return ['status' => false, 'msg' => '账号不存在'];
        }
        if ($account->username != $data['username']) {
            if ($this->fetchByUsername($data['username'])) {
                return ['status' => false, 'msg' => '用户名已存在'];
            }
        }
        try {
            $tableFields = $this->getTableFields();
            if (in_array('cooldown_until', $tableFields, true)) {
                $data['cooldown_until'] = null;
            }
            if (in_array('account_state', $tableFields, true) && ($account->account_state ?? null) === 'unknown') {
                $data['account_state'] = null;
            }
        } catch (\Throwable $e) {
            // 忽略未迁移表字段探测异常
        }
        $data = $this->filterOptionalColumns($data);
        $result = [];
        $result['status'] = $account->update($data, ['id' => $id]);
        if ($result['status']) {
            $backendService = Container::getInstance()->make('backendService');
            $backendResult = $backendService->restartTask($id, $data);
            if ($backendResult['status']) {
                $result['msg'] = '修改成功';
            } else {
                $result['msg'] = '修改成功，但后端接口错误：' . $backendResult['msg'];
            }
        } else {
            $result['msg'] = '修改失败';
        }
        return $result;
    }

    function getTaskList(): array
    {
        return $this->column('id');
    }

    function resetCooldown($id): array
    {
        $account = $this->fetch($id);
        if (!$account) {
            return ['status' => false, 'msg' => '账号不存在'];
        }
        $updateData = [];
        try {
            $tableFields = $this->getTableFields();
            if (in_array('cooldown_until', $tableFields, true)) {
                $updateData['cooldown_until'] = null;
            }
            if (in_array('account_state', $tableFields, true) && ($account->account_state ?? null) === 'unknown') {
                $updateData['account_state'] = null;
            }
        } catch (\Throwable $e) {
            // 忽略未迁移表字段探测异常
        }
        if (\app\service\AccountStatusPolicy::isTemporaryUnavailable((string)$account->message)) {
            $updateData['message'] = '冷却已重置，等待重新检测';
        }
        if (!empty($updateData)) {
            $account->update($updateData, ['id' => $id]);
        }
        $backendService = Container::getInstance()->make('backendService');
        $backendResult = $backendService->resetCooldown($id);
        if ($backendResult['status']) {
            return ['status' => true, 'msg' => '冷却已重置，任务将立即重新检测'];
        }
        return ['status' => false, 'msg' => '面板冷却已清除，但后端接口调用失败：' . $backendResult['msg']];
    }
}
