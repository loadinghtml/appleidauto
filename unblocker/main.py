import argparse
import base64
import logging
from logging.handlers import RotatingFileHandler
import os
import random
import re
import string
import time
import tempfile
import uuid
import hashlib
import imaplib
from email import message_from_bytes
from email.utils import parsedate_to_datetime
from functools import wraps
from json import loads, dumps
from html import unescape
from urllib.parse import urlsplit, unquote, parse_qsl

import ddddocr
import schedule
from requests import get, post
from selenium import webdriver
from selenium.webdriver.common.by import By
from selenium.webdriver.common.keys import Keys
from selenium.webdriver.support import expected_conditions as EC
from selenium.webdriver.support.wait import WebDriverWait
from selenium.common.exceptions import TimeoutException, StaleElementReferenceException, WebDriverException

from proxy_bridge import LocalSocks5Bridge, get_bridge_advertise_host, parse_socks5_proxy


VERSION = "11.45.15"
parser = argparse.ArgumentParser(description="")
parser.add_argument("-api_url", help="API URL")
parser.add_argument("-api_key", help="API key")
parser.add_argument("-taskid", help="Task ID")
parser.add_argument("-lang", help="Output language", default="zh_cn")
parser.add_argument("-debug", help="Debug mode", action="store_true")
args = parser.parse_args()

LOG_CONTEXT = {"run_id": "startup"}


class AppleHTTP503(Exception):
    """A transport failure is not evidence of an invalid or locked account."""


def human_pause(min_seconds=0.6, max_seconds=1.8):
    time.sleep(random.uniform(min_seconds, max_seconds))


def _imap_connect():
    client = imaplib.IMAP4_SSL(config.email_imap_host, int(config.email_imap_port or 993), timeout=15)
    client.login(config.email_imap_user or config.username, config.email_imap_pass)
    client.select("INBOX")
    return client


def get_imap_latest_uid():
    try:
        client = _imap_connect()
        try:
            status, data = client.uid("search", None, "ALL")
            if status != "OK" or not data or not data[0]:
                return 0
            uids = [int(item) for item in data[0].split() if item.isdigit()]
            return max(uids) if uids else 0
        finally:
            try:
                client.logout()
            except BaseException:
                pass
    except BaseException as e:
        logger.warning("[email-unlock] 无法读取 IMAP 收件箱基线 UID: %s", type(e).__name__)
        return 0


def extract_apple_reset_link(raw_email, target_email=""):
    msg = message_from_bytes(raw_email)
    sender = str(msg.get("From") or "").lower()
    if "apple.com" not in sender:
        return ""
    texts = []
    if msg.is_multipart():
        for part in msg.walk():
            ctype = (part.get_content_type() or "").lower()
            if ctype in ("text/html", "text/plain"):
                payload = part.get_payload(decode=True)
                if payload:
                    charset = part.get_content_charset() or "utf-8"
                    texts.append(payload.decode(charset, errors="ignore"))
    else:
        payload = msg.get_payload(decode=True)
        if payload:
            charset = msg.get_content_charset() or "utf-8"
            texts.append(payload.decode(charset, errors="ignore"))
    expected = (target_email or "").strip().lower()
    if expected:
        recipient_headers = " ".join(
            str(msg.get(h) or "") for h in ("To", "Delivered-To", "X-Original-To", "Envelope-To")
        ).lower()
        body_blob = "\n".join(texts).lower()
        if expected not in recipient_headers and expected not in body_blob:
            return ""
    pattern = re.compile(r"https://iforgot\.apple\.com/[^\s\"'<>]+", re.I)
    for text in texts:
        cleaned = unescape(text)
        for match in pattern.findall(cleaned):
            url = match.rstrip(").,;\"'")
            if len(url) > len("https://iforgot.apple.com/") + 8:
                return url
    return ""


def fetch_apple_reset_link(since_uid, timeout_seconds=90, target_email=""):
    deadline = time.monotonic() + timeout_seconds
    while time.monotonic() < deadline:
        try:
            client = _imap_connect()
            try:
                criteria = f"UID {since_uid + 1}:*" if since_uid > 0 else "ALL"
                status, data = client.uid("search", None, criteria)
                if status == "OK" and data and data[0]:
                    uids = [int(item) for item in data[0].split() if item.isdigit() and int(item) > since_uid]
                    for uid in reversed(uids[-10:]):
                        f_status, msg_data = client.uid("fetch", str(uid), "(RFC822)")
                        if f_status == "OK" and msg_data and isinstance(msg_data[0], tuple):
                            link = extract_apple_reset_link(msg_data[0][1], target_email=target_email)
                            if link:
                                return link
            finally:
                try:
                    client.logout()
                except BaseException:
                    pass
        except BaseException as e:
            logger.warning("[email-unlock] IMAP 收信重试中 error=%s", type(e).__name__)
        time.sleep(5)
    return ""


def build_cooldown_scope(config_result=None):
    if isinstance(config_result, dict):
        proxy_protocol = str(config_result.get("proxy_protocol") or "").strip()
        proxy_content = str(config_result.get("proxy_content") or "").strip()
        proxy_id = config_result.get("proxy_id")
        if proxy_protocol and proxy_content:
            return f"proxy:{proxy_id}:{proxy_protocol}:{proxy_content}"
    return "direct"


def cooldown_state_path(scope=None):
    root = os.path.abspath(os.environ.get("APPLEAUTO_ERROR_DIR") or "errors")
    directory = os.path.join(root, "state")
    os.makedirs(directory, mode=0o700, exist_ok=True)
    effective_scope = scope if scope is not None else LOG_CONTEXT.get("cooldown_scope", "direct")
    raw_key = f"{args.api_url}\n{args.taskid}\n{effective_scope}"
    key = hashlib.sha256(raw_key.encode()).hexdigest()[:24]
    return os.path.join(directory, "cooldown-" + key + ".json")


def load_apple_cooldown(scope=None):
    effective_scope = scope if scope is not None else LOG_CONTEXT.get("cooldown_scope", "direct")
    LOG_CONTEXT["cooldown_scope"] = effective_scope
    cache = LOG_CONTEXT.setdefault("cooldown_by_scope", {})
    state = cache.setdefault(effective_scope, {"until": 0, "failures": 0})
    LOG_CONTEXT["cooldown"] = state
    try:
        with open(cooldown_state_path(effective_scope), encoding="utf-8") as handle:
            stored = loads(handle.read(4096))
        if isinstance(stored, dict) and isinstance(stored.get("until"), (int, float)) and isinstance(stored.get("failures"), int):
            # State contains timing and counters only; never credentials or proxy URLs.
            if 0 <= stored["until"] <= time.time() + 7 * 86400 and 0 <= stored["failures"] <= 100:
                if stored["until"] >= state.get("until", 0):
                    state.update(until=stored["until"], failures=stored["failures"])
    except FileNotFoundError:
        pass
    except (OSError, ValueError, TypeError):
        logger.warning("[cooldown] 无法读取冷却记录，保留当前进程中的冷却状态")
    return state


def save_apple_cooldown(state, scope=None):
    effective_scope = scope if scope is not None else LOG_CONTEXT.get("cooldown_scope", "direct")
    cache = LOG_CONTEXT.setdefault("cooldown_by_scope", {})
    cache[effective_scope] = dict(state)
    LOG_CONTEXT["cooldown"] = cache[effective_scope]
    temporary = None
    try:
        destination = cooldown_state_path(effective_scope)
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=os.path.dirname(destination), delete=False) as handle:
            temporary = handle.name
            handle.write(dumps({"until": state.get("until", 0), "failures": state.get("failures", 0)}))
        os.replace(temporary, destination)
    except OSError:
        logger.warning("[cooldown] 冷却记录写入失败，本次仍在内存中执行冷却")
    finally:
        if temporary and os.path.exists(temporary):
            try:
                os.unlink(temporary)
            except OSError:
                pass


def scan_apple_503(entries):
    requests = LOG_CONTEXT.setdefault("apple_request_metadata", {})
    messages = []
    headers = {}
    for entry in entries:
        try:
            message = loads(entry["message"])["message"]
            messages.append(message)
            params = message.get("params", {})
            request_id = params.get("requestId")
            if message.get("method") == "Network.requestWillBeSent":
                request = params.get("request", {})
                requests[request_id] = {"url": request.get("url", ""), "type": params.get("type")}
            elif message.get("method") == "Network.responseReceivedExtraInfo":
                headers[request_id] = params.get("headers", {})
        except (ValueError, KeyError, TypeError):
            continue
    if len(requests) > 1000:
        for key in list(requests)[:-500]:
            del requests[key]
    for message in messages:
        params = message.get("params", {})
        request_id = params.get("requestId")
        response = params.get("response", {})
        if message.get("method") == "Network.responseReceived":
            resource_type = params.get("type")
        elif message.get("method") == "Network.responseReceivedExtraInfo":
            metadata = requests.get(request_id, {})
            response = {"url": metadata.get("url", ""), "status": params.get("statusCode"), "headers": params.get("headers", {})}
            resource_type = metadata.get("type")
        else:
            continue
        url = urlsplit(response.get("url", ""))
        host = url.hostname or ""
        if (response.get("status") != 503 or not (host == "apple.com" or host.endswith(".apple.com"))
                or resource_type not in ("Document", "XHR", "Fetch") or url.path.rstrip("/") == "/jslog"):
            continue
        if not LOG_CONTEXT.get("apple_503"):
            path = "/".join("[REDACTED_ID]" if len(part) > 40 or "@" in unquote(part) else part for part in url.path.split("/"))
            detail = {"status": 503, "host": host, "path": redact_response_text(path), "request_id": request_id}
            detail.update(capture_509_response(response, request_id, headers.get(request_id)))
            LOG_CONTEXT["apple_503"] = detail
            logger.info("[apple-503] Apple 暂时不可用，停止当前任务；本次无法确认账号状态")
        break


def ensure_apple_available():
    if not LOG_CONTEXT.get("apple_503") and globals().get("driver") is not None:
        try:
            entries = read_performance_logs()
        except (WebDriverException, AttributeError, TypeError, KeyError):
            entries = []
        pending = LOG_CONTEXT.setdefault("pending_performance_logs", [])
        pending.extend(entries)
        del pending[:-1000]
        scan_apple_503(entries)
    if LOG_CONTEXT.get("apple_503"):
        raise AppleHTTP503("Apple HTTP 503; account state unknown")


def apple_operation(function):
    @wraps(function)
    def guarded(*arguments, **keywords):
        ensure_apple_available()
        try:
            result = function(*arguments, **keywords)
        except AppleHTTP503:
            raise
        except Exception:
            ensure_apple_available()
            raise
        ensure_apple_available()
        return result
    return guarded


def guard_apple_driver(web_driver):
    execute = web_driver.execute
    def guarded(command, params=None):
        submission = command in ("get", "goBack", "goForward", "refresh", "clickElement", "submitElement")
        if command == "sendKeysToElement":
            text = str((params or {}).get("text", "")) + "".join((params or {}).get("value", []))
            submission = "\ue006" in text or "\ue007" in text
        if submission:
            ensure_apple_available()
        result = execute(command, params)
        if submission:
            ensure_apple_available()
        return result
    web_driver.execute = guarded


def start_apple_cooldown():
    state = load_apple_cooldown()
    failures = min(100, int(state.get("failures", 0)) + 1)
    seconds = min(3600, 600 * 2 ** min(failures - 1, 3))
    retry_after = LOG_CONTEXT.get("apple_503", {}).get("response_headers", {}).get("retry-after", "")
    try:
        retry_seconds = int(retry_after) if str(retry_after).strip().isdigit() else parsedate_to_datetime(str(retry_after)).timestamp() - time.time()
        seconds = max(seconds, min(7 * 86400, max(0, int(retry_seconds))))
    except (ValueError, TypeError, OverflowError):
        pass
    # Add 10%-25% jitter to prevent multiple containers from waking up in lockstep after HTTP 503.
    jitter = int(seconds * random.uniform(0.10, 0.25))
    seconds = min(7 * 86400, seconds + jitter)
    state.update(failures=failures, until=time.time() + seconds)
    save_apple_cooldown(state)
    return seconds


def redact_log_message(message):
    text = str(message)
    values = [getattr(args, "api_key", None)]
    values.extend(LOG_CONTEXT.get("secrets", ()))
    current_config = globals().get("config")
    account = globals().get("id")
    for obj, fields in [(current_config, ("password", "proxy_content", "tg_bot_token", "wx_pusher_id", "webhook")),
                        (account, ("password",))]:
        if obj is not None:
            values.extend(getattr(obj, name, None) for name in fields)
    for value in values[:]:
        if not isinstance(value, str):
            continue
        try:
            parsed = urlsplit(value if "://" in value else "socks5://" + value)
            values.extend(unquote(part) for part in (parsed.username, parsed.password) if part)
            if "://" in value:
                values.extend(part for key, part in parse_qsl(parsed.query))
                tail = parsed.path.rsplit("/", 1)[-1]
                if len(tail) >= 8:
                    values.append(unquote(tail))
            elif value.count(":") == 3 and "@" not in value:
                values.append(parse_socks5_proxy(value)[3])
        except (ValueError, TypeError):
            pass
    for value in sorted({v for v in values if isinstance(v, str) and len(v) >= 4}, key=len, reverse=True):
        text = text.replace(value, "[REDACTED]")
    text = re.sub(r"((?:https?|socks5h?)://)[^/\s]+@", r"\1[REDACTED]@", text)
    text = re.sub(r"(?<![\w/])[^/\s:@]+:[^/\s]+@(?=[A-Za-z0-9.\[])", "[REDACTED]@", text)
    text = re.sub(r'''(?i)(\b(?:api[_ -]?key|password|passwd|token)\b["']?\s*[:=]\s*)(?:"[^"]*"|'[^']*'|[^\s,;}]+)''',
                  r"\1[REDACTED]", text)
    return text


class TaskLogFilter(logging.Filter):
    def filter(self, record):
        # Production is quiet by default. Diagnostics remain available on disk
        # through the independent error archives and can be logged on demand.
        diagnostic_logs = os.environ.get("APPLEAUTO_DIAGNOSTIC_LOGS", "").strip().lower() in ("1", "true", "yes", "on")
        if not diagnostic_logs:
            if record.levelno >= logging.WARNING:
                return False
            if str(record.msg).startswith(("[network]", "[diagnostic-file]", "[webdriver-", "[page-loading]",
                                           "[captcha-", "[image-", "[recognition]", "[input-fill]", "[appleid-login]")):
                return False
        record.task_id = args.taskid or "-"
        record.run_id = LOG_CONTEXT["run_id"]
        record.msg = redact_log_message(record.getMessage())
        record.args = ()
        return True


class TaskLogFormatter(logging.Formatter):
    def formatException(self, exc_info):
        return redact_log_message(super().formatException(exc_info))


logger = logging.getLogger()
logger.setLevel('INFO')
BASIC_FORMAT = "%(asctime)s [%(levelname)s] [task=%(task_id)s run=%(run_id)s] %(message)s"
DATE_FORMAT = "%Y-%m-%d %H:%M:%S"
formatter = TaskLogFormatter(BASIC_FORMAT, DATE_FORMAT)
chlr = logging.StreamHandler()
chlr.setFormatter(formatter)
chlr.addFilter(TaskLogFilter())
logger.addHandler(chlr)
try:
    log_directory = os.environ.get("APPLEAUTO_LOG_DIR") or "logs"
    os.makedirs(log_directory, mode=0o700, exist_ok=True)
    file_handler = RotatingFileHandler(os.path.join(log_directory, "appleauto.log"),
                                       maxBytes=5 * 1024 * 1024, backupCount=3, encoding="utf-8")
    file_handler.setFormatter(formatter)
    file_handler.addFilter(TaskLogFilter())
    logger.addHandler(file_handler)
except OSError as e:
    logger.warning("文件日志不可用，继续输出到控制台 [%s]", type(e).__name__)

if args.lang == "zh_cn" or args.lang == "":
    from lang import zh_cn as lang
elif args.lang == "en_us":
    from lang import en_us as lang
elif args.lang == "vi_vn":
    from lang import vi_vn as lang
else:
    logger.error("未知语言 | Language not supported")
    exit(1)
lang_text = lang()
debug = args.debug


class API:
    def __init__(self, url, key):
        self.url = url
        self.key = key

    def get_config(self, id):
        try:
            result = loads(post(f"{self.url}/api/get_task_info",
                                verify=True,
                                timeout=(5, 30),
                                headers={'key': self.key},
                                data={
                                    "id": id
                                }).text)

        except BaseException as e:
            logger.error(lang_text.ErrorRetrievingConfig)
            logger.error(e)
            return {"status": False}
        else:
            if result["code"] == 200:
                result["data"]["status"] = True
                return result["data"]
            else:
                logger.error(result["msg"])
                return {"status": False}

    def update(self, username, password, status, message, account_state=None, cooldown_until=None, proxy_id=None, appstore_disabled=None):
        if not LOG_CONTEXT.get("reporting_503"):
            ensure_apple_available()
        payload = {
            "username": username,
            "password": password,
            "status": status,
            "message": message
        }
        if account_state:
            payload["account_state"] = str(account_state)
        if isinstance(cooldown_until, (int, float)) and cooldown_until > 0:
            payload["cooldown_until"] = int(cooldown_until)
        if isinstance(proxy_id, int) and proxy_id > 0:
            payload["proxy_id"] = proxy_id
        if appstore_disabled is not None:
            payload["appstore_disabled"] = "1" if appstore_disabled else "0"
        exit_ip = str(LOG_CONTEXT.get("exit_ip") or "").strip()
        if exit_ip:
            payload["ip"] = exit_ip
        try:
            result = loads(post(f"{self.url}/api/update_account",
                                verify=True,
                                timeout=(5, 30),
                                headers={'key': self.key},
                                data=payload).text)
        except BaseException as e:
            logger.error(lang_text.failOnPasswordUpdate)
            logger.error(e)
            return False
        else:
            if result["status"]:
                return True
            else:
                logger.error(result["msg"])
                return False

    def update_message(self, username, message):
        return self.update(username, "", False, message)

    def get_password(self, username):
        try:
            result = loads(
                post(f"{self.url}/api/get_password",
                     verify=True,
                     timeout=(5, 30),
                     headers={'key': self.key},
                     data={
                         "username": username,
                     }).text)
        except BaseException as e:
            logger.error(lang_text.failOnRetrievingPassword)
            logger.error(e)
            return ""
        else:
            if result["status"]:
                return result["data"]["password"]
            else:
                logger.error(result["msg"])
                return ""

    def report_proxy_error(self, proxy_id):
        ensure_apple_available()
        try:
            result = loads(
                post(f"{self.url}/api/report_proxy_error",
                     verify=True,
                     timeout=(5, 30),
                     headers={'key': self.key},
                     data={"id": proxy_id}).text)
        except BaseException as e:
            logger.error(lang_text.failOnReportingProxyError)
            logger.error(e)
            return False
        else:
            if not result["status"]:
                logger.error(result["msg"])
            return result["status"]

    def disable_account(self, username):
        ensure_apple_available()
        try:
            result = loads(
                post(f"{self.url}/api/disable_account",
                     verify=True,
                     timeout=(5, 30),
                     headers={'key': self.key},
                     data={"username": username}).text)
        except BaseException as e:
            logger.error(lang_text.failOnDisablingAccount)
            logger.error(e)
            return False
        else:
            return True


class Config:
    def __init__(self, config_result):
        LOG_CONTEXT["secrets"] = tuple(config_result.get(key) for key in (
            "password", "proxy_content", "tg_bot_token", "wx_pusher_id", "webhook", "a1", "a2", "a3", "dob", "email_imap_pass")
            if isinstance(config_result.get(key), str))
        self.password_length = 10
        self.username = config_result["username"]
        self.password = config_result["password"] if "password" in config_result.keys() else "123456"
        self.dob = config_result["dob"]
        self.answer = {config_result["q1"]: config_result["a1"],
                       config_result["q2"]: config_result["a2"],
                       config_result["q3"]: config_result["a3"]}
        self.check_interval = config_result["check_interval"]
        self.webdriver = config_result["webdriver"]
        self.proxy_id = config_result["proxy_id"] if "proxy_id" in config_result.keys() else -1
        self.has_other_proxy = bool(config_result.get("has_other_proxy", False))
        self.proxy_type = config_result["proxy_protocol"] if "proxy_protocol" in config_result.keys() else ""
        self.proxy_content = config_result["proxy_content"] if "proxy_content" in config_result.keys() else ""
        self.tg_chat_id = config_result["tg_chat_id"] if "tg_chat_id" in config_result.keys() else ""
        self.tg_bot_token = config_result["tg_bot_token"] if "tg_bot_token" in config_result.keys() else ""
        self.wx_pusher_id = config_result["wx_pusher_id"] if "wx_pusher_id" in config_result.keys() else ""
        self.webhook = config_result["webhook"] if "webhook" in config_result.keys() else ""
        self.enable_check_password_correct = "check_password_correct" in config_result.keys()
        self.enable_delete_devices = "enable_delete_devices" in config_result.keys()
        self.enable_auto_update_password = "enable_auto_update_password" in config_result.keys()
        self.enable_email_unlock = bool(config_result.get("enable_email_unlock", False))
        self.email_imap_host = str(config_result.get("email_imap_host") or "").strip()
        self.email_imap_port = int(config_result.get("email_imap_port") or 993)
        self.email_imap_user = str(config_result.get("email_imap_user") or self.username).strip()
        self.email_imap_pass = str(config_result.get("email_imap_pass") or "")
        self.enable_block_security_reset = bool(config_result.get("enable_block_security_reset", False))
        self.notify_on_503 = bool(config_result.get("notify_on_503", False))
        self.headless = "task_headless" in config_result.keys()
        self.fail_retry = config_result["fail_retry"]
        self.enable = config_result["enable"]
        self.proxy = ""
        self.browser_proxy = ""
        self.requests_proxy = ""
        self.proxy_bridge = None
        if not debug and self.proxy_content != "" and self.proxy_type != "":
            # 新版本代理
            if "url" in self.proxy_type:
                try:
                    self.proxy_type = self.proxy_type.split("+")[0]
                    self.proxy_content = get(self.proxy_content).text.strip()
                except BaseException as e:
                    logger.error(lang_text.failOnRetrievingProxyFromAPI)
                    logger.error(e)
                    self.proxy_content = ""
                else:
                    logger.info(f"{lang_text.retrievedProxyFromAPI}: {self.proxy_type}://{self.proxy_content}")
            if self.proxy_content != "":
                if self.proxy_type in ("socks5", "socks5h"):
                    try:
                        socks_host, socks_port, socks_user, socks_pass = parse_socks5_proxy(self.proxy_content)
                        if socks_user or socks_pass:
                            bind_host = "127.0.0.1" if self.webdriver == "local" else "0.0.0.0"
                            self.proxy_bridge = LocalSocks5Bridge(
                                socks_host,
                                socks_port,
                                socks_user,
                                socks_pass,
                                bind_host=bind_host,
                            )
                            self.proxy_bridge.start()
                            advertise_host = get_bridge_advertise_host(self.webdriver)
                            self.browser_proxy = f"http://{advertise_host}:{self.proxy_bridge.port}"
                            self.requests_proxy = f"http://127.0.0.1:{self.proxy_bridge.port}"
                            self.proxy = f"socks5://{socks_host}:{socks_port}"
                        else:
                            self.proxy = f"{self.proxy_type}://{socks_host}:{socks_port}"
                            self.browser_proxy = self.proxy
                            self.requests_proxy = self.proxy
                    except BaseException as e:
                        logger.error(lang_text.invalidProxyType)
                        logger.error(e)
                        self.proxy = ""
                elif self.proxy_type == "http":
                    self.proxy = self.proxy_type + "://" + self.proxy_content.strip()
                    self.browser_proxy = self.proxy
                    self.requests_proxy = self.proxy
                else:
                    logger.error(lang_text.invalidProxyType)
                    self.proxy = ""
        if self.headless:
            logger.info(lang_text.backgroundRunning)
        if self.enable_delete_devices:
            logger.info(lang_text.removeDevice)
        if self.enable_check_password_correct:
            logger.info(lang_text.checkPassword)
        if self.enable_auto_update_password:
            logger.info(lang_text.autoUpdatePassword)
        if self.enable_email_unlock:
            logger.info("已启用 优先邮件解锁（IMAP）")
        if self.enable_block_security_reset:
            logger.info("已启用 重置密保屏蔽")
        if self.proxy_id != -1:
            logger.info(f"{lang_text.usingProxyID}: {self.proxy_id}\n{self.proxy}")
        if debug:
            logger.info("已启用调试模式 | Debug mode enabled")
            self.headless = False
            self.webdriver = "local"


class ID:
    def __init__(self, username, password, dob, answer):
        self.username = username
        self.password = password
        self.dob = dob
        self.answer = answer

    def generate_password(self):
        pw = ""
        str = string.digits * 2 + string.ascii_letters
        while not (re.match(r'^(?=.*[a-z])(?=.*[A-Z])(?=.*\d)', pw)):
            pw = ''.join(random.sample(str, k=config.password_length))
        return pw

    def get_answer(self, question):
        for item in self.answer:
            if question.find(item) != -1:
                return self.answer.get(item)
        return ""

    @apple_operation
    def refresh(self):
        started = time.monotonic()
        logger.info("[page-loading] 开始打开 Apple 密码恢复页面")
        try:
            driver.get("https://iforgot.apple.com/password/verify/appleid?language=en_US")
            try:
                driver.switch_to.alert.accept()
            except BaseException:
                pass
            WebDriverWait(driver, 10).until(
                EC.presence_of_element_located((By.CLASS_NAME, "iforgot-apple-id")))
        except BaseException as e:
            logger.error("[page-loading] 页面未就绪 type=%s elapsed=%.2fs", type(e).__name__, time.monotonic() - started)
            record_captcha_diagnostics("page-loading")
            logger.error(lang_text.failOnRefreshingPage)
            if config.proxy != "":
                logger.error(lang_text.proxyEnabledRefreshing)
                api.update_message(self.username, lang_text.proxyEnabledRefreshingAPI)
                api.report_proxy_error(config.proxy_id)
                notification(lang_text.proxyEnabledRefreshingAPI)
            else:
                api.update_message(self.username, lang_text.failOnLoadingPage)
                notification(lang_text.failOnLoadingPage)
            record_error()
            return False
        logger.info("[page-loading] 账号输入框已就绪 elapsed=%.2fs", time.monotonic() - started)
        try:
            text = driver.find_element(By.XPATH, "/html/body/center[1]/h1").text
        except BaseException:
            return True
        else:
            logger.error(request_failure_message())
            logger.error(text)
            api.update_message(self.username, lang_text.seeLog)
            if config.proxy != "":
                api.report_proxy_error(config.proxy_id)
            notification(lang_text.seeLog)
            return False

    @apple_operation
    def process_verify(self):
        # Only read the CAPTCHA image, and wait until its data has loaded.
        stage = "image-loading"
        started = time.monotonic()
        try:
            def captcha_image_ready(web_driver):
                image = web_driver.find_element(By.CSS_SELECTOR, "iforgot-captcha img")
                src = (image.get_attribute("src") or "").strip()
                if not src.startswith("data:image/") or ";base64," not in src:
                    return False
                return src.split(",", 1)[1].strip() or False

            for attempt in range(2):
                stage = "image-loading"
                image_started = time.monotonic()
                logger.info("[image-loading] 开始等待验证码 attempt=%s/2 timeout=20s", attempt + 1)
                try:
                    img = WebDriverWait(driver, 20, ignored_exceptions=(StaleElementReferenceException,)).until(captcha_image_ready)
                    logger.info("[image-loading] 图片数据已就绪 attempt=%s/2 elapsed=%.2fs", attempt + 1, time.monotonic() - image_started)
                    break
                except TimeoutException:
                    ensure_apple_available()
                    if attempt == 1:
                        raise
                    logger.warning("CAPTCHA image did not load in 20 seconds; requesting one new image")
                    stage = "image-refresh"
                    WebDriverWait(driver, 5).until(EC.element_to_be_clickable(
                        (By.CSS_SELECTOR, "iforgot-captcha .captcha-new-code"))).click()
                    logger.info("[image-refresh] 已点击 New Code，本次不再追加刷新")
            stage = "image-decoding"
            img_bytes = base64.b64decode(img, validate=True)
            logger.info("[image-decoding] 图片解码完成 bytes=%s", len(img_bytes))
            stage = "recognition"
            recognition_started = time.monotonic()
            code = ocr.classification(img_bytes)
            if not isinstance(code, str) or not code.strip():
                raise ValueError("CAPTCHA recognition returned an empty answer")
            code = code.strip()
            logger.info("[recognition] OCR 返回非空结果 chars=%s elapsed=%.2fs（不记录答案）", len(code), time.monotonic() - recognition_started)
            stage = "input-ready"
            captcha_element = WebDriverWait(driver, 10).until(
                EC.element_to_be_clickable((By.CSS_SELECTOR, "iforgot-captcha .captcha-input")))
            stage = "input-fill"
            captcha_element.clear()
            captcha_element.send_keys(code)
            if captcha_element.get_attribute("value") != code:
                raise ValueError("CAPTCHA input does not match the recognized answer")
            logger.info("[input-fill] 已清空旧答案并核对输入 chars=%s elapsed=%.2fs", len(code), time.monotonic() - started)
        except Exception as e:
            logger.error("%s [%s, %s] elapsed=%.2fs", lang_text.failOnGettingCaptcha, stage, type(e).__name__, time.monotonic() - started)
            logger.error(e)
            record_captcha_diagnostics(stage)
            api.update_message(self.username, lang_text.failOnGettingCaptcha)
            notification(lang_text.failOnGettingCaptcha)
            record_error()
            return False
        else:
            record_captcha_diagnostics("input-fill", level="info")
            return True

    @apple_operation
    def login(self):
        if not (self.refresh()):
            return False
        try:
            WebDriverWait(driver, 7).until(
                EC.presence_of_element_located((By.CLASS_NAME, "iforgot-apple-id")))
            human_pause(0.8, 1.8)
            input_element = driver.find_element(By.CLASS_NAME, "iforgot-apple-id")
            for char in self.username:
                input_element.send_keys(char)
            human_pause(0.6, 1.4)
        except BaseException:
            logger.error(lang_text.failOnRetrievingPage)
            if config.proxy != "":
                logger.error(lang_text.proxyEnabledRefreshing)
                api.update_message(self.username, lang_text.proxyEnabledGettingContent)
                api.report_proxy_error(config.proxy_id)
                notification(lang_text.proxyEnabledGettingContent)
            else:
                api.update_message(self.username, lang_text.failOnGettingPage)
                notification(lang_text.failOnGettingPage)
            record_error()
            return False
        captcha_attempt = 0
        while True:
            ensure_apple_available()
            captcha_attempt += 1
            if captcha_attempt > 3:
                api.update_message(self.username, "验证码连续三次未通过，已停止本次任务，等待下次检测")
                record_error()
                return False
            logger.info("[captcha-submit] 开始第 %s 轮验证码处理", captcha_attempt)
            if not self.process_verify():
                return False
            human_pause(0.7, 1.6)
            submit_started = time.monotonic()
            logger.info("[captcha-submit] 点击 Continue（不记录账号或验证码请求内容）")
            WebDriverWait(driver, 5).until(EC.presence_of_element_located((By.CLASS_NAME, "button-primary"))).click()
            try:
                WebDriverWait(driver, 8).until_not(EC.presence_of_element_located((By.CLASS_NAME, "loading")))
            except BaseException as e:
                logger.error("[captcha-submit] 等待响应失败 type=%s elapsed=%.2fs", type(e).__name__, time.monotonic() - submit_started)
                record_captcha_diagnostics("submit-response")
                logger.error(lang_text.failOnLoadingPage)
                api.update_message(self.username, lang_text.failOnLoadingPage)
                notification(lang_text.failOnLoadingPage)
                record_error()
                return False
            logger.info("[captcha-submit] 页面加载状态已结束 elapsed=%.2fs", time.monotonic() - submit_started)
            record_captcha_diagnostics("submit-response", level="info")
            ensure_apple_available()
            try:
                # 验证码错误
                WebDriverWait(driver, 3).until(EC.presence_of_element_located((By.XPATH,
                                                                               "/html/body/div[1]/iforgot-v2/app-container/div/iforgot-body/global-v2/main/idms-flow/div/forgot-password/div/div/div[1]/idms-step/div/div/div/div[2]/div/div[1]/div[2]/div/iforgot-captcha/div/div/div[1]/idms-textbox/idms-error-wrapper/div/idms-error/div/div/span")))
            except BaseException:
                logger.info("[captcha-result] 未发现验证码错误提示，继续检查账号响应；尚不能据此确认验证成功")
                break
            else:
                logger.info(lang_text.captchaFail)
                continue

        try:
            msg = WebDriverWait(driver, 3).until(EC.presence_of_element_located((By.XPATH,
                                                                                 "/html/body/div[1]/iforgot-v2/app-container/div/iforgot-body/global-v2/main/idms-flow/div/forgot-password/div/div/div[1]/idms-step/div/div/div/div[2]/div/div[1]/div[1]/div/idms-textbox/idms-error-wrapper/div/idms-error/div/div/span"))).get_attribute(
                "innerHTML")
        except BaseException:
            logger.info(lang_text.login)
            return True
        else:
            if "not active" in msg:
                logger.error(lang_text.accountNotActive)
                api.update_message(self.username, lang_text.accountNotActive)
                api.disable_account(self.username)
                notification(lang_text.accountNotActive)
            elif "not valid" in msg:
                logger.error(lang_text.accountNotValid)
                api.update_message(self.username, lang_text.accountNotValid)
                api.disable_account(self.username)
                notification(lang_text.accountNotValid)
            elif "Your request could not be completed because of an error" in msg:
                message = request_failure_message()
                logger.error(message)
                api.update_message(self.username, message)
                notification(message)
            else:
                logger.error(f"{lang_text.unknownError}: {msg}")
                api.update_message(self.username, lang_text.unknownError)
                notification(lang_text.unknownError)
            record_error()
            return False

    @apple_operation
    def check(self):
        try:
            driver.find_element(By.XPATH,
                                "/html/body/div[1]/iforgot-v2/app-container/div/iforgot-body/sa/idms-flow/div/main/div/authentication-method/div[2]/div/label/span")
        except BaseException:
            try:
                driver.find_element(By.CLASS_NAME, "date-input")
            except BaseException:
                logger.info(lang_text.notLocked)
                return True  # 未被锁定
            else:
                logger.info(lang_text.locked)
                return False  # 被锁定
        else:
            logger.info(lang_text.locked)
            return False  # 被锁定

    @apple_operation
    def check_2fa(self):
        try:
            driver.find_element(By.ID, "phoneNumber")
        except BaseException:
            logger.info(lang_text.twoStepnotEnabled)
            return False  # 未开启2FA
        else:
            logger.info(lang_text.twoStepEnabled)
            return True  # 已开启2FA

    @apple_operation
    def unlock_2fa(self):
        try:
            WebDriverWait(driver, 5).until(EC.presence_of_element_located
                                           ((By.CLASS_NAME, "unenroll"))).click()
        except BaseException:
            logger.error(lang_text.cantFindDisable2FA)
            api.update_message(self.username, lang_text.cantFindDisable2FA)
            notification(lang_text.cantFindDisable2FA)
            return False
        WebDriverWait(driver, 10).until(EC.presence_of_element_located((By.XPATH,
                                                                        "/html/body/div[4]/div/div/recovery-unenroll-start/div/idms-step/div/div/div/div[3]/idms-toolbar/div/div/div/button[1]"))).click()
        time.sleep(1)
        try:
            msg = WebDriverWait(driver, 3).until(
                EC.presence_of_element_located((By.CLASS_NAME, "error-content"))).get_attribute("innerHTML")
        except BaseException:
            pass
        else:
            logger.error(f"{lang_text.rejectedByApple}\n{msg.strip()}")
            api.update_message(self.username, lang_text.rejectedByApple)
            api.report_proxy_error(config.proxy_id)
            notification(f"{lang_text.rejectedByApple}")
            return False
        if self.process_dob():
            if self.process_security_question():
                driver.find_element(By.CLASS_NAME, "button-primary").click()
                if self.process_password():
                    return True
        return False

    @apple_operation
    def try_email_unlock(self, container_tag="main"):
        if not (config.enable_email_unlock and config.email_imap_host and config.email_imap_pass):
            return False
        logger.info("[email-unlock] 尝试优先使用邮件解锁")
        since_uid = get_imap_latest_uid()
        try:
            labels = driver.find_elements(By.XPATH, "//authentication-method//label")
            target = None
            for label in labels:
                text = (label.text or "").lower()
                if "email" in text or "邮件" in text or "邮箱" in text:
                    target = label
                    break
            if target is None:
                target = driver.find_element(
                    By.XPATH,
                    f"/html/body/div[1]/iforgot-v2/app-container/div/iforgot-body/sa/idms-flow/div/{container_tag}/div/authentication-method/div[2]/div[1]/label/span"
                )
            target.click()
            human_pause(0.6, 1.4)
            WebDriverWait(driver, 10).until(EC.presence_of_element_located((By.ID, "action"))).click()
        except BaseException as e:
            logger.warning("[email-unlock] 页面未找到邮件解锁选项，回退密保解锁: %s", type(e).__name__)
            return False
        ensure_apple_available()
        logger.info("[email-unlock] 已触发 Apple 发送重置邮件，开始轮询 IMAP 收信")
        reset_link = fetch_apple_reset_link(since_uid, timeout_seconds=90, target_email=self.username)
        if not reset_link:
            logger.warning("[email-unlock] 等待 Apple 重置邮件超时，将回退密保解锁")
            return False
        logger.info("[email-unlock] 已收到重置链接，正在打开重设密码页面")
        driver.get(reset_link)
        human_pause(1.0, 2.0)
        try:
            driver.find_element(By.CLASS_NAME, "pwdChange").click()
        except BaseException:
            pass
        return self.process_password()

    @apple_operation
    def block_security_reset(self):
        if not config.enable_block_security_reset:
            return True
        logger.info("[security-guard] 已开启重置密保屏蔽，检查账户安全设置页")
        try:
            driver.get("https://appleid.apple.com/account/manage/section/security")
            human_pause(1.2, 2.2)
            ensure_apple_available()
            logger.info("[security-guard] 安全设置页检查完成")
            return True
        except AppleHTTP503:
            raise
        except BaseException as e:
            logger.warning("[security-guard] 安全设置页检查跳过: %s", type(e).__name__)
            return False

    @apple_operation
    def unlock(self):
        if not (self.check()):
            try:
                driver.find_element(By.CLASS_NAME, "date-input")
            except BaseException:
                if self.try_email_unlock("main"):
                    return True
                # 选择选项
                try:
                    driver.find_element(By.XPATH,
                                        "/html/body/div[1]/iforgot-v2/app-container/div/iforgot-body/sa/idms-flow/div/main/div/authentication-method/div[2]/div[2]/label/span").click()
                except BaseException:
                    logger.error(lang_text.chooseFail)
                    api.update_message(self.username, lang_text.chooseFail)
                    notification(lang_text.chooseFail)
                    record_error()
                    return False
                WebDriverWait(driver, 10).until(EC.presence_of_element_located((By.ID, "action"))).click()
                # 填写生日
                time.sleep(1)
                if self.process_dob():
                    if self.process_security_question():
                        time.sleep(2)
                        try:
                            driver.find_element(By.CLASS_NAME, "pwdChange").click()
                        except BaseException:
                            pass
                        # 重置密码
                        return self.process_password()
                return False
            else:
                # 填写生日
                if not self.process_dob():
                    return False
                if self.try_email_unlock("section"):
                    return True
                # 选择选项
                try:
                    WebDriverWait(driver, 5).until(EC.presence_of_element_located((By.XPATH,
                                                                                   "/html/body/div[1]/iforgot-v2/app-container/div/iforgot-body/sa/idms-flow/div/section/div/authentication-method/div[2]/div[2]/label/span"))).click()
                except BaseException:
                    logger.error(lang_text.chooseFail)
                    api.update_message(self.username, lang_text.chooseFail)
                    notification(lang_text.chooseFail)
                    return False
                WebDriverWait(driver, 10).until(EC.presence_of_element_located((By.ID, "action"))).click()
                if self.process_security_question():
                    time.sleep(2)
                    try:
                        driver.find_element(By.CLASS_NAME, "pwdChange").click()
                    except BaseException:
                        pass
                    # 重置密码
                    return self.process_password()
        return True

    @apple_operation
    def login_appleid(self):
        logger.info("开始登录AppleID | Start logging in AppleID")
        self.appleid_login_state = "pending"
        answered = False
        stage = "account-input"

        def logged_in(reason):
            self.appleid_login_state = "success"
            driver.switch_to.default_content()
            logger.info("[appleid-login] state=success stage=%s confirmed=%s", stage, reason)
            logger.info(lang_text.login)
            return True

        def fail(state, detail=""):
            # Navigation can complete just after a control/state wait expires.
            # Recheck before reporting a failure or archiving a successful page.
            if state in ("timeout", "loading"):
                logger.info("[appleid-login] 最终复查管理页 stage=%s trigger=%s timeout=8s", stage, state)
                if confirm_appleid_management_page():
                    return logged_in("final-management-recheck")
            self.appleid_login_state = state
            if state == "rejected" and not answered:
                if any(text in detail.lower() for text in ("check the account information", "incorrect apple id or password", "account or password was incorrect", "账号或密码", "帐号或密码")):
                    self.appleid_login_state = "credentials_rejected"
            messages = {
                "rejected": "Apple 登录被拒绝，请检查账号信息或稍后重试",
                "timeout": "Apple 登录状态确认超时，请稍后重试并查看错误归档",
                "challenge": "Apple 登录需要额外验证，暂未完成登录",
                "answer": lang_text.answerNotMatch,
                "loading": lang_text.loginLoadFail,
            }
            message = messages.get(state, lang_text.LoginFail)
            logger.error("[appleid-login] state=%s stage=%s %s detail=%s", state, stage, message, redact_response_text(detail)[:500])
            api.update_message(self.username, message)
            notification(message)
            # Archive while still in the relevant frame, where the visible error occurred.
            record_error()
            try:
                driver.switch_to.default_content()
            except WebDriverException:
                pass
            return False

        try:
            driver.get("https://appleid.apple.com/sign-in")
            try:
                driver.switch_to.alert.accept()
            except WebDriverException:
                pass
            account_input = WebDriverWait(driver, 30).until(lambda _: find_appleid_login_field("account_name_text_field"))
            account_input.clear()
            account_input.send_keys(self.username)
            submit_appleid_login_field(account_input)
            logger.info("[appleid-login] 账号已提交，等待密码输入框（不记录账号内容）")
            stage = "password-input"
            password_input = WebDriverWait(driver, 20).until(lambda _: find_appleid_login_field("password_text_field"))
            password_input.clear()
            password_input.send_keys(self.password)
            submit_appleid_login_field(password_input)
            logger.info("[appleid-login] 密码已提交，等待验证状态（不记录密码）")
            stage = "login-response"

            answered = False
            repair_attempted = False
            for _ in range(4):
                result = WebDriverWait(driver, 25).until(lambda _: read_appleid_login_state())
                state = result["state"]
                self.appleid_login_state = state
                logger.info("[appleid-login] state=%s", state)
                if state == "rejected":
                    return fail("rejected", result.get("message", ""))
                if state == "success":
                    return logged_in("management-page")
                if state == "security_questions":
                    stage = "security-questions"
                    if answered:
                        return fail("answer", "Security questions remain after submission")
                    # Checking the password alone retains the original behavior: valid credentials
                    # reaching security questions suffice; device management still completes them.
                    if not config.enable_delete_devices:
                        self.appleid_login_state = "credentials_accepted"
                        logger.info("[appleid-login] credentials_accepted; security questions required for full login")
                        driver.switch_to.default_content()
                        return True
                    answers = [self.get_answer(question) for question in result["questions"]]
                    if len(answers) != 2 or any(not answer for answer in answers):
                        return fail("answer", "No configured answer matches the visible security questions")
                    inputs = [element for element in driver.find_elements(By.CSS_SELECTOR, "input:not([type='hidden'])")
                              if element.is_displayed() and element.is_enabled() and element.get_attribute("id") not in ("account_name_text_field", "password_text_field")
                              and (element.get_attribute("type") or "text").lower() in ("text", "password", "search", "tel")]
                    if len(inputs) != 2:
                        return fail("answer", "Could not identify exactly two security answer inputs")
                    for element, answer in zip(inputs, answers):
                        element.clear()
                        element.send_keys(answer)
                    submit_appleid_login_field(inputs[-1])
                    answered = True
                    WebDriverWait(driver, 20).until(lambda _: read_appleid_login_state(ignore_questions=True))
                    continue
                if state == "repair" and not repair_attempted:
                    repair_attempted = True
                    stage = "optional-enrollment"
                    dismiss_appleid_enrollment()
                    if confirm_appleid_management_page():
                        return logged_in("enrollment-completed")
                    result = WebDriverWait(driver, 10).until(lambda _: read_appleid_login_state(ignore_repair=True))
                    if result["state"] == "success":
                        return logged_in("enrollment-transition")
                    continue
                return fail("challenge")
            return fail("timeout")
        except TimeoutException:
            return fail("timeout")
        except WebDriverException as error:
            return fail("loading", type(error).__name__)

    @apple_operation
    def delete_devices(self):
        # 需要先登录，不能直接执行
        logger.info(lang_text.startRemoving)
        # 删除设备
        driver.get("https://appleid.apple.com/account/manage/section/devices")
        try:
            WebDriverWait(driver, 20).until_not(EC.presence_of_element_located((By.ID, "loading")))
        except BaseException:
            logger.error(lang_text.failOnLoadingPage)
            api.update_message(self.username, lang_text.failOnLoadingPage)
            notification(lang_text.failOnLoadingPage)
            record_error()
            return False
        time.sleep(2)
        try:
            devices = driver.find_elements(By.CLASS_NAME, "button-expand")
        except BaseException:
            logger.info(lang_text.noRemoveRequired)
        else:
            logger.info(lang_text.totalDevices(len(devices)))
            for i in range(len(devices)):
                devices[i].click()
                WebDriverWait(driver, 10).until(
                    EC.presence_of_element_located((By.CLASS_NAME, "button-secondary"))).click()
                WebDriverWait(driver, 10).until(EC.presence_of_element_located(
                    (By.XPATH, "/html/body/aside[2]/div/div[2]/fieldset/div/div/button[2]"))).click()
                WebDriverWait(driver, 10).until_not(
                    EC.presence_of_element_located((By.CLASS_NAME, "button-bar-working")))
                if i != len(devices) - 1:
                    time.sleep(2)
                    devices[i + 1].click()
            logger.info(lang_text.finishRemoving)
        return True

    @apple_operation
    def process_dob(self):
        try:
            WebDriverWait(driver, 5).until(EC.presence_of_element_located((By.CLASS_NAME, "date-input")))
            input_box = driver.find_element(By.CLASS_NAME, "date-input")
            time.sleep(3)
            for char in self.dob:
                input_box.send_keys(char)
                time.sleep(0.1)
            input_box.send_keys(Keys.ENTER)
        except BaseException:
            return False
        else:
            try:
                msg = WebDriverWait(driver, 3).until(
                    EC.presence_of_element_located((By.CLASS_NAME, "form-message"))).get_attribute("innerHTML")
            except BaseException:
                return True
            else:
                logger.error(f"{lang_text.WrongSecurityAnswer}\n{msg.strip()}")
                api.update_message(self.username, lang_text.WrongSecurityAnswer)
                return False

    @apple_operation
    def process_security_question(self):
        try:
            question_element = WebDriverWait(driver, 5).until(
                EC.presence_of_all_elements_located((By.CLASS_NAME, "question")))
        except BaseException:
            logger.error(lang_text.DOB_Error)
            api.update_message(self.username, lang_text.DOB_Error)
            notification(lang_text.DOB_Error)
            record_error()
            return False
        answer0 = self.get_answer(question_element[0].get_attribute("innerHTML"))
        answer1 = self.get_answer(question_element[1].get_attribute("innerHTML"))
        if answer0 == "" or answer1 == "":
            logger.error(lang_text.answerNotMatch)
            api.update_message(self.username, lang_text.answerNotMatch)
            notification(lang_text.answerNotMatch)
            return False
        answer_inputs = driver.find_elements(By.CLASS_NAME, "generic-input-field")
        for char in answer0:
            answer_inputs[0].send_keys(char)
        time.sleep(1)
        for char in answer1:
            answer_inputs[1].send_keys(char)
        time.sleep(1)
        answer_inputs[1].send_keys(Keys.ENTER)
        try:
            msg = WebDriverWait(driver, 5).until(
                EC.presence_of_element_located((By.CLASS_NAME, "form-message"))).get_attribute("innerHTML").strip()
        except BaseException:
            return True
        else:
            logger.error(f"{lang_text.failOnAnswer}\n{msg}")
            api.update_message(self.username, lang_text.failOnAnswer)
            record_error()
            return False

    @apple_operation
    def process_password(self):
        try:
            pwd_input_box = WebDriverWait(driver, 5).until(
                EC.presence_of_all_elements_located((By.CLASS_NAME, "form-textbox-input")))
        except BaseException:
            logger.error(lang_text.passwordNotFound)
            api.update_message(self.username, lang_text.passwordNotFound)
            notification(lang_text.passwordNotFound)
            record_error()
            return False
        new_password = self.generate_password()
        for item in pwd_input_box:
            item.send_keys(new_password)
        time.sleep(1)
        pwd_input_box[-1].send_keys(Keys.ENTER)
        time.sleep(3)
        try:
            driver.find_element(By.XPATH,
                                "/html/body/div[4]/div/div/div[1]/idms-step/div/div/div/div[3]/idms-toolbar/div/div/div/button[1]").click()
        except BaseException:
            pass
        try:
            msg = WebDriverWait(driver, 3).until(
                EC.presence_of_element_located((By.CLASS_NAME, "error-content"))).get_attribute("innerHTML")
        except BaseException:
            pass
        else:
            logger.error(f"{lang_text.rejectedByApple}: {msg.strip()}")
            api.update_message(self.username, lang_text.rejectedByApple)
            api.report_proxy_error(config.proxy_id)
            notification(lang_text.rejectedByApple)
            record_error()
            return False
        self.password = new_password
        logger.info("%s（密码已隐藏）", lang_text.passwordUpdated)
        return True

    @apple_operation
    def change_password(self):
        if not self.login():
            return False
        logger.info(lang_text.startChangePassword)
        try:
            driver.find_element(By.XPATH,
                                "//*[@id=\"content\"]/iforgot-v2/app-container/div/iforgot-body/sa/idms-flow/div/main/div/recovery-options/div[2]/div/div[1]/label/span").click()
            time.sleep(3)
            driver.find_element(By.ID, "action").click()
        except BaseException as e:
            print(e)
            logger.error(lang_text.failOnChangePassword)
            api.update_message(self.username, lang_text.failOnChangePassword)
            notification(lang_text.failOnChangePassword)
            return False
        try:
            WebDriverWait(driver, 5).until(EC.presence_of_element_located((By.CLASS_NAME, "date-input")))
        except BaseException:
            pass
        else:
            if not self.process_dob():
                return False
        try:
            WebDriverWait(driver, 5).until(EC.presence_of_element_located((By.XPATH,
                                                                           "//*[@id=\"content\"]/iforgot-v2/app-container/div/iforgot-body/sa/idms-flow/div/main/div/authentication-method/div[2]/div[2]/label/span"))).click()
            time.sleep(3)
            driver.find_element(By.ID, "action").click()
        except BaseException as e:
            logger.error(e)
            logger.error(lang_text.failToUseSecurityQuestion)
            notification(lang_text.failToUseSecurityQuestion)
            record_error()
            return False
        self.process_dob()
        if self.process_security_question():
            if self.process_password():
                return True
        return False


def notification(content):
    proxy_url = config.requests_proxy or config.proxy
    proxies = {
        'http': proxy_url,
        'https': proxy_url,
    } if proxy_url else None

    content = f"【{config.username}】{content}"

    if config.tg_bot_token != "" and config.tg_chat_id != "":
        try:
            post(
                f"https://api.telegram.org/bot{config.tg_bot_token}/sendMessage",
                data={"chat_id": config.tg_chat_id, "text": content},
                proxies=proxies
            )
        except BaseException as e:
            logger.error(f"{lang_text.TGFail}\nError: {e}")
            logger.error(lang_text.cnTG)
    if config.wx_pusher_id != "":
        try:
            post("http://www.pushplus.plus/send", data={"token": config.wx_pusher_id, "content": content},
                 proxies=proxies)
        except BaseException as e:
            logger.error(f"{lang_text.WXFail}\nError: {e}")


ocr = ddddocr.DdddOcr(show_ad=False)


def setup_driver():
    global driver
    started = time.monotonic()
    mode = "local" if config.webdriver == "local" else "remote"
    host = "local" if mode == "local" else urlsplit(config.webdriver).hostname
    logger.info("[webdriver-start] mode=%s host=%s proxy_id=%s", mode, host, getattr(config, "proxy_id", "-"))
    options = webdriver.ChromeOptions()
    options.set_capability("goog:loggingPrefs", {"performance": "ALL"})
    options.add_argument("--no-sandbox")
    options.add_argument("--disable-gpu")
    options.add_argument("--disable-dev-shm-usage")
    options.add_argument("--ignore-certificate-errors")
    options.add_argument("--disable-extensions")
    options.add_argument("start-maximized")
    options.add_argument("window-size=1920,1080")
    # Adding argument to disable the AutomationControlled flag
    options.add_argument("--disable-blink-features=AutomationControlled")
    # Exclude the collection of enable-automation switches
    options.add_experimental_option("excludeSwitches", ["enable-automation"])
    # Turn-off userAutomationExtension
    options.add_experimental_option("useAutomationExtension", False)
    if config.headless:
        options.add_argument("--headless=new")
    if config.browser_proxy != "":
        options.add_argument(f"--proxy-server={config.browser_proxy}")
    try:
        if config.webdriver != "local":
            driver = webdriver.Remote(command_executor=config.webdriver, options=options)
        else:
            driver = webdriver.Chrome(options=options)
        # Read the running browser's version and platform so UA matches Client Hints and navigator.platform.
        chrome_version = str(driver.capabilities.get("browserVersion") or driver.capabilities.get("version") or "")
        if not re.fullmatch(r"\d+(?:\.\d+){1,3}", chrome_version):
            raise ValueError("WebDriver did not report a valid Chrome version")
        platform_name = str(driver.capabilities.get("platformName") or "linux").lower()
        if "win" in platform_name:
            user_agent = f"Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/{chrome_version} Safari/537.36"
            ua_platform = "Win32"
        elif "mac" in platform_name or "darwin" in platform_name:
            user_agent = f"Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/{chrome_version} Safari/537.36"
            ua_platform = "MacIntel"
        else:
            user_agent = f"Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/{chrome_version} Safari/537.36"
            ua_platform = "Linux x86_64"
        command = "Network.setUserAgentOverride"
        parameters = {"userAgent": user_agent, "platform": ua_platform}
        cdp = getattr(driver, "execute_cdp_cmd", None)
        if callable(cdp):
            cdp(command, parameters)
        else:
            driver.command_executor.add_command("executeCdpCommand", "POST", "/session/$sessionId/goog/cdp/execute")
            driver.execute("executeCdpCommand", {"cmd": command, "params": parameters})
        guard_apple_driver(driver)
        # Changing the property of the navigator value for webdriver to undefined
        driver.execute_script("Object.defineProperty(navigator, 'webdriver', {get: () => undefined})")
    except BaseException as e:
        logger.error(lang_text.failOnCallingWD)
        logger.error(e)
        return False
    else:
        driver.set_page_load_timeout(30)
        logger.info("[webdriver-ready] mode=%s elapsed=%.2fs", mode, time.monotonic() - started)
        return True


def create_artifact_directory(category="error"):
    root = os.path.abspath(os.environ.get("APPLEAUTO_ERROR_DIR") or "errors")
    if category == "diagnostics":
        root = os.path.join(root, "diagnostics")
    os.makedirs(root, mode=0o700, exist_ok=True)
    task = re.sub(r"[^A-Za-z0-9_.-]", "_", str(args.taskid or "unknown"))[:40]
    run = re.sub(r"[^A-Za-z0-9_.-]", "_", str(LOG_CONTEXT["run_id"]))[:40]
    prefix = "%s_task-%s_run-%s_" % (time.strftime("%Y%m%d-%H%M%S"), task, run)
    return tempfile.mkdtemp(prefix=prefix, dir=root)


def redact_response_text(value):
    text = str(value)
    for obj in (globals().get("config"), globals().get("id")):
        username = getattr(obj, "username", None)
        if isinstance(username, str) and username:
            text = text.replace(username, "[REDACTED_ACCOUNT]")
    text = unescape(unescape(text))
    text = redact_log_message(text)
    sensitive = r"(?:api[_-]?key|password|passwd|secret|token|access[_-]?token|refresh[_-]?token|session[_-]?id|captcha[_-]?(?:id|key|answer|token)|challenge[_-]?(?:id|key|token)|scnt|nonce|signature|authorization|cookie|set-cookie)"
    text = re.sub(r'''(?im)(\b(?:authorization|proxy-authorization|cookie|set-cookie)\s*:\s*)[^\r\n]*''', r"\1[REDACTED]", text)
    text = re.sub(r'''(?i)(\b'''+sensitive+r'''\b["']?\s*[:=]\s*)(?:"[^"]*(?:"|$)|'[^']*(?:'|$)|[^\s,;}<]+)''', r"\1[REDACTED]", text)
    text = re.sub(r'''(?i)\b(https?|socks5h?)://([^\s<>"']+)''',
                  lambda match: match.group(1) + "://" + (urlsplit(match.group(0)).hostname or "[host]") + "/[URL_DETAILS_REDACTED]", text)
    text = re.sub(r"[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}", "[REDACTED_EMAIL]", text)
    text = re.sub(r"[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}", "[REDACTED_TOKEN]", text)
    return re.sub(r"[A-Za-z0-9+/=_-]{80,}", "[REDACTED_LONG_VALUE]", text)


def sanitize_response_json(value, depth=0):
    if depth > 6:
        return "[DEPTH_LIMIT]"
    if isinstance(value, dict):
        result = {}
        for key, item in list(value.items())[:40]:
            normalized = re.sub(r"[^a-z0-9]", "", str(key).lower())
            sensitive = normalized in {"id", "key", "auth", "answer", "solution", "email", "username", "accountname", "appleid", "apikey", "sid", "dsid", "altdsid", "csrf", "xsrf", "state", "jwt", "jwe"} or re.search(
                r"password|passwd|secret|token|session|cookie|authorization|credential|nonce|scnt|signature|(?:api|access|auth|client|private|shared|signing)key|authheader|(?:captcha|challenge)(?:id|key|answer|solution|image)", normalized)
            safe_key = redact_response_text(str(key))[:100]
            if normalized in {"captcha", "challenge", "payload", "image"} and not isinstance(item, (dict, list)):
                sensitive = True
            result[safe_key] = "[REDACTED]" if sensitive else sanitize_response_json(item, depth + 1)
        if len(value) > 40:
            result["_fields_omitted"] = len(value) - 40
        return result
    if isinstance(value, list):
        result = [sanitize_response_json(item, depth + 1) for item in value[:20]]
        if len(value) > 20:
            result.append("[ITEMS_OMITTED]")
        return result
    if isinstance(value, str):
        safe = redact_response_text(value)
        return safe[:2048] + ("[STRING_TRUNCATED]" if len(safe) > 2048 else "")
    return value


def scan_appleid_documents(callback):
    """Inspect the top document and up to two authentication iframe levels."""
    results = []

    def visit(path):
        if len(results) >= 12:
            return
        try:
            value = callback()
            results.append((path, value))
            if len(path) < 2:
                frames = driver.find_elements(By.CSS_SELECTOR, "iframe")
                for index, frame in enumerate(frames[:6]):
                    try:
                        if not frame.is_displayed():
                            continue
                        driver.switch_to.frame(frame)
                        visit(path + [index])
                    except WebDriverException:
                        pass
                    finally:
                        select_appleid_frame(path)
        except WebDriverException:
            pass

    driver.switch_to.default_content()
    try:
        visit([])
    finally:
        driver.switch_to.default_content()
    return results


def select_appleid_frame(path):
    driver.switch_to.default_content()
    for index in path:
        frames = driver.find_elements(By.CSS_SELECTOR, "iframe")
        if index >= len(frames):
            raise StaleElementReferenceException("Authentication frame was replaced")
        driver.switch_to.frame(frames[index])


def submit_appleid_login_field(element):
    # Input validation updates the button asynchronously. Never send Enter while
    # a recognizable Continue control is still disabled.
    seen = {"button": False}

    def ready(_):
        labelled, legacy = [], []
        for button in driver.find_elements(By.CSS_SELECTOR, "button, input[type='submit']"):
            if not button.is_displayed():
                continue
            label = (button.text or button.get_attribute("aria-label") or button.get_attribute("value") or "").strip().lower()
            button_id = button.get_attribute("id") or ""
            if label in ("continue", "sign in", "sign-in", "继续", "繼續", "登录", "登入", "tiếp tục", "đăng nhập"):
                seen["button"] = True
                if button.is_enabled():
                    labelled.append(button)
            elif button_id in ("sign-in", "sign-in-button"):
                seen["button"] = True
                if button.is_enabled():
                    legacy.append(button)
        choices = labelled or legacy
        return choices[0] if len(choices) == 1 else False

    try:
        WebDriverWait(driver, 10, ignored_exceptions=(StaleElementReferenceException,)).until(ready).click()
    except TimeoutException:
        if seen["button"]:
            raise
        element.send_keys(Keys.ENTER)


def dismiss_appleid_enrollment():
    """Dismiss optional enrollment only; never start or disable actual 2FA."""
    options = [element for element in driver.find_elements(By.ID, "other-options-button")
               if element.is_displayed() and element.is_enabled()]
    if options:
        options[0].click()
    else:
        WebDriverWait(driver, 5).until(EC.element_to_be_clickable((By.CSS_SELECTOR,
            "hsa2-enrollment-flow idms-toolbar button:nth-child(2)"))).click()

    def decline(_):
        # New Apple enrollment can finish immediately after Other Options.
        # Do not wait for a second button after the management page has loaded.
        state = read_appleid_login_state(ignore_repair=True)
        if state and state["state"] in ("success", "rejected", "challenge", "security_questions"):
            return {"completed": True}
        def button():
            for element in driver.find_elements(By.CSS_SELECTOR, "button, a"):
                if not element.is_displayed() or not element.is_enabled():
                    continue
                label = (element.text or element.get_attribute("aria-label") or "").strip().lower()
                if label in ("don't upgrade", "do not upgrade", "not now", "later", "不升级", "不要升级", "暂不升级", "稍后", "稍后再说", "以后") or "nav-cancel" in (element.get_attribute("class") or "").split():
                    return element
            return None
        for path, element in scan_appleid_documents(button):
            if element is not None:
                select_appleid_frame(path)
                return element
        return False
    result = WebDriverWait(driver, 10, ignored_exceptions=(StaleElementReferenceException,)).until(decline)
    if not isinstance(result, dict):
        result.click()


def find_appleid_login_field(field_id):
    def field():
        for element in driver.find_elements(By.ID, field_id):
            if element.is_displayed() and element.is_enabled():
                return element
        return None
    for path, element in scan_appleid_documents(field):
        if element is not None:
            try:
                select_appleid_frame(path)
                return element
            except WebDriverException:
                return False
    return False


def read_appleid_login_state(ignore_questions=False, ignore_repair=False):
    # Read visible DOM text only: never collect input values, HTML, tokens or scripts.
    script = r"""
        const visible = e => !!e && e.getClientRects().length > 0 &&
            getComputedStyle(e).visibility !== 'hidden' && getComputedStyle(e).display !== 'none' &&
            !e.closest('[aria-hidden="true"], .sr-only');
        const all = selector => Array.from(document.querySelectorAll(selector)).filter(visible);
        const text = e => (e.innerText || '').trim();
        const errors = all('#errMsg, .signin-content__footer__error .form-message, .idms-error .form-message, .has-errors .form-message, .form-message-wrapper.std-error .form-message');
        const error = errors.map(text).find(Boolean);
        const fields = all('input:not([type="hidden"])').filter(e =>
            !e.disabled && !['account_name_text_field','password_text_field'].includes(e.id) && ['text','password','search','tel'].includes(e.type));
        const questionNodes = all('.question, .security-question, .sa-sk7__question').filter(e =>
            !e.querySelector('.question, .security-question, .sa-sk7__question') && !e.querySelector('input'));
        const labelledQuestions = fields.map(e => {
            const descriptions = (e.getAttribute('aria-describedby') || '').split(/\s+/).map(id => document.getElementById(id)).filter(visible)
                .filter(node => /^question[-_]/i.test(node.id) || node.matches('.question, .security-question, .sa-sk7__question')).map(text).filter(Boolean);
            const labels = Array.from(e.labels || []).filter(visible).map(text).filter(Boolean);
            const aria = (e.getAttribute('aria-labelledby') || '').split(/\s+/).map(id => document.getElementById(id)).filter(visible).map(text).filter(Boolean);
            return descriptions.join(' ') || labels.join(' ') || aria.join(' ');
        });
        const questions = labelledQuestions.length === 2 && labelledQuestions.every(Boolean) ? labelledQuestions :
            Array.from(new Set(questionNodes.map(text).filter(Boolean)));
        const repair = all('hsa2-enrollment-flow').length > 0 ||
            (all('#other-options-button').length > 0 && all('#continue-button').length > 0);
        const challenge = all('#phoneNumber, #char0, .verification-code, .two-factor').length > 0;
        const loginForm = all('#account_name_text_field, #password_text_field').length > 0;
        const managementLinks = all('a[href*="/account/manage/section/"]');
        const signout = all('a[href*="signout"], a[href*="sign-out"], a[href*="logout"], #sign-out, #signout').length > 0 ||
            all('button, a').some(e => /^(sign out|log out|退出登录|登出)$/i.test(
                (e.getAttribute('aria-label') || e.getAttribute('title') || text(e)).replace(/\s+/g,' ').trim()));
        return {error: error || '', questions: fields.length === 2 && questions.length === 2 ? questions : [],
                repair, challenge, loginForm, authenticated: signout || new Set(managementLinks.map(e => e.href)).size >= 2};
    """
    results = scan_appleid_documents(lambda: driver.execute_script(script))
    candidates = []
    has_login_form = False
    for path, snapshot in results:
        if not isinstance(snapshot, dict):
            continue
        has_login_form = has_login_form or snapshot.get("loginForm", False)
        if snapshot.get("error"):
            try:
                select_appleid_frame(path)
                return {"state": "rejected", "message": snapshot["error"]}
            except WebDriverException:
                return False
        if snapshot.get("questions"):
            candidates.append((path, {"state": "security_questions", "questions": snapshot["questions"]}))
        elif snapshot.get("repair"):
            candidates.append((path, {"state": "repair"}))
        elif snapshot.get("challenge"):
            candidates.append((path, {"state": "challenge"}))
        elif snapshot.get("authenticated"):
            url = urlsplit(driver.current_url)
            if url.hostname in ("appleid.apple.com", "account.apple.com") and url.path.startswith("/account/manage"):
                candidates.append((path, {"state": "success"}))
    candidates.sort(key=lambda item: item[1]["state"] == "success")
    for path, result in candidates:
        state = result["state"]
        if state == "success" and has_login_form:
            continue
        if (state == "security_questions" and ignore_questions) or (state == "repair" and ignore_repair):
            continue
        try:
            select_appleid_frame(path)
            return result
        except WebDriverException:
            return False
    return False


def confirm_appleid_management_page(timeout=8):
    """Bounded, read-only final check; use the same strict authenticated-page rules."""
    def settled(_):
        state = read_appleid_login_state()
        # An explicit error or mandatory challenge must never become success.
        if state and state["state"] in ("success", "rejected", "challenge"):
            return state
        return False

    try:
        state = WebDriverWait(driver, timeout, ignored_exceptions=(StaleElementReferenceException,)).until(settled)
        return state["state"] == "success"
    except WebDriverException:
        return False


def request_failure_message():
    messages = {
        "zh_cn": "Apple 请求失败，请稍后重试并查看错误诊断；当前响应无法确认是否为 IP 限制",
        "en_us": "Apple request failed. Try again later and check diagnostics; the response does not confirm an IP restriction.",
        "vi_vn": "Yêu cầu Apple thất bại. Vui lòng thử lại sau và xem chẩn đoán; phản hồi chưa xác nhận IP bị hạn chế.",
    }
    return messages.get(args.lang or "zh_cn", messages["en_us"])


def capture_509_response(response, request_id, extra_headers=None):
    # Shared bounded, sanitized capture for HTTP 503 and 509.
    allowed_headers = {"content-type", "content-length", "server", "date", "retry-after", "cache-control", "expires",
                       "age", "via", "x-cache", "x-cache-hits", "cf-ray", "x-request-id", "x-apple-request-uuid", "x-apple-i-request-id"}
    headers = {}
    for source in (response.get("headers", {}), extra_headers or {}):
        if isinstance(source, dict):
            for key, value in source.items():
                name = str(key).lower()
                if name in allowed_headers:
                    headers[name] = redact_response_text(value)[:512]
    result = {"response_headers": headers}
    if not request_id:
        result["response_body"] = {"capture_error": "MissingRequestId"}
        return result
    try:
        params = {"requestId": request_id}
        getter = getattr(driver, "execute_cdp_cmd", None)
        body = getter("Network.getResponseBody", params) if callable(getter) else driver.execute(
            "executeCdpCommand", {"cmd": "Network.getResponseBody", "params": params}).get("value")
        raw = body.get("body")
        if not isinstance(raw, str):
            raise TypeError("Invalid response body")
        mime = str(headers.get("content-type") or response.get("mimeType") or "").lower()
        if mime and not (mime.startswith(("text/plain", "text/html")) or "json" in mime or "html" in mime):
            result["response_body"] = {"capture_error": "NonTextResponse"}
            return result
        source_truncated = False
        if body.get("base64Encoded"):
            source_truncated = len(raw) > 87380
            raw = base64.b64decode(raw[:87380]).decode("utf-8", errors="replace")
        source_truncated = source_truncated or len(raw) > 65536
        text = raw[:65536]
        if not text.strip():
            content = ""
            body_format = "text"
        elif text.lstrip().startswith("<"):
            # Error text is useful; embedded scripts, forms and comments can contain session secrets.
            text = re.sub(r"<!--.*?(?:-->|\Z)", " ", text, flags=re.S)
            text = re.sub(r"<(script|style|textarea)\b[^>]*>.*?(?:</\1\s*>|\Z)", " ", text, flags=re.I | re.S)
            text = re.sub(r"<(token|secret|scnt|nonce|password|session[_-]?id)\b[^>]*>.*?(?:</\1\s*>|\Z)", " [REDACTED] ", text, flags=re.I | re.S)
            text = re.sub(r"<[^>]*>", " ", text)
            content = redact_response_text(" ".join(text.split()))
            body_format = "html-text"
        elif "json" in mime or text.lstrip().startswith(("{", "[")):
            if source_truncated:
                result["response_body"] = {"capture_error": "JsonTooLarge", "truncated": True}
                return result
            content = dumps(sanitize_response_json(loads(text)), ensure_ascii=False)
            source_truncated = any(marker in content for marker in ("[STRING_TRUNCATED]", "[DEPTH_LIMIT]", "[ITEMS_OMITTED]", '"_fields_omitted"'))
            body_format = "json"
        else:
            content = redact_response_text(text)
            body_format = "text"
        encoded = content.encode("utf-8")
        excerpt = encoded[:8192].decode("utf-8", errors="ignore")
        result["response_body"] = {"format": body_format, "content": excerpt, "limit_bytes": 8192,
                                   "captured_bytes": len(excerpt.encode("utf-8")), "truncated": source_truncated or len(encoded) > 8192}
    except Exception as e:
        result["response_body"] = {"capture_error": type(e).__name__}
    return result


def read_performance_logs():
    # New Selenium releases expose get_log on Chromium drivers, but not generic Remote.
    getter = getattr(driver, "get_log", None)
    if callable(getter):
        entries = getter("performance")
    else:
        entries = driver.execute("getLog", {"type": "performance"}).get("value")
    if not isinstance(entries, list):
        raise TypeError("Unexpected WebDriver performance log response")
    return entries


def record_captcha_diagnostics(stage, level="error", directory=None):
    # Only HTTP 503/509 include sanitized text and allowlisted response headers.
    result = {"stage": stage, "requests": [], "task_id": args.taskid,
              "run_id": LOG_CONTEXT["run_id"], "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
    diagnostic_step = "dom"
    try:
        result["image_count"] = len(driver.find_elements(By.CSS_SELECTOR, "iforgot-captcha img"))
        result["loading"] = bool(driver.find_elements(By.CSS_SELECTOR, "iforgot-captcha .loading"))
        request_ids = {}
        paths = {"/captcha", "/password/verify/appleid"}
        diagnostic_step = "performance-log"
        try:
            entries = read_performance_logs()
        except Exception as e:
            result["network_log_error"] = {"type": type(e).__name__, "attribute": getattr(e, "name", None)}
            logger.warning("[network] 性能日志读取失败，继续保存 DOM 诊断 type=%s attribute=%s", type(e).__name__, getattr(e, "name", "-"))
            entries = []
        entries = LOG_CONTEXT.pop("pending_performance_logs", []) + entries
        scanner = globals().get("scan_apple_503")
        if callable(scanner):
            scanner(entries)
        messages = []
        extra_headers = {}
        for entry in entries:
            try:
                message = loads(entry["message"])["message"]
            except (ValueError, KeyError, TypeError):
                continue
            messages.append(message)
            if message.get("method") == "Network.responseReceivedExtraInfo":
                extra = message.get("params", {})
                extra_headers[extra.get("requestId")] = extra.get("headers", {})
        for message in messages:
            params = message.get("params", {})
            if message["method"] == "Network.requestWillBeSent":
                url = urlsplit(params.get("request", {}).get("url", ""))
                if url.hostname == "iforgot.apple.com" and url.path.rstrip("/") in paths:
                    request_ids[params["requestId"]] = {"path": url.path.rstrip("/"), "timestamp": params.get("timestamp")}
            elif message["method"] == "Network.responseReceived":
                response = params.get("response", {})
                url = urlsplit(response.get("url", ""))
                if url.hostname == "iforgot.apple.com" and url.path.rstrip("/") in paths:
                    request = {"path": url.path.rstrip("/"), "status": response.get("status"), "resource_type": params.get("type")}
                    start = request_ids.get(params.get("requestId"), {}).get("timestamp")
                    end = params.get("timestamp")
                    if isinstance(start, (int, float)) and isinstance(end, (int, float)) and end >= start:
                        request["duration_ms"] = round((end - start) * 1000)
                    if response.get("status") in (503, 509):
                        latched = LOG_CONTEXT.get("apple_503") or {}
                        if response.get("status") == 503 and latched.get("request_id") == params.get("requestId"):
                            request.update({key: latched[key] for key in ("response_headers", "response_body") if key in latched})
                        else:
                            request.update(capture_509_response(response, params.get("requestId"), extra_headers.get(params.get("requestId"))))
                    elif request["path"] == "/password/verify/appleid" and isinstance(response.get("status"), (int, float)) and response["status"] >= 400 and params.get("requestId"):
                        try:
                            body = driver.execute_cdp_cmd("Network.getResponseBody", {"requestId": params["requestId"]})
                            payload = loads(body["body"]) if not body.get("base64Encoded") else {}
                            codes = set()
                            for key in ("serviceErrors", "errors"):
                                errors = payload.get(key, []) if isinstance(payload, dict) else []
                                if isinstance(errors, list):
                                    for error in errors:
                                        code = error.get("code") if isinstance(error, dict) else None
                                        if isinstance(code, str) and re.fullmatch(r"[A-Za-z][A-Za-z0-9_.-]{0,99}", code):
                                            codes.add(code)
                            if codes:
                                request["error_codes"] = sorted(codes)[:10]
                        except Exception:
                            pass  # Response bodies may have expired; retain the status code.
                    result["requests"].append(request)
            elif message["method"] == "Network.loadingFailed" and params.get("requestId") in request_ids:
                result["requests"].append({"path": request_ids[params["requestId"]]["path"],
                                           "network_error": redact_log_message(params.get("errorText") or "")[:200]})
        result["requests"] = result["requests"][-20:]
        log_method = logger.info if level == "info" else logger.error
        log_result = dict(result)
        log_result["requests"] = [{key: value for key, value in request.items() if key != "response_body"} for request in result["requests"]]
        log_method("[network] %s", dumps(log_result, ensure_ascii=False))
        diagnostic_step = "save-file"
        directory = directory or create_artifact_directory("diagnostics")
        path = os.path.join(directory, "captcha_diagnostics.json")
        with open(path, "x", encoding="utf-8") as handle:
            handle.write(dumps(result, ensure_ascii=False, indent=2))
        LOG_CONTEXT["last_diagnostic"] = {"run_id": LOG_CONTEXT["run_id"], "path": path}
        logger.info("[diagnostic-file] 已保存独立诊断 file=%s", path)
        return path
    except Exception as e:
        logger.warning("CAPTCHA diagnostics unavailable: step=%s type=%s attribute=%s", diagnostic_step, type(e).__name__, getattr(e, "name", "-"))


def record_error():
    detail = LOG_CONTEXT.get("apple_503")
    if detail and detail.get("response_body", {}).get("capture_error") and not detail.get("body_capture_retried"):
        # A response body may not yet be available when its status first arrives.
        # Retry CDP capture once at archive time; this sends no new HTTP request to Apple.
        detail["body_capture_retried"] = True
        captured = capture_509_response({"headers": detail.get("response_headers", {})}, detail.get("request_id"))
        if not captured.get("response_body", {}).get("capture_error"):
            detail.update(captured)
    try:
        directory = create_artifact_directory()
    except Exception as e:
        logger.error("[error-files] 无法创建错误归档 directory type=%s", type(e).__name__)
        return None
    saved = []
    failed = []
    try:
        with open(os.path.join(directory, "error.html"), "x", encoding="utf-8") as handle:
            handle.write(driver.page_source)
        saved.append("error.html")
    except Exception as e:
        failed.append({"file": "error.html", "error": type(e).__name__})
    try:
        if not driver.save_screenshot(os.path.join(directory, "error.png")):
            raise OSError("WebDriver did not save the screenshot")
        saved.append("error.png")
    except Exception as e:
        failed.append({"file": "error.png", "error": type(e).__name__})
    previous = LOG_CONTEXT.get("last_diagnostic", {})
    if previous.get("run_id") == LOG_CONTEXT["run_id"] and os.path.isfile(previous.get("path", "")):
        try:
            with open(previous["path"], "r", encoding="utf-8") as source:
                previous_data = source.read()
            with open(os.path.join(directory, "previous_diagnostics.json"), "x", encoding="utf-8") as handle:
                handle.write(previous_data)
            saved.append("previous_diagnostics.json")
        except Exception as e:
            failed.append({"file": "previous_diagnostics.json", "error": type(e).__name__})
    if record_captcha_diagnostics("error-capture", directory=directory):
        saved.append("captcha_diagnostics.json")
    else:
        failed.append({"file": "captcha_diagnostics.json", "error": "DiagnosticsUnavailable"})
    context = {"task_id": args.taskid, "run_id": LOG_CONTEXT["run_id"],
               "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "saved": saved, "failed": failed}
    if LOG_CONTEXT.get("apple_503"):
        context["temporary_failure"] = {key: value for key, value in LOG_CONTEXT["apple_503"].items() if key != "request_id"}
        context["account_state"] = "unknown"
        context["cooldown_until"] = LOG_CONTEXT.get("cooldown", {}).get("until")
        context["temporary_report_accepted"] = LOG_CONTEXT.get("temporary_report_accepted", False)
    try:
        with open(os.path.join(directory, "error_context.json"), "x", encoding="utf-8") as handle:
            handle.write(dumps(context, ensure_ascii=False, indent=2))
    except Exception as e:
        logger.warning("[error-files] 无法保存归档索引 type=%s", type(e).__name__)
    logger.error("[error-files] 错误已独立归档 directory=%s saved=%s failed=%s", directory, saved, failed)
    return directory


def get_ip():
    proxies = {"http": config.requests_proxy, "https": config.requests_proxy} if getattr(config, "requests_proxy", "") else None
    headers = {"User-Agent": "curl/8.0"}
    for url in ("https://api.ip.sb/ip", "https://myip.ipip.net/s"):
        try:
            response = get(url, proxies=proxies, headers=headers, timeout=5)
            ip_address = response.text.strip()
            if response.status_code == 200 and ip_address:
                LOG_CONTEXT["exit_ip"] = ip_address
                logger.info(f"IP: {ip_address}")
                return ip_address
        except BaseException:
            continue
    logger.error(lang_text.getIPFail)
    return ""


def detect_appstore_disabled_from_page():
    """Zero-extra-request check for App Store & iTunes account disablement text on the active page."""
    if driver is None:
        return False
    markers = (
        "disabled in the app store and itunes",
        "disabled in the app store",
        "已在 app store 和 itunes 中被禁用",
        "已在 app store 和 itunes 中停用",
        "在 app store 中已被禁用",
        "app store and itunes disabled",
    )
    try:
        body_text = (driver.execute_script("return (document.body && document.body.innerText) || '';") or "").lower()
    except BaseException:
        body_text = ""
    if any(m in body_text for m in markers):
        return True
    try:
        src = (driver.page_source or "").lower()
    except BaseException:
        src = ""
    return any(m in src for m in markers)


def update_account(username, password):
    global api
    ensure_apple_available()
    if config.webhook != "" and password != "":
        try:
            post(config.webhook, data={"username": username, "password": password})
        except BaseException as e:
            logger.error(f"{lang_text.WebhookFail}\nError: {e}")
    if api.update(username, password, True, lang_text.normal):
        logger.info(lang_text.updateSuccess)
        return True
    else:
        logger.error(lang_text.updateFail)
        return False


def job():
    global api, config, id, driver
    LOG_CONTEXT["run_id"] = uuid.uuid4().hex[:10]
    LOG_CONTEXT["exit_ip"] = ""
    LOG_CONTEXT["apple_503"] = None
    LOG_CONTEXT["pending_performance_logs"] = []
    LOG_CONTEXT["apple_request_metadata"] = {}
    LOG_CONTEXT.pop("reporting_503", None)
    driver = None
    started = time.monotonic()
    logger.info("[task-start] 开始任务 version=%s", VERSION)
    schedule.clear()
    api = API(args.api_url, args.api_key)
    config_result = api.get_config(args.taskid)
    if not config_result["status"]:
        logger.info("[task-end] 配置获取失败 elapsed=%.2fs next_run=10min", time.monotonic() - started)
        logger.error(lang_text.getAPIFail)
        schedule.every(10).minutes.do(job)
        logger.info(lang_text.nextRun(10))
        return
    cooldown_scope = build_cooldown_scope(config_result)
    remaining = max(0, load_apple_cooldown(cooldown_scope).get("until", 0) - time.time())
    if remaining > 0:
        minutes = max(1, int((remaining + 59) // 60))
        schedule.every(minutes).minutes.do(job)
        logger.info("[task-end] success=False outcome=cooldown remaining=%ss next_run=%smin；不启动浏览器、不重复上报", int(remaining), minutes)
        return
    config = Config(config_result)
    if (not config.enable) and (not debug):
        logger.info("[task-end] 任务已禁用 elapsed=%.2fs next_run=10min", time.monotonic() - started)
        # 任务已被禁用
        logger.info(lang_text.taskDisabled)
        schedule.every(10).minutes.do(job)
        logger.info(lang_text.nextRun(10))
        return

    id = ID(config.username, config.password, config.dob, config.answer)
    job_success = True
    driver_result = setup_driver()
    logger.info(f"{lang_text.CurrentAccount}{id.username}")
    if not driver_result:
        api.update_message(id.username, lang_text.failOnCallingWD)
        notification(lang_text.failOnCallingWD)
        job_success = False
    try:
        if driver_result:
            get_ip()
        if driver_result and id.login():
            origin_password = id.password
            # 检查账号
            if id.check_2fa():
                logger.info(lang_text.twoStepDetected)
                login_result = id.unlock_2fa()
            elif not (id.check()):
                logger.info(lang_text.accountLocked)
                login_result = id.unlock()
            else:
                login_result = True
            logger.info(lang_text.checkComplete)

            # 若密码发生变化则立即上报以防新密码丢失；未改密时延后到整轮检测完成后统一上报一次，避免同轮重复记录
            reported_normal = False
            if password_changed := (origin_password != id.password):
                update_account(id.username, id.password)
                reported_normal = True
                notification(f"{lang_text.updateSuccess}\n{lang_text.newPassword}{id.password}")

            reset_result = True
            if login_result:
                # 自动重置密码
                if config.enable_auto_update_password:
                    if not password_changed:
                        logger.info(lang_text.startChangePassword)
                        reset_pw_result = id.change_password()
                        if reset_pw_result:
                            update_account(id.username, id.password)
                            reported_normal = True
                            notification(f"{lang_text.updateSuccess}\n{lang_text.newPassword}{id.password}")
                        else:
                            logger.error(lang_text.FailToChangePassword)
                            notification(lang_text.FailToChangePassword)
                            reset_result = False

                # 自动删除设备 / 密码检查 / 重置密保屏蔽
                if reset_result and (config.enable_delete_devices or config.enable_check_password_correct or config.enable_block_security_reset):
                    need_login = False
                    login_result = id.login_appleid()
                    if detect_appstore_disabled_from_page():
                        appstore_msg = "App Store 单禁：账号已在 App Store 和 iTunes 中被禁用"
                        logger.error("[appstore-disabled] %s", appstore_msg)
                        api.update(id.username, "", False, appstore_msg, appstore_disabled=True)
                        notification(appstore_msg)
                        job_success = False
                    # 启用自动重置密码，但密码错误
                    elif not login_result and id.appleid_login_state != "credentials_rejected":
                        # A timeout, challenge or transport failure does not establish a bad password.
                        job_success = False
                    elif config.enable_auto_update_password and not login_result:
                        job_success = False
                        logger.error(lang_text.loginFail)
                        record_error()
                    else:
                        if not login_result and config.enable_check_password_correct:
                            logger.info(lang_text.passwordChanged)
                            reset_pw_result = id.change_password()
                            if reset_pw_result:
                                need_login = True
                                update_account(id.username, id.password)
                                reported_normal = True
                                notification(f"{lang_text.updateSuccess}\n{lang_text.newPassword}{id.password}")
                            else:
                                logger.error(lang_text.FailToChangePassword)
                                notification(lang_text.FailToChangePassword)
                        if config.enable_delete_devices:
                            if need_login:
                                login_result = id.login_appleid()
                            if login_result:
                                id.delete_devices()
                            else:
                                logger.error(lang_text.LoginFail)
                                record_error()
                        if config.enable_block_security_reset:
                            if need_login and not config.enable_delete_devices:
                                login_result = id.login_appleid()
                            if login_result:
                                id.block_security_reset()
                        if not login_result:
                            job_success = False
                if reset_result and job_success and not reported_normal:
                    update_account(id.username, "")
            else:
                # 解锁失败
                logger.error(lang_text.UnlockFail)
                notification(lang_text.UnlockFail)
                job_success = False
        else:
            logger.error(lang_text.missionFailed)
            job_success = False
    except AppleHTTP503:
        job_success = False
    except BaseException:
        job_success = False
        try:
            ensure_apple_available()
        except AppleHTTP503:
            pass
        if not LOG_CONTEXT.get("apple_503"):
            logger.error(lang_text.unknownError)
            logger.exception("[task-error] 任务异常堆栈")
            record_error()
            try:
                api.update_message(id.username, lang_text.unknownError)
                notification(lang_text.unknownError)
            except AppleHTTP503:
                pass
    if LOG_CONTEXT.get("apple_503"):
        job_success = False
        seconds = start_apple_cooldown()
        minutes = max(1, int((seconds + 59) // 60))
        message = "Apple 暂时不可用（HTTP 503），本次检测未完成，账号状态未确认；已停止当前操作，冷却 %s 分钟后再检测" % minutes
        LOG_CONTEXT["reporting_503"] = True
        cooldown_until = int(LOG_CONTEXT.get("cooldown", {}).get("until", 0) or 0)
        try:
            # Keep boolean status for legacy panels while sending optional state/cooldown/proxy metadata for aligned panels.
            accepted = api.update(
                id.username,
                "",
                False,
                message,
                account_state="unknown",
                cooldown_until=cooldown_until,
                proxy_id=config.proxy_id if getattr(config, "proxy_id", -1) > 0 else None,
            )
            LOG_CONTEXT["temporary_report_accepted"] = bool(accepted)
            logger.info("[apple-503] 临时失败上报 accepted=%s；不更新密码、不禁用账号或代理", bool(accepted))
        finally:
            LOG_CONTEXT.pop("reporting_503", None)
        record_error()
        if getattr(config, "notify_on_503", False):
            notification(message)
        else:
            logger.info("[apple-503] 已启用 503 静默模式（ALERT_NOTIFY_ON_503=false），跳过告警推送")
    try:
        driver.quit()
    except BaseException:
        logger.error(lang_text.WDCloseError)
    if getattr(config, "proxy_bridge", None) is not None:
        config.proxy_bridge.stop()
    if config.fail_retry:
        # 如果任务执行失败，5分钟后再次执行
        next_time = config.check_interval if job_success else 5
    else:
        next_time = config.check_interval
    if LOG_CONTEXT.get("apple_503"):
        streak = int(LOG_CONTEXT.get("proxy_503_streak", 0))
        if getattr(config, "proxy_id", -1) > 0 and getattr(config, "has_other_proxy", False) and streak < 2:
            LOG_CONTEXT["proxy_503_streak"] = streak + 1
            next_time = 2
            logger.info("[apple-503] 当前代理已进入冷却，2分钟后切换其他健康代理重试 (attempt=%s/2)", streak + 1)
        else:
            LOG_CONTEXT["proxy_503_streak"] = 0
            remaining = max(0, LOG_CONTEXT["cooldown"].get("until", 0) - time.time())
            next_time = max(next_time, max(1, int((remaining + 59) // 60)))
    elif job_success:
        LOG_CONTEXT["proxy_503_streak"] = 0
        LOG_CONTEXT["cooldown"] = {"until": 0, "failures": 0}
        save_apple_cooldown(LOG_CONTEXT["cooldown"])
    schedule.every(next_time).minutes.do(job)
    logger.info("[task-end] success=%s elapsed=%.2fs next_run=%smin", job_success, time.monotonic() - started, next_time)
    logger.info(lang_text.nextRun(next_time))
    return


logger.info(lang_text.launch)
logger.info(f"{lang_text.version}: {VERSION}")
job()
while True:
    schedule.run_pending()
    time.sleep(1)
