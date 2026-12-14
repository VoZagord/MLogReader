"""Metadata extraction for Minecraft Java Edition logs and crash reports."""

import re
from typing import List, Optional, Tuple

from .models import LogMetadata, ModInfo

# Loader & version patterns
RE_MC_VERSION_PATTERNS = [
    re.compile(r"Minecraft Version:\s*([0-9]+\.[0-9]+(?:\.[0-9]+)?(?:-[a-zA-Z0-9.]+)?)"),
    re.compile(r"Loading Minecraft\s+([0-9]+\.[0-9]+(?:\.[0-9]+)?)"),
    re.compile(r"--fml\.mcVersion,\s*([0-9]+\.[0-9]+(?:\.[0-9]+)?)"),
    re.compile(r"Minecraft\s+([0-9]+\.[0-9]+(?:\.[0-9]+)?)\s+with\s+(?:Forge|NeoForge|Fabric)", re.IGNORECASE),
    re.compile(r"minecraft\s+([0-9]+\.[0-9]+(?:\.[0-9]+)?)", re.IGNORECASE),
]

RE_FABRIC_LOADER = re.compile(r"Loading Minecraft\s+([0-9]+\.[0-9]+(?:\.[0-9]+)?)\s+with Fabric Loader\s+([0-9.]+)")
RE_QUILT_LOADER = re.compile(r"Loading Minecraft\s+([0-9]+\.[0-9]+(?:\.[0-9]+)?)\s+with Quilt Loader\s+([0-9.]+)")
RE_NEOFORGE_VERSION = re.compile(r"(?:NeoForge|neoforge)(?:\s+version|\s+ModLauncher|:|\s+v)?\s*([0-9]+\.[0-9]+(?:\.[0-9]+)?(?:-[a-zA-Z0-9.]+)?)", re.IGNORECASE)
RE_FORGE_VERSION = re.compile(r"(?:MinecraftForge|Forge Mod Loader version|FML|Forge:)\s*v?([0-9]+\.[0-9]+(?:\.[0-9]+)?(?:\.[0-9]+)?)", re.IGNORECASE)
RE_FML_NEOFORGE_ARG = re.compile(r"--fml\.neoForgeVersion,\s*([0-9.]+)")
RE_FML_FORGE_ARG = re.compile(r"--fml\.forgeVersion,\s*([0-9.]+)")

RE_JAVA_VERSION = re.compile(r"Java Version:\s*([^\n\r]+)")
RE_JAVA_VERSION_ALT = re.compile(r"Java is\s+([^,\n\r]+,\s*version\s+[0-9._+-]+)", re.IGNORECASE)
RE_XMX = re.compile(r"-Xmx(\d+)([mMgGkK])")
RE_JVM_FLAGS = re.compile(r"JVM Flags:[^\n\r]*")

# Mod list patterns in crash reports & logs
# Fabric: "- fabric-api 0.92.0+1.20.1" or "\t- sodium 0.5.8"
RE_FABRIC_MOD_LINE = re.compile(r"^\s*-\s+([a-z0-9_.-]{2,64})\s+([^\s]+)\s*$", re.MULTILINE)
# Forge / NeoForge crash report Mod List:
# |1.20.1 |Minecraft |minecraft |1.20.1 |DONE |Manifest: ...
RE_FORGE_MOD_TABLE = re.compile(
    r"^\s*[^|\n]+\|\s*([^|\n]+?)\s*\|\s*([a-z0-9_.-]+)\s*\|\s*([^|\n]+?)\s*\|",
    re.MULTILINE,
)
# Suspect mod / class patterns
RE_MIXIN_CLASS = re.compile(r"([a-zA-Z0-9_.$]+Mixin[a-zA-Z0-9_.$]*)")
RE_MOD_JAR = re.compile(r"([a-zA-Z0-9_.-]+\.jar)")


def detect_log_type(text: str, filename: str = "") -> str:
    """Detect whether the input is a crash report, debug.log, or latest.log."""
    lower_name = filename.lower()
    if "crash-" in lower_name or "---- Minecraft Crash Report ----" in text:
        return "crash-report"
    if "debug" in lower_name or "[main/DEBUG]" in text or "/DEBUG]" in text:
        return "debug.log"
    if "latest" in lower_name or "[main/INFO]" in text or "[Render thread/" in text:
        return "latest.log"
    return "unknown"


def _parse_xmx_mb(text: str) -> Optional[int]:
    """Parse -Xmx value in megabytes."""
    matches = RE_XMX.findall(text)
    if not matches:
        return None
    val_str, unit = matches[-1]
    val = int(val_str)
    unit = unit.lower()
    if unit == "g":
        return val * 1024
    if unit == "k":
        return max(1, val // 1024)
    return val


def _detect_loader(text: str) -> Tuple[Optional[str], Optional[str]]:
    """Detect Minecraft mod loader and its version."""
    m = RE_QUILT_LOADER.search(text)
    if m:
        return "Quilt", m.group(2)

    m = RE_FABRIC_LOADER.search(text)
    if m:
        return "Fabric", m.group(2)

    lower_text = text.lower()
    if "net.neoforged" in lower_text or "neoforge" in lower_text:
        m = RE_FML_NEOFORGE_ARG.search(text) or RE_NEOFORGE_VERSION.search(text)
        return "NeoForge", (m.group(1) if m else None)

    if "net.minecraftforge" in lower_text or "minecraftforge" in lower_text or "fml" in lower_text:
        m = RE_FML_FORGE_ARG.search(text) or RE_FORGE_VERSION.search(text)
        return "Forge", (m.group(1) if m else None)

    if "fabricloader" in lower_text or "net.fabricmc" in lower_text:
        return "Fabric", None

    return None, None


def _extract_mods(text: str) -> List[ModInfo]:
    """Extract installed mods from crash reports or mod-loading logs."""
    mods_by_id = {}

    # Forge/NeoForge table format
    for match in RE_FORGE_MOD_TABLE.finditer(text):
        name, mod_id, version = match.group(1).strip(), match.group(2).strip(), match.group(3).strip()
        if mod_id in {"id", "mod_id", "Mod", "Id"} or mod_id.startswith("-"):
            continue
        if mod_id not in mods_by_id:
            mods_by_id[mod_id] = ModInfo(mod_id=mod_id, name=name, version=version)

    # Fabric / Quilt list format (usually under "Fabric Mods:" or "Mods:")
    fabric_section = ""
    if "Fabric Mods:" in text:
        fabric_section = text.split("Fabric Mods:", 1)[1][:15000]
    elif "Quilt Mods:" in text:
        fabric_section = text.split("Quilt Mods:", 1)[1][:15000]

    if fabric_section:
        for line in fabric_section.splitlines():
            # Stop if we hit an empty line followed by non-indented text or another section
            if line and not line.startswith((" ", "\t", "-")):
                break
            m = RE_FABRIC_MOD_LINE.match(line)
            if m:
                mod_id, version = m.group(1).strip(), m.group(2).strip()
                if mod_id not in mods_by_id:
                    mods_by_id[mod_id] = ModInfo(mod_id=mod_id, name=mod_id, version=version)

    return list(mods_by_id.values())


def extract_metadata(text: str, filename: str = "") -> LogMetadata:
    """Extract metadata, loader, versions, RAM settings, and mod list from log text."""
    lines = text.splitlines()
    meta = LogMetadata(
        log_type=detect_log_type(text, filename),
        total_lines=len(lines),
    )

    # Minecraft version
    for pattern in RE_MC_VERSION_PATTERNS:
        m = pattern.search(text)
        if m:
            meta.minecraft_version = m.group(1)
            break

    # Loader
    meta.loader, meta.loader_version = _detect_loader(text)

    # Java version
    m_java = RE_JAVA_VERSION.search(text) or RE_JAVA_VERSION_ALT.search(text)
    if m_java:
        meta.java_version = m_java.group(1).strip()

    # RAM / JVM args
    meta.max_ram_mb = _parse_xmx_mb(text)
    m_jvm = RE_JVM_FLAGS.search(text)
    if m_jvm:
        meta.jvm_args = [m_jvm.group(0).strip()]

    # Mods
    meta.mods = _extract_mods(text)

    # Suspect classes (Mixins) and jar names
    mixins = []
    for m in RE_MIXIN_CLASS.finditer(text):
        cls = m.group(1)
        if cls not in mixins and len(mixins) < 15:
            mixins.append(cls)
    meta.suspect_classes = mixins

    jars = []
    for m in RE_MOD_JAR.finditer(text):
        jar = m.group(1)
        if jar not in jars and not jar.startswith(("minecraft", "client-", "server-")) and len(jars) < 15:
            jars.append(jar)
    meta.suspect_mods = jars

    return meta
