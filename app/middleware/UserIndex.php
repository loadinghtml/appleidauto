<?php
declare (strict_types=1);

namespace app\middleware;

use Closure;
use think\facade\Session;

class UserIndex
{

    public function handle($request, Closure $next)
    {
        if (!Session::get('user_id')) {
            return redirect('/index');
        } else {
            return $next($request);
        }
    }
}
