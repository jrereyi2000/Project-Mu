"""
Tool Execution Engine for OpenAI-Compatible Endpoints and the OpenCode Go Transport.
(docs/done/PC_MIGRATION_PLAN.md §7.3, §7.4; PRE_PC_WORK_2.md Item A6)

Provides:
- OpenAI-compatible multi-turn tool loops (OpenCode Go, OpenAI, DeepSeek, GLM, vLLM, Ollama)
- tool schema conversion for Python callables and LangChain/Pydantic tools
- the standardized result model

The live writer's Google-compatible Automatic Function Calling path runs in
newsroom/swarm_dispatcher.py through newsroom.tool_loop.go_transport (OpenCode Go only).
"""
from newsroom.tool_loop.models import ToolLoopResult
from newsroom.tool_loop.openai_loop import run_openai_tool_loop
from newsroom.tool_loop.schema import python_func_to_openai_tool

__all__ = [
    "ToolLoopResult",
    "python_func_to_openai_tool",
    "run_openai_tool_loop",
]
