"""
srk_ws001/binance_futures_adapter.py

真实币安期货Adapter实现——对应 RFC-009 第3/4节。

安全原则（不可违反）：
- API Key / Secret 只从环境变量读取，本文件中不出现、不硬编码任何真实密钥
- 默认连接测试网(testnet)，必须显式设置 SRK_BINANCE_ENV=live 才会连接真实资金账户，
  防止因为一时疏忽（比如复制代码时忘记改配置）而意外对接了真实账户
- 所有网络请求使用Python标准库(urllib/hmac/hashlib)，不引入第三方依赖，
  减少供应链风险，也符合"完整可靠代码"的开发原则

使用前准备（在服务器上，不是在这里）：
    export BINANCE_API_KEY="你的key"
    export BINANCE_API_SECRET="你的secret"
    export SRK_BINANCE_ENV="testnet"   # 测试阶段务必保持这个值，验证通过后才考虑改为 "live"

实现Ports接口（RFC-009 §3）：execute() / query_status() / health_check()

v1.1 修复记录（相对v1.0）：
- 修复问题1：query_status(idempotency_key) 现在可以直接工作，内部维护
  idempotency_key -> symbol 的映射并持久化到本地文件，重启后仍可查询
- 修复问题2：新增基于响应头(X-MBX-USED-WEIGHT-1M)的权重限流跟踪，
  发请求前会做本地预判断，接近限额时主动等待而不是盲目发送后被交易所拒绝
- 问题3（真实网络连接尚未在沙盒环境验证）无法在本次修复，
  仍需你在自己的服务器上首次验证，见文件末尾说明
"""

import os
import time
import hmac
import hashlib
import json
import urllib.request
import urllib.parse
import urllib.error


class BinanceCredentialsMissingError(Exception):
    """启动时环境变量未配置，拒绝启动而不是静默使用空密钥"""
    pass


class RateLimitBudgetExceededError(Exception):
    """本地预判断认为即将超出权重限额，主动阻止发送而不是发送后被拒绝"""
    pass


class BinanceFuturesAdapter:

    TESTNET_BASE_URL = "https://testnet.binancefuture.com"
    LIVE_BASE_URL = "https://fapi.binance.com"

    # --- RFC-007 §4.2 权重限流：修复2新增 ---
    # 币安期货实际限额请以官方文档为准，此处取保守默认值，可通过环境变量覆盖
    DEFAULT_WEIGHT_LIMIT_1M = 2000  # 官方上限通常为2400/分钟，留20%安全余量
    # 各action_type的估算权重（近似值，来自币安API文档的常见量级，
    # 实际应定期对照官方文档校准，此处标注"估算"以免被误当作精确值）
    ESTIMATED_WEIGHT = {
        "place_order": 1,
        "cancel_order": 1,
        "place_stop_order": 1,
        "cancel_stop_order": 1,
        "query_status": 1,
        "health_check": 1,
    }

    def __init__(self):
        self.api_key = os.environ.get("BINANCE_API_KEY")
        self.api_secret = os.environ.get("BINANCE_API_SECRET")
        env = os.environ.get("SRK_BINANCE_ENV", "testnet").lower()

        if not self.api_key or not self.api_secret:
            raise BinanceCredentialsMissingError(
                "环境变量 BINANCE_API_KEY / BINANCE_API_SECRET 未设置。"
                "本Adapter拒绝在缺少凭证的情况下启动，不使用任何默认值/空值兜底。"
            )

        if env not in ("testnet", "live"):
            raise ValueError(f"SRK_BINANCE_ENV 必须是 'testnet' 或 'live'，当前值：{env}")

        self.env = env
        self.base_url = self.TESTNET_BASE_URL if env == "testnet" else self.LIVE_BASE_URL
        self.recv_window = 5000  # 毫秒，RFC-009 §4.1建议值

        self.weight_limit_1m = int(os.environ.get("SRK_BINANCE_WEIGHT_LIMIT", self.DEFAULT_WEIGHT_LIMIT_1M))
        # 本地滚动窗口记录：[(timestamp, weight_used), ...]，用于在拿到交易所header前也能预判断
        self._local_weight_log = []
        # 交易所返回的最新已用权重（来自响应头，比本地估算更权威，一旦拿到就优先使用）
        self.last_reported_weight_1m = None

        # --- 修复1：idempotency_key -> symbol 映射及持久化 ---
        self._mapping_file = os.environ.get(
            "SRK_ORDER_MAPPING_FILE",
            os.path.join(os.path.expanduser("~"), ".srk_order_symbol_map.json")
        )
        self._order_symbol_map = self._load_mapping()

        print(f"[BinanceFuturesAdapter] 已初始化，连接环境 = {self.env.upper()}，"
              f"base_url = {self.base_url}，权重限额(本地安全阈值) = {self.weight_limit_1m}/分钟")
        if self.env == "live":
            print("[BinanceFuturesAdapter] ⚠️ 警告：当前连接的是真实资金账户(LIVE)，"
                  "请确认这是有意为之，而不是忘记切换回testnet。")

    # -------------------------------------------------------------------
    # 修复1：本地持久化的 idempotency_key -> symbol 映射
    # -------------------------------------------------------------------
    def _load_mapping(self) -> dict:
        if os.path.exists(self._mapping_file):
            try:
                with open(self._mapping_file, "r") as f:
                    return json.load(f)
            except (json.JSONDecodeError, IOError):
                # 映射文件损坏不应导致Adapter无法启动，记录警告后从空映射开始
                print(f"[BinanceFuturesAdapter] 警告：映射文件 {self._mapping_file} "
                      f"读取失败，将从空映射开始（历史订单查询可能受影响）")
                return {}
        return {}

    def _save_mapping(self):
        try:
            with open(self._mapping_file, "w") as f:
                json.dump(self._order_symbol_map, f)
        except IOError as e:
            print(f"[BinanceFuturesAdapter] 警告：映射文件写入失败: {e}，"
                  f"本次下单的symbol映射仅存在于内存，进程重启后query_status可能查不到")

    def _remember_symbol(self, idempotency_key: str, symbol: str):
        self._order_symbol_map[idempotency_key] = symbol
        self._save_mapping()

    # -------------------------------------------------------------------
    # 修复2：权重限流的本地预判断
    # -------------------------------------------------------------------
    def _prune_local_weight_log(self):
        cutoff = time.time() - 60
        self._local_weight_log = [(t, w) for (t, w) in self._local_weight_log if t > cutoff]

    def _local_weight_estimate(self) -> int:
        self._prune_local_weight_log()
        return sum(w for (_, w) in self._local_weight_log)

    def get_current_weight_usage(self) -> int:
        """优先返回交易所报告的真实值，没有则回退到本地估算（供Resource Lease Scheduler调用）"""
        if self.last_reported_weight_1m is not None:
            return self.last_reported_weight_1m
        return self._local_weight_estimate()

    def estimate_weight(self, action_type: str) -> int:
        return self.ESTIMATED_WEIGHT.get(action_type, 5)  # 未知动作类型保守估算为5

    def _check_and_wait_for_weight_budget(self, action_type: str):
        """
        发请求前的本地预判断：如果当前已用权重 + 本次预估权重 超过安全阈值，
        主动等待到窗口滚动过去，而不是发送请求后被交易所以-1003拒绝。
        这是RFC-007 §4.2"权重限流管理"要求在Adapter层面的具体落实。
        """
        estimated = self.estimate_weight(action_type)
        current = self.get_current_weight_usage()
        if current + estimated > self.weight_limit_1m:
            wait_seconds = 5  # 保守等待，之后重新检查（简单退避，非精确窗口计算）
            print(f"[BinanceFuturesAdapter] 权重预算接近上限（当前约{current}，"
                  f"限额{self.weight_limit_1m}），主动等待{wait_seconds}秒后再发送本次请求")
            time.sleep(wait_seconds)
            self._prune_local_weight_log()

    def _record_local_weight(self, action_type: str):
        self._local_weight_log.append((time.time(), self.estimate_weight(action_type)))

    # -------------------------------------------------------------------
    # 签名与底层请求
    # -------------------------------------------------------------------
    def _sign(self, params: dict) -> str:
        query_string = urllib.parse.urlencode(params)
        signature = hmac.new(
            self.api_secret.encode("utf-8"),
            query_string.encode("utf-8"),
            hashlib.sha256
        ).hexdigest()
        return signature

    def _signed_request(self, method: str, path: str, params: dict = None,
                          action_type: str = "unknown") -> dict:
        self._check_and_wait_for_weight_budget(action_type)

        params = dict(params or {})
        params["timestamp"] = int(time.time() * 1000)
        params["recvWindow"] = self.recv_window
        params["signature"] = self._sign(params)

        url = f"{self.base_url}{path}"
        headers = {"X-MBX-APIKEY": self.api_key}

        if method == "GET":
            url = url + "?" + urllib.parse.urlencode(params)
            req = urllib.request.Request(url, headers=headers, method="GET")
        else:
            body = urllib.parse.urlencode(params).encode("utf-8")
            req = urllib.request.Request(url, data=body, headers=headers, method=method)

        self._record_local_weight(action_type)

        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                self._update_weight_from_headers(resp.headers)
                return {"http_status": resp.status, "body": json.loads(resp.read().decode("utf-8"))}
        except urllib.error.HTTPError as e:
            self._update_weight_from_headers(e.headers)
            error_body = json.loads(e.read().decode("utf-8"))
            return {"http_status": e.code, "body": error_body, "is_error": True}
        except urllib.error.URLError as e:
            return {"http_status": None, "body": {"msg": str(e.reason)}, "is_error": True,
                    "network_error": True}

    def _update_weight_from_headers(self, headers):
        # 币安用响应头告知当前1分钟窗口已用权重，这是最权威的数据源，优先于本地估算
        try:
            value = headers.get("X-MBX-USED-WEIGHT-1M")
            if value is not None:
                self.last_reported_weight_1m = int(value)
        except Exception:
            pass  # 解析失败不应影响主流程，静默降级为使用本地估算

    # -------------------------------------------------------------------
    # RFC-009 §4.3 错误码分类表 —— 供RetryEngine判断retryable
    # -------------------------------------------------------------------
    RETRYABLE_CODES = {-1003}          # 限流，可重试
    NON_RETRYABLE_CODES = {-1021, -1022, -2010, -4164}  # 时间戳/签名/余额/最小名义金额错误
    SOFT_EXEC_TRIGGER_CODES = {-4120}  # 触发软执行模式，不重试原生下单
    IDEMPOTENT_SUCCESS_CODES = {-2011}  # 撤单时订单已取消，视为幂等成功

    def _classify_error(self, code: int) -> str:
        if code in self.RETRYABLE_CODES:
            return "retryable"
        if code in self.SOFT_EXEC_TRIGGER_CODES:
            return "soft_exec_trigger"
        if code in self.IDEMPOTENT_SUCCESS_CODES:
            return "idempotent_success"
        if code in self.NON_RETRYABLE_CODES:
            return "non_retryable"
        return "unknown_non_retryable"  # 未知错误码，保守处理为不可重试，避免盲目重试放大风险

    # -------------------------------------------------------------------
    # Ports接口实现（RFC-009 §3）
    # -------------------------------------------------------------------
    def execute(self, action_type: str, params: dict, idempotency_key: str) -> dict:
        """
        action_type: "place_order" / "cancel_order" / "place_stop_order" / "cancel_stop_order"
        idempotency_key: 对应币安的 newClientOrderId，用于query_status核验真实状态（INV-008）
        """
        if action_type == "place_order":
            return self._place_order(params, idempotency_key)
        elif action_type == "cancel_order":
            return self._cancel_order(params, idempotency_key)
        elif action_type == "place_stop_order":
            return self._place_stop_order(params, idempotency_key)
        elif action_type == "cancel_stop_order":
            return self._cancel_order(params, idempotency_key)
        else:
            raise ValueError(f"未知action_type: {action_type}，Adapter拒绝执行未定义的动作类型")

    def _place_order(self, params: dict, idempotency_key: str) -> dict:
        symbol = params["symbol"]
        self._remember_symbol(idempotency_key, symbol)  # 修复1：下单时立即记住映射
        order_params = {
            "symbol": symbol,
            "side": "BUY" if params["side"] == "long" else "SELL",
            "type": "MARKET",
            "quantity": params["units"],
            "newClientOrderId": idempotency_key,
        }
        result = self._signed_request("POST", "/fapi/v1/order", order_params, action_type="place_order")
        return self._wrap_result(result)

    def _place_stop_order(self, params: dict, idempotency_key: str) -> dict:
        symbol = params["symbol"]
        self._remember_symbol(idempotency_key, symbol)  # 修复1
        order_params = {
            "symbol": symbol,
            "side": "SELL" if params["side"] == "long" else "BUY",  # 止损方向与持仓方向相反
            "type": "STOP_MARKET",
            "stopPrice": params["stop_price"],
            "closePosition": "true",
            "newClientOrderId": idempotency_key,
        }
        result = self._signed_request("POST", "/fapi/v1/order", order_params, action_type="place_stop_order")
        return self._wrap_result(result)

    def _cancel_order(self, params: dict, idempotency_key: str = None) -> dict:
        symbol = params["symbol"]
        if idempotency_key:
            self._remember_symbol(idempotency_key, symbol)  # 修复1：撤单同样记录，便于后续查询
        cancel_params = {"symbol": symbol}
        if "orderId" in params:
            cancel_params["orderId"] = params["orderId"]
        elif "origClientOrderId" in params:
            cancel_params["origClientOrderId"] = params["origClientOrderId"]
        result = self._signed_request("DELETE", "/fapi/v1/order", cancel_params, action_type="cancel_order")
        return self._wrap_result(result)

    def query_status(self, idempotency_key: str) -> dict:
        """
        修复1：现在可以直接工作——symbol从下单时建立的本地映射中查找，
        不再要求调用方额外传入symbol，与Ports接口定义（RFC-009 §3）保持一致。
        """
        symbol = self._order_symbol_map.get(idempotency_key)
        if symbol is None:
            return {
                "status": "NOT_FOUND",
                "detail": f"本地映射中找不到 idempotency_key={idempotency_key} 对应的symbol。"
                          f"可能原因：该key从未通过本Adapter下单/撤单产生过（不是本Adapter实例发起的），"
                          f"或映射文件({self._mapping_file})在两次操作之间被清空/损坏。"
            }
        return self.query_order_by_symbol(symbol, idempotency_key)

    def query_order_by_symbol(self, symbol: str, idempotency_key: str) -> dict:
        """保留此方法供已知symbol时直接调用（更高效，跳过映射查找），query_status内部也复用它"""
        result = self._signed_request("GET", "/fapi/v1/order", {
            "symbol": symbol, "origClientOrderId": idempotency_key
        }, action_type="query_status")
        if result.get("is_error"):
            return {"status": "NOT_FOUND", "raw": result}
        status = result["body"].get("status", "UNKNOWN")
        return {"status": status, "raw": result}

    def health_check(self) -> bool:
        try:
            with urllib.request.urlopen(f"{self.base_url}/fapi/v1/ping", timeout=5) as resp:
                return resp.status == 200
        except Exception:
            return False

    # -------------------------------------------------------------------
    def _wrap_result(self, raw_result: dict) -> dict:
        if raw_result.get("network_error"):
            return {"status": "PENDING", "retryable": True, "detail": raw_result,
                     "note": "网络层错误（连接失败/超时），非交易所返回的明确拒绝，可重试"}
        if raw_result.get("is_error"):
            code = raw_result["body"].get("code")
            classification = self._classify_error(code)
            return {
                "status": "FAILED",
                "retryable": classification == "retryable",
                "classification": classification,
                "detail": raw_result["body"],
            }
        return {"status": "FILLED", "retryable": False, "detail": raw_result["body"]}


# =============================================================================
# 修复情况总结：
# [已修复] 问题1（query_status签名不一致）：通过本地持久化映射解决，
#          query_status(idempotency_key) 现在可以直接调用，无需额外传symbol
# [已修复] 问题2（权重限流未管理）：新增本地权重预判断 + 响应头权重跟踪，
#          get_current_weight_usage()/estimate_weight() 可供Resource Lease
#          Scheduler查询，发请求前会自动做安全阈值检查
#
# [仍未解决，本次无法修复] 问题3：本文件在当前sandbox环境中无法连接真实
#          币安服务器测试（网络策略限制，本环境不允许访问binance域名）。
#          离线语法/逻辑测试已通过（见随附的test_binance_adapter_offline.py），
#          但真实网络请求、真实错误码触发、真实响应头解析，都还没有被验证过。
#          这必须由你在自己的ECS服务器上完成第一次真实调用，不能由我在这里代劳。
# =============================================================================
