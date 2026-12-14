"""autoaigc 文本流水线小核心。"""
from .core import (GATES, STAGES, PipelineError, Project,
                   TemplateGenerator)

__all__ = ["GATES", "STAGES", "PipelineError", "Project",
           "TemplateGenerator"]
__version__ = "0.1.0"
