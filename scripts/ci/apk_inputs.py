"""Compatibility import for the pinned LSPosedModuleCI implementation."""
import sys

from scripts.ci.framework import shared

implementation = shared('apk_inputs')
sys.modules[__name__] = implementation
