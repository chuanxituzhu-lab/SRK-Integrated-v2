"""
srk/interfaces/http_api.py

对应 RFC-010 §5.1。

与参考实现的关键差异：参考实现用FastAPI+uvicorn+pydantic三个第三方依赖
只为了实现一个"接收意图"的POST端点；本文件改用Python标准库http.server，
零第三方依赖实现只读查询端点。

诚实说明：本版本只实现了只读的GET /status端点（对应RFC-010 §5.3
"MCP工具默认全部只读"的同一保守设计取舍）。POST提交决策意图的端点，
按RFC-010 §5.3的设计要求，应默认关闭且需要显式配置白名单才可启用，
本次不在这里实现完整的提交链路（避免仓促实现一个未经充分测试的
"能改变真实状态"的网络入口），留作后续版本升级。
"""

import json
from http.server import BaseHTTPRequestHandler, HTTPServer

from ..pipeline import SRKPipeline

_pipeline = None  # 延迟初始化，避免import时就要求依赖齐全


def get_pipeline():
    global _pipeline
    if _pipeline is None:
        _pipeline = SRKPipeline()
    return _pipeline


class SRKHandler(BaseHTTPRequestHandler):
    def _send_json(self, status_code: int, payload: dict):
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status_code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path == "/v1/health":
            self._send_json(200, {"status": "ok"})
        elif self.path == "/v1/status":
            pipeline = get_pipeline()
            self._send_json(200, {
                "current_snapshot": pipeline.wm.current.describe(),
                "reviewer_enabled": pipeline.reviewer.enabled,
            })
        else:
            self._send_json(404, {"error": "not_found", "note": "本版本仅实现/v1/health与/v1/status"})

    def log_message(self, format, *args):
        pass  # 交给srk.observability.logger统一处理，不使用默认stderr输出


def run(host="127.0.0.1", port=8080):
    """
    默认绑定127.0.0.1（仅本机/内网访问），不绑定0.0.0.0——
    对应RFC-010 §6"不监听公网IP"的部署决策。
    """
    server = HTTPServer((host, port), SRKHandler)
    print(f"[SRK HTTP API] 监听 {host}:{port}（只读端点：/v1/health, /v1/status）")
    server.serve_forever()


if __name__ == "__main__":
    run()
