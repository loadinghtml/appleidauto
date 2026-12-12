#!/usr/bin/env bash
set -Eeuo pipefail

VERSION="11.45.15"
IMAGE="selenium/standalone-chrome"
NAME="webdriver"
PORT="4444"
MAX_SESSIONS="10"
READY_TIMEOUT="120"
ACTION="start"
UI_LANG="zh_cn"
INTERACTIVE=false
LANG_SELECTED=false
if [[ $# -eq 0 ]]; then INTERACTIVE=true; fi

text() {
    case "$UI_LANG" in
        en_us) printf '%s' "$2" ;;
        vi_vn) printf '%s' "$3" ;;
        *) printf '%s' "$1" ;;
    esac
}

fail() { printf '%s: %s\n' "$(text '错误' 'Error' 'Lỗi')" "$1" >&2; exit 1; }

prompt() {
    local variable=$1 input=""
    shift
    printf '%s ' "$(text "$@")"
    IFS= read -r input || fail "$(text '输入已结束，已取消操作' 'Input ended; operation cancelled' 'Đã hết dữ liệu nhập; hủy thao tác')"
    printf -v "$variable" '%s' "${input%$'\r'}"
}

usage() {
    if [[ "$UI_LANG" == en_us ]]; then
        cat <<'HELP'
Standalone AppleAuto WebDriver. Does not start the backend or account tasks.
Run without arguments to choose language, action, port and maximum sessions.
Usage: bash start_webdriver.sh [start|stop|restart|status|logs] [options]
  --port PORT          Host port (default 4444)
  --max-sessions N     Maximum sessions (default 10)
  --name NAME          Container name (default webdriver)
  --image IMAGE        Image (default selenium/standalone-chrome)
  --timeout SECONDS    Readiness timeout (default 120)
  --lang LANG          zh_cn, en_us or vi_vn
  --menu               Open the interactive menu
  -h, --help           Show help
Existing containers keep their original settings. Only missing images are pulled.
HELP
        return
    elif [[ "$UI_LANG" == vi_vn ]]; then
        cat <<'HELP'
AppleAuto WebDriver độc lập. Không khởi động backend hoặc tác vụ tài khoản.
Chạy không có tham số để chọn ngôn ngữ, thao tác, cổng và số phiên tối đa.
Cách dùng: bash start_webdriver.sh [start|stop|restart|status|logs] [tùy chọn]
  --port PORT          Cổng máy chủ (mặc định 4444)
  --max-sessions N     Số phiên tối đa (mặc định 10)
  --name NAME          Tên container (mặc định webdriver)
  --image IMAGE        Image (mặc định selenium/standalone-chrome)
  --timeout SECONDS    Thời gian chờ sẵn sàng (mặc định 120)
  --lang LANG          zh_cn, en_us hoặc vi_vn
  --menu               Mở menu tương tác
  -h, --help           Hiển thị trợ giúp
Container hiện có giữ nguyên cấu hình. Chỉ tải image khi chưa có trên máy.
HELP
        return
    fi
    cat <<'HELP'
独立运行 AppleAuto WebDriver，不启动管理后端或账号任务。
无参数运行进入交互菜单，可选择语言、操作、端口和最大会话数。

用法：bash start_webdriver.sh [start|stop|restart|status|logs] [选项]
  --port PORT          宿主机端口，默认 4444
  --max-sessions N     最大会话数，默认 10
  --name NAME          容器名称，默认 webdriver
  --image IMAGE        Selenium 镜像，默认 selenium/standalone-chrome
  --timeout SECONDS    等待服务就绪的秒数，默认 120
  --lang LANG          zh_cn、en_us 或 vi_vn
  --menu               打开交互菜单
  -h, --help           显示帮助

示例：bash start_webdriver.sh start --port 44444
      bash start_webdriver.sh status
      bash start_webdriver.sh logs

已有同名容器时保留其配置并复用；端口、会话数、镜像选项只用于新建容器。
优先使用本地镜像，仅在本地不存在时拉取，不自动升级或删除已有容器。
HELP
}

if [[ $# -gt 0 && "$1" != -* ]]; then ACTION=$1; shift; fi
while [[ $# -gt 0 ]]; do
    case "$1" in
        --port|--max-sessions|--name|--image|--timeout|--lang)
            [[ $# -ge 2 && -n "$2" ]] || fail "$(text '选项缺少参数' 'Missing option value' 'Thiếu giá trị tùy chọn'): $1"
            case "$1" in
                --port) PORT=$2 ;;
                --max-sessions) MAX_SESSIONS=$2 ;;
                --name) NAME=$2 ;;
                --image) IMAGE=$2 ;;
                --timeout) READY_TIMEOUT=$2 ;;
                --lang) UI_LANG=$2; LANG_SELECTED=true ;;
            esac
            shift 2 ;;
        -h|--help) usage; exit 0 ;;
        --menu) INTERACTIVE=true; shift ;;
        *) fail "$(text '未知选项' 'Unknown option' 'Tùy chọn không hợp lệ'): $1" ;;
    esac
done
case "$UI_LANG" in
    1|zh_cn) UI_LANG=zh_cn ;;
    2|en_us) UI_LANG=en_us ;;
    3|vi_vn) UI_LANG=vi_vn ;;
    *) fail 'Language must be zh_cn, en_us or vi_vn (1/2/3)' ;;
esac

if [[ "$INTERACTIVE" == true ]]; then
    selection=""
    if [[ "$LANG_SELECTED" != true ]]; then
        printf '请选择语言 | Select language | Chọn ngôn ngữ\n1. 简体中文\n2. English\n3. Tiếng Việt\n'
        prompt selection '请选择（默认 1）：' 'Select (default 1):' 'Chọn (mặc định 1):'
        case "${selection:-1}" in
            1) UI_LANG=zh_cn ;;
            2) UI_LANG=en_us ;;
            3) UI_LANG=vi_vn ;;
            *) fail 'Language selection must be 1, 2 or 3' ;;
        esac
    fi
    printf '%s\n' "$(text '1. 启动 WebDriver（默认）' '1. Start WebDriver (default)' '1. Khởi động WebDriver (mặc định)')"
    printf '%s\n' "$(text '2. 停止' '2. Stop' '2. Dừng')" "$(text '3. 重启' '3. Restart' '3. Khởi động lại')" \
        "$(text '4. 查看状态' '4. Status' '4. Xem trạng thái')" "$(text '5. 查看日志' '5. Logs' '5. Xem nhật ký')" "$(text '0. 退出' '0. Exit' '0. Thoát')"
    prompt selection '请选择操作（默认 1）：' 'Select action (default 1):' 'Chọn thao tác (mặc định 1):'
    case "${selection:-1}" in
        1) ACTION=start ;; 2) ACTION=stop ;; 3) ACTION=restart ;;
        4) ACTION=status ;; 5) ACTION=logs ;; 0) exit 0 ;;
        *) fail "$(text '操作必须为 0—5' 'Action must be 0-5' 'Thao tác phải từ 0 đến 5')" ;;
    esac
    if [[ "$ACTION" == start ]]; then
        printf '%s\n' "$(text '已有同名容器将复用原配置；以下设置仅用于新建容器。' 'Existing containers retain their settings; the following values apply only to new containers.' 'Container hiện có giữ nguyên cấu hình; các giá trị sau chỉ áp dụng khi tạo mới.')"
        prompt selection "请输入端口（默认 $PORT）：" "Host port (default $PORT):" "Cổng máy chủ (mặc định $PORT):"
        PORT=${selection:-$PORT}
        prompt selection "请输入最大会话数（默认 $MAX_SESSIONS）：" "Maximum sessions (default $MAX_SESSIONS):" "Số phiên tối đa (mặc định $MAX_SESSIONS):"
        MAX_SESSIONS=${selection:-$MAX_SESSIONS}
    fi
fi

case "$ACTION" in start|stop|restart|status|logs) ;; *) fail "$(text '未知操作' 'Unknown action' 'Thao tác không hợp lệ'): $ACTION" ;; esac
[[ "$NAME" =~ ^[a-zA-Z0-9][a-zA-Z0-9_.-]*$ ]] || fail "$(text '容器名格式不正确' 'Invalid container name' 'Tên container không hợp lệ')"
[[ "$PORT" =~ ^[0-9]{1,5}$ ]] || fail "$(text '端口必须是 1—65535' 'Port must be 1-65535' 'Cổng phải từ 1 đến 65535')"
PORT=$((10#$PORT))
((PORT >= 1 && PORT <= 65535)) || fail "$(text '端口必须是 1—65535' 'Port must be 1-65535' 'Cổng phải từ 1 đến 65535')"
[[ "$MAX_SESSIONS" =~ ^[1-9][0-9]*$ ]] || fail "$(text '最大会话数必须为正整数' 'Maximum sessions must be a positive integer' 'Số phiên tối đa phải là số nguyên dương')"
[[ "$READY_TIMEOUT" =~ ^[1-9][0-9]{0,3}$ ]] || fail "$(text '就绪等待时间必须为 1—9999 秒' 'Timeout must be 1-9999 seconds' 'Thời gian chờ phải từ 1 đến 9999 giây')"
[[ "$IMAGE" != -* && "$IMAGE" != *[[:space:]]* ]] || fail "$(text '镜像名称格式不正确' 'Invalid image name' 'Tên image không hợp lệ')"
command -v docker >/dev/null 2>&1 || fail "$(text '未安装 Docker，请先安装并启动 Docker' 'Install and start Docker first' 'Vui lòng cài đặt và khởi động Docker trước')"
docker info >/dev/null 2>&1 || fail "$(text '无法连接 Docker，请检查服务状态或当前用户权限' 'Docker unavailable; check daemon and permissions' 'Không kết nối được Docker; kiểm tra dịch vụ và quyền truy cập')"

exists() { docker container inspect "$NAME" >/dev/null 2>&1; }
running() { [[ "$(docker inspect -f '{{.State.Running}}' "$NAME")" == true ]]; }

show_status() {
    printf '%s: %s\n' "$(text '容器' 'Container' 'Container')" "$NAME"
    docker inspect -f "$(text '镜像' 'Image' 'Image'): {{.Config.Image}} $(text '状态' 'Status' 'Trạng thái'): {{.State.Status}}" "$NAME"
    printf '%s:\n' "$(text '端口映射' 'Port mappings' 'Ánh xạ cổng')"
    docker port "$NAME" 4444/tcp
}

wait_ready() {
    local deadline=$((SECONDS + READY_TIMEOUT)) result
    printf '%s (%ss)\n' "$(text '等待 Selenium 就绪，最长' 'Waiting for Selenium; timeout' 'Đang chờ Selenium; thời gian chờ')" "$READY_TIMEOUT"
    while ((SECONDS < deadline)); do
        running || fail "$(text '容器已停止，请检查' 'Container stopped; check' 'Container đã dừng; kiểm tra'): docker logs $NAME"
        # Probe inside the container so existing/custom host port mappings still work.
        result=$(docker exec "$NAME" curl --noproxy '*' --fail --silent --max-time 2 http://127.0.0.1:4444/status 2>/dev/null || true)
        if [[ "$result" =~ \"ready\"[[:space:]]*:[[:space:]]*true ]]; then
            printf '%s\n' "$(text 'WebDriver 已就绪。' 'WebDriver is ready.' 'WebDriver đã sẵn sàng.')"
            show_status
            return 0
        fi
        sleep 1
    done
    fail "$(text 'Selenium 未在规定时间内就绪，请检查' 'Selenium readiness timed out; check' 'Hết thời gian chờ Selenium; kiểm tra'): docker logs $NAME"
}

printf 'AppleAuto WebDriver %s\n' "$VERSION"
if [[ "$ACTION" != start ]]; then exists || fail "$(text '未找到容器' 'Container not found' 'Không tìm thấy container'): $NAME"; fi
case "$ACTION" in
    start)
        if exists; then
            printf '%s\n' "$(text '复用已有容器，保留原端口、镜像和会话配置。' 'Reusing existing container with its original port, image and session settings.' 'Sử dụng lại container với cổng, image và cấu hình phiên hiện có.')"
            if ! running; then docker start "$NAME" >/dev/null; fi
        else
            if ! docker image inspect "$IMAGE" >/dev/null 2>&1; then
                docker pull "$IMAGE"
            fi
            docker run -d --name "$NAME" \
                --log-opt max-size=1m --log-opt max-file=1 \
                --shm-size=1g --restart=always \
                -e "SE_NODE_MAX_SESSIONS=$MAX_SESSIONS" \
                -e SE_NODE_OVERRIDE_MAX_SESSIONS=true \
                -e SE_SESSION_RETRY_INTERVAL=1 -e SE_START_VNC=false \
                -p "$PORT:4444" "$IMAGE"
        fi
        wait_ready ;;
    restart) docker restart "$NAME" >/dev/null; wait_ready ;;
    stop) docker stop "$NAME" >/dev/null; printf '%s\n' "$(text 'WebDriver 已停止。' 'WebDriver stopped.' 'WebDriver đã dừng.')" ;;
    status) show_status ;;
    logs) docker logs --tail 100 -f "$NAME" ;;
esac
