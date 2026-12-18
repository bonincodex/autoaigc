"""autoaigc 文本流水线小核心。"""
from .core import (GATES, STAGES, PipelineError, Project,
                   TemplateGenerator)
from .numeric_claims import NumericClaim, scan_file, scan_text

__all__ = ["GATES", "STAGES", "PipelineError", "Project",
           "TemplateGenerator", "NumericClaim", "scan_file", "scan_text"]
__version__ = "0.1.0"
