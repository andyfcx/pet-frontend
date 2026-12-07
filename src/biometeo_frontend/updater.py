"""Check PyPI for newer biometeo releases and install them for this user.

Packaged builds (DMG / Windows installer) have no pip, so an update is simply
the official wheel, unpacked into a per-user directory that takes precedence
over the bundled copy on the next launch. The bundled or pip-installed copy is
never modified, and is used again whenever a downloaded version fails to load.

Shared by the GUI and the TUI; nothing here imports a UI library.
"""

import hashlib
import importlib
import importlib.metadata
import json
import os
import platform
import shutil
import ssl
import subprocess
import sys
import tempfile
import urllib.request
import zipfile
from dataclasses import dataclass
from email.parser import Parser
from pathlib import Path
from types import ModuleType
from typing import List, Optional, Tuple

import certifi
from packaging.requirements import Requirement
from packaging.specifiers import InvalidSpecifier, SpecifierSet
from packaging.tags import sys_tags
from packaging.utils import InvalidWheelFilename, parse_wheel_filename
from packaging.version import InvalidVersion, Version

PACKAGE = "biometeo"
PYPI_JSON_URL = f"https://pypi.org/pypi/{PACKAGE}/json"
DATA_DIR_ENV = "BIOMETEO_FRONTEND_DATA_DIR"
BROKEN_MARKER = "BROKEN"
CHECK_TIMEOUT = 10
DOWNLOAD_TIMEOUT = 60


class UpdateError(Exception):
    """An update check or installation failed; the message is user-facing."""


@dataclass(frozen=True)
class ReleaseFile:
    version: Version
    filename: str
    url: str
    sha256: str


@dataclass(frozen=True)
class UpdateStatus:
    current: Optional[Version]  # version loaded in this process
    pending: Optional[Version]  # downloaded, waiting for a restart
    available: Optional[ReleaseFile]  # newer release installable here
    latest_published: Optional[Version]  # newest on PyPI, installable or not

    def describe(self) -> str:
        """Message for a check that found nothing to install."""
        if self.pending is not None:
            return f"biometeo {self.pending} is already downloaded. Restart the app to use it."
        message = f"You are using biometeo {self.current}, the newest version available for this computer."
        if self.latest_published is not None and self.latest_published > self.current:
            message += (
                f"\n\nbiometeo {self.latest_published} has been published, "
                "but it cannot be installed on this computer."
            )
        return message


_module: Optional[ModuleType] = None
_active_version: Optional[Version] = None
load_warning: Optional[str] = None


# ------- Locations -------
def data_dir() -> Path:
    override = os.environ.get(DATA_DIR_ENV)
    if override:
        return Path(override)
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "BiometeoFrontend"
    if sys.platform == "win32":
        base = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
        return Path(base) / "BiometeoFrontend"
    base = os.environ.get("XDG_DATA_HOME") or str(Path.home() / ".local" / "share")
    return Path(base) / "biometeo-frontend"


def versions_dir() -> Path:
    # Wheels are compiled, so keep each interpreter/architecture separate.
    tag = f"cp{sys.version_info.major}{sys.version_info.minor}-{platform.machine().lower()}"
    return data_dir() / PACKAGE / tag


def downloaded_versions(include_broken: bool = False) -> List[Tuple[Version, Path]]:
    """Downloaded versions, newest first."""
    found = []
    try:
        entries = list(versions_dir().iterdir())
    except OSError:
        return []
    for path in entries:
        try:
            version = Version(path.name)
        except InvalidVersion:
            continue
        if not include_broken and (path / BROKEN_MARKER).exists():
            continue
        if (path / PACKAGE).is_dir():
            found.append((version, path))
    return sorted(found, reverse=True)


def _installed_version(name: str) -> Optional[Version]:
    try:
        return Version(importlib.metadata.version(name))
    except (importlib.metadata.PackageNotFoundError, InvalidVersion):
        return None


# ------- Loading -------
def _purge_modules() -> None:
    for name in [n for n in sys.modules if n == PACKAGE or n.startswith(PACKAGE + ".")]:
        del sys.modules[name]


def load_biometeo() -> ModuleType:
    """Import biometeo, preferring the newest downloaded version that is newer
    than the bundled one. Must be used instead of a plain `import biometeo`.
    """
    global _module, _active_version, load_warning
    if _module is not None:
        return _module

    base = _installed_version(PACKAGE)
    for version, path in downloaded_versions():
        if base is not None and version <= base:
            break
        sys.path.insert(0, str(path))
        importlib.invalidate_caches()
        try:
            _module = importlib.import_module(PACKAGE)
            _active_version = version
            return _module
        except Exception as e:
            sys.path.remove(str(path))
            _purge_modules()
            load_warning = f"Downloaded biometeo {version} failed to load ({e}); using the built-in version."
            try:
                (path / BROKEN_MARKER).write_text(str(e), encoding="utf-8")
            except OSError:
                pass

    import biometeo

    _module = biometeo
    _active_version = base
    return _module


def current_version() -> Optional[Version]:
    return _active_version


# ------- Checking -------
def _open_url(url: str, timeout: float):
    if not url.startswith("https://"):
        raise UpdateError(f"Refusing to download from a non-HTTPS address: {url}")
    # System certificates keep corporate proxies working; certifi covers
    # packaged interpreters that cannot find any system certificate store.
    context = ssl.create_default_context()
    context.load_verify_locations(cafile=certifi.where())
    request = urllib.request.Request(url, headers={"User-Agent": "biometeo-frontend"})
    return urllib.request.urlopen(request, timeout=timeout, context=context)


def fetch_releases() -> dict:
    try:
        with _open_url(PYPI_JSON_URL, CHECK_TIMEOUT) as response:
            return json.load(response)["releases"]
    except (OSError, ValueError, KeyError) as e:
        raise UpdateError(f"Could not reach PyPI: {e}") from e


def select_release(releases: dict) -> Tuple[Optional[ReleaseFile], Optional[Version]]:
    """Return (newest release installable here, newest published version),
    ignoring pre-releases and yanked files.
    """
    supported = {tag: rank for rank, tag in enumerate(sys_tags())}
    python = Version(platform.python_version())
    broken = {v for v, p in downloaded_versions(include_broken=True) if (p / BROKEN_MARKER).exists()}
    parsed = []
    for text, files in releases.items():
        try:
            version = Version(text)
        except InvalidVersion:
            continue
        if not version.is_prerelease:
            parsed.append((version, [f for f in files if not f.get("yanked")]))
    parsed.sort(key=lambda item: item[0], reverse=True)

    latest = next((version for version, files in parsed if files), None)
    for version, files in parsed:
        if version in broken:
            continue
        best = None
        for item in files:
            try:
                tags = parse_wheel_filename(item["filename"])[3]
                if python not in SpecifierSet(item.get("requires_python") or ""):
                    continue
            except (InvalidWheelFilename, InvalidSpecifier):
                continue
            rank = min((supported[t] for t in tags if t in supported), default=None)
            if rank is not None and (best is None or rank < best[0]):
                best = (rank, item)
        if best is not None:
            item = best[1]
            return ReleaseFile(version, item["filename"], item["url"], item["digests"]["sha256"]), latest
    return None, latest


def check_for_update() -> UpdateStatus:
    current = current_version()
    if current is None:
        raise UpdateError("The installed biometeo version could not be determined.")
    newest, latest = select_release(fetch_releases())
    downloaded = downloaded_versions()
    pending = downloaded[0][0] if downloaded and downloaded[0][0] > current else None
    have = pending or current
    if newest is not None and newest.version > have:
        return UpdateStatus(current, None, newest, latest)
    return UpdateStatus(current, pending, None, latest)


# ------- Installing -------
def _check_requirements(root: Path) -> None:
    """Dependencies cannot be installed into a packaged app, so reject a release
    that needs anything the current environment does not already provide.
    """
    metadata_files = list(root.glob(f"{PACKAGE}-*.dist-info/METADATA"))
    if not metadata_files:
        raise UpdateError("The downloaded package has no metadata.")
    metadata = Parser().parsestr(metadata_files[0].read_text(encoding="utf-8"))
    unmet = []
    for line in metadata.get_all("Requires-Dist", []):
        requirement = Requirement(line)
        if requirement.marker is not None and not requirement.marker.evaluate({"extra": ""}):
            continue
        installed = _installed_version(requirement.name)
        if installed is None or not requirement.specifier.contains(installed, prereleases=True):
            unmet.append(str(requirement))
    if unmet:
        raise UpdateError(
            f"This release needs {', '.join(unmet)}. Please update Biometeo Frontend itself."
        )


def _check_import(root: Path) -> None:
    # A packaged executable cannot run `-c`; load_biometeo() falls back there.
    if getattr(sys, "frozen", False):
        return
    code = f"import sys; sys.path.insert(0, sys.argv[1]); import {PACKAGE}"
    result = subprocess.run(
        [sys.executable, "-c", code, str(root)], capture_output=True, text=True, timeout=DOWNLOAD_TIMEOUT
    )
    if result.returncode != 0:
        lines = result.stderr.strip().splitlines()
        raise UpdateError(f"The new version failed to load: {lines[-1] if lines else 'unknown error'}")


def install(release: ReleaseFile) -> Path:
    """Download, verify and unpack a release. It is used on the next launch."""
    try:
        target = versions_dir() / str(release.version)
        target.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=target.parent, prefix=".staging-") as staging:
            wheel = Path(staging) / "package.whl"
            with _open_url(release.url, DOWNLOAD_TIMEOUT) as response, open(wheel, "wb") as f:
                shutil.copyfileobj(response, f)
            if hashlib.sha256(wheel.read_bytes()).hexdigest() != release.sha256:
                raise UpdateError("The download is corrupted (SHA-256 mismatch).")
            root = Path(staging) / "root"
            with zipfile.ZipFile(wheel) as archive:
                archive.extractall(root)
            _check_requirements(root)
            _check_import(root)
            if target.exists():
                shutil.rmtree(target)
            root.rename(target)
        return target
    except UpdateError:
        raise
    except Exception as e:
        raise UpdateError(f"Installation failed: {e}") from e
