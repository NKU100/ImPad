"""Compatibility import for the pinned LSPosedModuleCI implementation."""
import sys

from scripts.ci.framework import shared

implementation = shared('download_url')
sys.modules[__name__] = implementation
