"""Compatibility import for the pinned LSPosedModuleCI implementation."""
import sys

if __package__:
    from scripts.ci.framework import shared
else:
    from framework import shared

implementation = shared('codex_observation')
if __name__ == '__main__':
    implementation.main()
sys.modules[__name__] = implementation
