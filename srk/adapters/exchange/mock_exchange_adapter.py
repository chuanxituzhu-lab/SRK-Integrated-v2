"""
srk_ws001/adapters.py

对应 glossary.md 第7节 Adapter-class。
本文件实现 MockExchangeAdapter —— 蜉蝣试点阶段唯一需要的 Adapter（Reality Plane的模拟替身）。
支持故障注入（inject_timeout_but_filled / inject_stop_order_failure），
专门用于验证 RFC-000 第6节验收标准中第5、6项（INV-008、INV-009）。

真实实现替换说明：接入真实币安期货API时，只需实现同样的 Ports 接口
（place_order / query_order_status / cancel_order），Effect Runtime 内核代码无需改动
—— 这正是 glossary.md 7.1 节 Ports (SPI) 存在的意义。
"""

import time
import uuid


class MockExchangeAdapter:
    def __init__(self):
        self._orders = {}  # client_order_id -> {"status":..., "symbol":..., "side":..., "units":...}
        self._stop_orders = {}  # symbol -> stop_order_id
        # --- 故障注入开关，仅供WS-001测试使用 ---
        self.fault_timeout_but_filled = False
        self.fault_stop_order_failure = False

    # -------------------- 下单 --------------------
    def place_order(self, symbol: str, side: str, units: float, client_order_id: str) -> dict:
        if self.fault_timeout_but_filled:
            # 模拟：请求端认为超时(抛异常)，但交易所侧实际已经成交
            self._orders[client_order_id] = {
                "status": "FILLED", "symbol": symbol, "side": side, "units": units
            }
            raise TimeoutError(f"下单请求超时（模拟）：client_order_id={client_order_id}")

        self._orders[client_order_id] = {
            "status": "FILLED", "symbol": symbol, "side": side, "units": units
        }
        return {"client_order_id": client_order_id, "status": "FILLED"}

    def query_order_status(self, client_order_id: str) -> str:
        """供 Retry Engine 在重试前核验真实状态 —— INV-008 的关键依赖接口"""
        order = self._orders.get(client_order_id)
        return order["status"] if order else "NOT_FOUND"

    # -------------------- 止损单管理（用于Compensation场景） --------------------
    def cancel_stop_order(self, symbol: str) -> bool:
        if symbol in self._stop_orders:
            del self._stop_orders[symbol]
            return True
        return False

    def place_stop_order(self, symbol: str, stop_price: float) -> dict:
        if self.fault_stop_order_failure:
            return {"status": "REJECTED", "reason": "模拟：新止损单挂单失败（如价格非法/流动性问题）"}
        stop_id = uuid.uuid4().hex[:8]
        self._stop_orders[symbol] = stop_id
        return {"status": "ACCEPTED", "stop_order_id": stop_id}

    def has_stop_order(self, symbol: str) -> bool:
        return symbol in self._stop_orders
