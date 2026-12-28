"""ImPad-specific workspace tools, prompt and independent patch verification."""

import json

from scripts.ci.adb_relay import DeviceRelay
from scripts.ci.codex_sandbox import runtime_tools


def verify(directory):
    from scripts.ci.codex_adaptation import validate

    validate(directory)
    state = json.loads((directory / "state.json").read_text())
    if state.get("runtime"):
        from scripts.ci.runtime_adaptation import verify_runtime

        verify_runtime(directory)


def runtime_objective(state):
    objective = ""
    if state.get("runtime"):
        if state.get("appId", state.get("report", {}).get("appId")) == "qq":
            objective += "\nThis Goal requires independent QQ request identity smoke: the exact APK must naturally send a trusted security command with its Manifest phone AppID when the module is disabled and tablet AppID when enabled. Do not call or register an AppID Getter as an acceptance point. The trusted controller owns socket capture, protocol decoding and acceptance criteria. No account authentication is required or verified. Run impad-smoke for guarded host-side request identity acceptance; ordinary model-side ADB shell requests cannot host the fixed capture."
        else:
            objective += "\nThis Goal requires ReDroid verification of installed hooks and the application-policy-specific tablet login entry and stable login page."
        objective += " Use adb to debug the disposable ReDroid described in work/analysis/runtime-device.json. Static success alone is insufficient. Screenshots and runtime logs from rejected turns will be placed under work/analysis/runtime."
    return objective
