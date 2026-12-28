"""Compatibility import for the pinned LSPosedModuleCI implementation."""
import sys

from scripts.ci.framework import shared

implementation = shared('codex_session_checkpoint')
if __name__ == '__main__':
    implementation.main()
sys.modules[__name__] = implementation
