"""
srk/interfaces/cli_entry.py

对应 RFC-010 §5.2。只读为主的命令行工具，不包含独立业务逻辑，
真实部署时应作为 Internal API 的瘦客户端；本地演示模式下直接调用pipeline。
"""

import argparse
import json
import sys

from ..pipeline import SRKPipeline


def cmd_demo(args):
    """跑一次完整的海龟入场演示（对应WS-001验证过的16步链条）"""
    pipeline = SRKPipeline()
    result = pipeline.run_turtle_entry(symbol=args.symbol, side=args.side)
    print(f"\n=== trace_id: {result['trace_id']} ===")
    for line in result["log"]:
        print("  " + line)
    print(f"\n=== Trace耗时明细（RFC-011 §4） ===")
    for step in result["trace_steps"]:
        print(f"  {step['step_name']}: {step['duration_ms']:.2f}ms [{step['status']}]")


def cmd_status(args):
    pipeline = SRKPipeline()
    print(json.dumps({
        "current_snapshot": pipeline.wm.current.describe(),
        "reviewer_enabled": pipeline.reviewer.enabled,
    }, ensure_ascii=False, indent=2))


def main():
    parser = argparse.ArgumentParser(description="SRK CLI —— 只读查询与本地演示工具")
    sub = parser.add_subparsers(dest="command")

    demo_p = sub.add_parser("demo", help="运行一次完整的16步海龟入场演示")
    demo_p.add_argument("--symbol", default="ETHUSDT")
    demo_p.add_argument("--side", default="long")
    demo_p.set_defaults(func=cmd_demo)

    status_p = sub.add_parser("status", help="查看初始快照与Reviewer状态")
    status_p.set_defaults(func=cmd_status)

    args = parser.parse_args()
    if not hasattr(args, "func"):
        parser.print_help()
        sys.exit(1)
    args.func(args)


if __name__ == "__main__":
    main()
