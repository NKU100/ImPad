"""Resolve exactly the shared revision used by the reusable workflow."""

from functools import lru_cache
import importlib
import os
from pathlib import Path
import subprocess
import sys
import tempfile

REVISION = "d7904d053e7dfc08db1e81781ee5b113feadea4b"
REMOTE = "https://github.com/NKU100/LSPosedModuleCI.git"
ROOT = Path(__file__).resolve().parents[2]


def checkout(destination, remote=REMOTE):
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=destination.parent) as staging:
        repo = Path(staging) / "repository"
        subprocess.run(["git", "init", "--quiet", str(repo)], check=True)
        subprocess.run(
            ["git", "fetch", "--quiet", "--no-tags", "--depth=1", str(remote), REVISION],
            cwd=repo,
            check=True,
            timeout=120,
        )
        subprocess.run(["git", "checkout", "--quiet", "--detach", REVISION], cwd=repo, check=True)
        try:
            repo.rename(destination)
        except OSError:
            if not destination.is_dir():
                raise


def stage_model_tools(analysis):
    # Import the pinned public tree without copying the runner's Git configuration or credentials.
    checkout(analysis / "model-home/.cache/lsposed-module-ci" / REVISION, directory())


@lru_cache
def directory():
    base = Path(os.environ.get("XDG_CACHE_HOME", Path.home() / ".cache"))
    location = Path(os.getenv("MODULE_CI_ROOT") or ROOT / ".module-ci")
    if not location.exists() and not os.getenv("MODULE_CI_ROOT"):
        location = base / "lsposed-module-ci" / REVISION
        if not location.exists():
            checkout(location)
    location = location.resolve(strict=True)
    revision = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=location, text=True).strip()
    if (
        revision != REVISION
        or not (location / "module_ci/__init__.py").is_file()
        or os.getenv("FRAMEWORK_SHA", REVISION) != REVISION
    ):
        raise RuntimeError("LSPosedModuleCI revision differs from the pinned workflow")
    if subprocess.check_output(
        ["git", "status", "--porcelain", "--untracked-files=all", "--", "module_ci"], cwd=location
    ):
        raise RuntimeError("Shared module CI tools must be a clean checkout")
    return location


def shared(name):
    source = directory()
    if str(source) not in sys.path:
        sys.path.insert(0, str(source))
    module = importlib.import_module("module_ci." + name)
    if not Path(module.__file__).resolve().is_relative_to(source / "module_ci"):
        raise RuntimeError("Shared module CI tools loaded from a different checkout")
    return module


if __name__ == "__main__":
    print(directory())
