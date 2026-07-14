"""
srk/security/sandbox.py

对应 INV-001（禁止绕行）。

修复说明：参考实现中的ExecutionSandbox是完全的空壳（`def __init__(self): pass`，
没有任何方法）。本文件是真正做类型强制检查的实现——把此前WS-001里
"Worker Pool内联做isinstance检查"这件事，正式独立成一个命名清晰、
职责单一的组件，符合forge_srk的模块划分意图，但补上了被省略的实际逻辑。
"""

from ..security.token import CapabilityTokenActive, CapabilityTokenTemplate


class SandboxViolationError(Exception):
    """尝试用非法凭证穿越沙盒边界时抛出"""
    pass


class ExecutionSandbox:
    """
    INV-001在类型系统层面的最后一道检查：任何进入Effect Runtime执行的请求，
    必须携带真正的CapabilityTokenActive实例，不接受模板态、不接受伪造对象、
    不接受"看起来像但类型不对"的任何东西。
    """

    def admit(self, token) -> CapabilityTokenActive:
        if isinstance(token, CapabilityTokenTemplate):
            raise SandboxViolationError(
                "INV-001 违反：检测到模板态Token试图直接进入沙盒执行，"
                "模板态必须先经过CapabilityIssuer签发为生效态，沙盒拒绝放行。"
            )
        if not isinstance(token, CapabilityTokenActive):
            raise SandboxViolationError(
                f"INV-001 违反：沙盒只接受CapabilityTokenActive类型，"
                f"收到的类型是{type(token).__name__}，拒绝放行。"
            )
        if token.revoked:
            raise SandboxViolationError(f"Token(id={token.token_id})已被撤销，沙盒拒绝放行。")
        if token.used:
            raise SandboxViolationError(f"Token(id={token.token_id})已被使用（single-use），沙盒拒绝重复放行。")
        return token
