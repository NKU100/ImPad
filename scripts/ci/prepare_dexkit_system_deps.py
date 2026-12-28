"""Compatibility import for the pinned LSPosedModuleCI implementation."""
import sys
import runpy

if __package__:
    from scripts.ci.framework import shared
else:
    from framework import shared

implementation = shared('prepare_dexkit_system_deps')
if __name__ == '__main__':
    runpy.run_path(implementation.__file__, run_name='__main__')
sys.modules[__name__] = implementation
