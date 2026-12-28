"""Compatibility import for the pinned LSPosedModuleCI implementation."""
import sys

from scripts.ci.framework import shared

implementation = shared('adaptation_summary')
sys.modules[__name__] = implementation
