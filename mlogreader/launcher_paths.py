"""Discovery of standard .minecraft and popular third-party launcher log folders."""

import os
import platform
from dataclasses import dataclass
from pathlib import Path
from typing import List


@dataclass
class DiscoveredLogFile:
    """Represents a log or crash-report file found on disk."""

    launcher: str
    kind: str  # latest.log, debug.log, crash-report
    name: str
    path: str
    modified_ts: float
    size_kb: int


def _candidate_instance_roots() -> List[tuple]:
    """Return (launcher_name, Path) pairs for common Minecraft directories."""
    system = platform.system()
    home = Path.home()
    roots: List[tuple] = []

    if system == "Windows":
        appdata = Path(os.environ.get("APPDATA", home / "AppData" / "Roaming"))
        local_appdata = Path(os.environ.get("LOCALAPPDATA", home / "AppData" / "Local"))
        userprofile = Path(os.environ.get("USERPROFILE", home))
        roots.extend(
            [
                ("Official (.minecraft)", appdata / ".minecraft"),
                ("X Minecraft Launcher (.xmcl)", userprofile / ".xmcl" / "instances"),
                ("Prism Launcher", appdata / "PrismLauncher" / "instances"),
                ("MultiMC", appdata / "MultiMC" / "instances"),
                ("Modrinth App", appdata / "ModrinthApp" / "profiles"),
                ("Modrinth App (Local)", local_appdata / "ModrinthApp" / "profiles"),
                ("CurseForge", userprofile / "curseforge" / "minecraft" / "Instances"),
                ("ATLauncher", appdata / "ATLauncher" / "instances"),
            ]
        )
    elif system == "Darwin":
        app_support = home / "Library" / "Application Support"
        roots.extend(
            [
                ("Official (.minecraft)", app_support / "minecraft"),
                ("Prism Launcher", app_support / "PrismLauncher" / "instances"),
                ("Modrinth App", app_support / "ModrinthApp" / "profiles"),
                ("CurseForge", home / "Documents" / "curseforge" / "minecraft" / "Instances"),
            ]
        )
    else:
        roots.extend(
            [
                ("Official (.minecraft)", home / ".minecraft"),
                ("Prism Launcher", home / ".local" / "share" / "PrismLauncher" / "instances"),
                ("Prism Launcher (Flatpak)", home / ".var" / "app" / "org.prismlauncher.PrismLauncher" / "data" / "PrismLauncher" / "instances"),
                ("Modrinth App", home / ".config" / "ModrinthApp" / "profiles"),
                ("MultiMC", home / ".local" / "share" / "multimc" / "instances"),
            ]
        )
    return roots


def _scan_minecraft_dir(launcher_label: str, mc_dir: Path, found: List[DiscoveredLogFile]) -> None:
    """Scan a single .minecraft-like directory for logs and crash-reports."""
    logs_dir = mc_dir / "logs"
    for filename, kind in (("latest.log", "latest.log"), ("debug.log", "debug.log")):
        fpath = logs_dir / filename
        if fpath.is_file():
            stat = fpath.stat()
            found.append(
                DiscoveredLogFile(
                    launcher=launcher_label,
                    kind=kind,
                    name=filename,
                    path=str(fpath),
                    modified_ts=stat.st_mtime,
                    size_kb=max(1, int(stat.st_size // 1024)),
                )
            )

    if logs_dir.is_dir():
        for fpath in sorted(logs_dir.glob("*.log.gz"), key=lambda p: p.stat().st_mtime, reverse=True)[:4]:
            if fpath.is_file():
                stat = fpath.stat()
                found.append(
                    DiscoveredLogFile(
                        launcher=launcher_label,
                        kind="latest.log" if not fpath.name.startswith("debug") else "debug.log",
                        name=fpath.name,
                        path=str(fpath),
                        modified_ts=stat.st_mtime,
                        size_kb=max(1, int(stat.st_size // 1024)),
                    )
                )

    crash_dir = mc_dir / "crash-reports"
    if crash_dir.is_dir():
        for fpath in sorted(crash_dir.glob("crash-*.txt"), key=lambda p: p.stat().st_mtime, reverse=True)[:5]:
            if fpath.is_file():
                stat = fpath.stat()
                found.append(
                    DiscoveredLogFile(
                        launcher=launcher_label,
                        kind="crash-report",
                        name=fpath.name,
                        path=str(fpath),
                        modified_ts=stat.st_mtime,
                        size_kb=max(1, int(stat.st_size // 1024)),
                    )
                )


def discover_launcher_logs(limit: int = 25) -> List[DiscoveredLogFile]:
    """Discover recent Minecraft logs and crash reports across standard launchers."""
    found: List[DiscoveredLogFile] = []

    for launcher_name, root in _candidate_instance_roots():
        if not root.exists():
            continue

        # Direct .minecraft folder
        if (root / "logs").is_dir() or (root / "crash-reports").is_dir():
            _scan_minecraft_dir(launcher_name, root, found)
            continue

        # Instances / profiles folder
        try:
            subdirs = [d for d in root.iterdir() if d.is_dir()]
        except OSError:
            continue

        for inst in subdirs[:30]:
            # Prism/MultiMC store minecraft files in .minecraft or minecraft subfolder
            for sub_name in (".minecraft", "minecraft", ""):
                candidate = inst / sub_name if sub_name else inst
                if (candidate / "logs").is_dir() or (candidate / "crash-reports").is_dir():
                    _scan_minecraft_dir(f"{launcher_name} — {inst.name}", candidate, found)
                    break

    found.sort(key=lambda item: item.modified_ts, reverse=True)
    return found[:limit]
