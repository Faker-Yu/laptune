"""Core package for the Mac offline experiment studio."""

__version__ = "0.1.0"
from .agent_flow import build_agent_plan, review_optimizer
from .knowledge import select_references
from .sandbox_review import review_sandbox

__all__ = [
    "build_agent_plan",
    "review_optimizer",
    "review_sandbox",
    "select_references",
]
