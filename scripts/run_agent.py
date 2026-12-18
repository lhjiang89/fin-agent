"""Run the real DeepSeek tool-calling agent with either orchestrator."""

import argparse
import json
import logging
import re
import time

from fin_agent.__main__ import save_trace
from fin_agent.deepseek_agent import DeepSeekAgentModel
from fin_agent.session_state import SQLiteSessionStore, make_session_state, state_as_dict
from fin_agent.tool_round import run_agent


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--question")
    parser.add_argument("--as-of")
    parser.add_argument("--user-id", default="local", help="会话所属用户；本地 CLI 默认 local")
    parser.add_argument("--thread-id", default="default", help="会话线程 ID；跨进程继续使用同一 ID")
    parser.add_argument("--state-db", default=".state/fin_agent.sqlite3", help="SQLite 会话状态文件")
    parser.add_argument("--show-session", action="store_true", help="只读取并显示该用户/线程的状态")
    parser.add_argument("--engine", choices=("manual", "graph"), default="manual")
    parser.add_argument(
        "--retrieval-mode",
        choices=("keyword", "vector", "hybrid", "hybrid_rerank"),
        default="hybrid_rerank",
    )
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO)
    store = SQLiteSessionStore(args.state_db)
    if args.show_session:
        state = store.get(args.user_id, args.thread_id)
        if state is None:
            print(f"session_not_found user_id={args.user_id} thread_id={args.thread_id}")
        else:
            print(json.dumps(state_as_dict(state), ensure_ascii=False, indent=2))
        return
    if not args.question or not args.as_of:
        parser.error("运行 Agent 时必须提供 --question 和 --as-of；查看会话可使用 --show-session")
    if not re.search(r"腾讯|TME|HK\.(00700|01698)|(?<!\d)(00700|01698)(?!\d)", args.question, re.IGNORECASE):
        print("请明确指定股票标的；公告快照支持腾讯 HK.00700 和腾讯音乐 HK.01698。")
        path = save_trace({"engine": args.engine, "as_of": args.as_of, "status": "clarification_required",
                           "question": args.question, "tool_calls": 0})
        print(f"status=clarification_required tool_calls=0 trace={path}")
        return
    runner = run_agent
    if args.engine == "graph":
        from fin_agent.graph_agent import run_graph_agent
        runner = run_graph_agent
    started = time.perf_counter()
    model = DeepSeekAgentModel(args.as_of)
    try:
        result = runner(
            model, args.question, args.as_of, timeout_seconds=60,
            retrieval_mode=args.retrieval_mode,
        )
    except Exception as exc:
        path = save_trace({"engine": args.engine, "as_of": args.as_of, "status": "error",
                           "error_type": type(exc).__name__, "elapsed_ms": round((time.perf_counter() - started) * 1000, 2)})
        print(f"trace={path}")
        raise
    path = save_trace({"engine": args.engine, "model": model.model, "as_of": args.as_of,
                       "status": result.status, "tool_calls": result.tool_calls,
                       "messages": result.messages, "elapsed_ms": round((time.perf_counter() - started) * 1000, 2)})
    symbol_match = re.search(r"HK\.(?:00700|01698)|(?<!\d)(?:00700|01698)(?!\d)|腾讯音乐|TME|腾讯", args.question, re.IGNORECASE)
    symbol = None
    if symbol_match:
        token = symbol_match.group(0).upper()
        symbol = "HK.01698" if token in ("HK.01698", "01698", "TME", "腾讯音乐") else "HK.00700"
    evidence_ids = []
    for message in result.messages:
        if message.get("role") != "tool":
            continue
        try:
            payload = json.loads(message.get("content") or "null")
        except (TypeError, json.JSONDecodeError):
            continue
        if isinstance(payload, dict):
            evidence_ids.extend(
                row["chunk_id"] for row in payload.get("results", [])
                if isinstance(row, dict) and row.get("chunk_id")
            )
            evidence_ids.extend(
                row["source_id"] for row in payload.get("results", [])
                if isinstance(row, dict) and row.get("source_id")
            )
        elif isinstance(payload, list):
            evidence_ids.extend(row["source_id"] for row in payload if isinstance(row, dict) and row.get("source_id"))
    state = make_session_state(args.user_id, args.thread_id, symbol, args.as_of,
                               list(dict.fromkeys(evidence_ids)), args.question)
    store.save(state)
    print(result.answer)
    print(f"status={result.status} tool_calls={result.tool_calls} trace={path} user_id={args.user_id} thread_id={args.thread_id}")


if __name__ == "__main__":
    main()
