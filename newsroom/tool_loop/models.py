"""
Models and Dataclasses for the Newsroom Tool Loops.
(docs/done/PC_MIGRATION_PLAN.md §7.3, §7.4; PRE_PC_WORK_2.md Item A6)
"""
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Any


@dataclass
class ToolLoopResult:
    """Standardized result returned by the OpenAI-compatible tool loop and the Go AFC writer path.

    Attributes:
        text: The final generated response text from the model.
        usage: Token usage breakdown (input_tokens, output_tokens, cached_tokens, thinking_tokens).
        tool_calls_count: Mapping of tool function names to invocation counts.
        iterations: Number of turns / loop iterations executed.
        error: Optional error string if execution failed or terminated abnormally.
        usage_calls: Per-request usage dicts (input/uncached/cached/output/thinking
            tokens and latency), in request order. Populated by the OpenAI-compatible
            loop; the live Go Google-compatible SDK writer path
            (``swarm_dispatcher._execute_agent``) meters calls through ``UsageMeter``.
    """
    text: str = ""
    usage: Dict[str, int] = field(default_factory=dict)
    tool_calls_count: Dict[str, int] = field(default_factory=dict)
    iterations: int = 0
    error: Optional[str] = None
    usage_calls: List[Dict[str, Any]] = field(default_factory=list)

    @property
    def total_tool_calls(self) -> int:
        """Total number of tool calls executed across all tools."""
        return sum(self.tool_calls_count.values())

    @property
    def is_success(self) -> bool:
        """True if execution produced text without fatal error."""
        return bool(self.text.strip()) and self.error is None
