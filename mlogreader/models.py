"""Data models for MLogReader."""

from dataclasses import dataclass, field
from typing import List, Optional


@dataclass
class ModInfo:
    """Represents a mod detected in the log or crash report."""

    mod_id: str
    name: str = ""
    version: str = ""
    source_file: str = ""


@dataclass
class LogMetadata:
    """Metadata extracted from a Minecraft log or crash report."""

    minecraft_version: Optional[str] = None
    loader: Optional[str] = None  # Forge, NeoForge, Fabric, Quilt, Vanilla/Unknown
    loader_version: Optional[str] = None
    java_version: Optional[str] = None
    max_ram_mb: Optional[int] = None
    jvm_args: List[str] = field(default_factory=list)
    log_type: str = "unknown"  # crash-report, debug.log, latest.log, unknown
    total_lines: int = 0
    mods: List[ModInfo] = field(default_factory=list)
    suspect_mods: List[str] = field(default_factory=list)
    suspect_classes: List[str] = field(default_factory=list)


@dataclass
class DetectedIssue:
    """A single diagnosed issue produced by the offline rule engine."""

    rule_id: str
    severity: str  # critical, error, warning, info
    title: str
    what_happened: str
    likely_culprit: str
    steps_to_fix: List[str]
    matched_lines: List[str] = field(default_factory=list)
    confidence: str = "high"  # high, medium, low


@dataclass
class ContextSnippet:
    """Compact error context prepared for copying or sending to an LLM."""

    text: str
    prompt: str
    line_count: int
    original_line_count: int
    included_sections: List[str] = field(default_factory=list)


@dataclass
class AnalysisResult:
    """Complete result of analyzing a log or crash report."""

    metadata: LogMetadata
    issues: List[DetectedIssue]
    missing_data_hints: List[str]
    raw_excerpt: str
    snippet: ContextSnippet
    human_summary: str = ""
    is_truncated_or_incomplete: bool = False
