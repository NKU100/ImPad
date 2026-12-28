"""Expose only clean adaptation inputs and tool dependencies to the model server."""

import shutil
import sys
from pathlib import Path


def prepare_analysis_java(tools, env):
    real_home = (
        Path(env["IMPAD_REAL_JAVA"]).parent.parent if env.get("IMPAD_REAL_JAVA") else Path(env["JAVA_HOME"])
    ).resolve()

    def link(source, target):
        if target.is_symlink() and target.resolve() == source.resolve():
            return
        target.symlink_to(source, target_is_directory=source.is_dir())

    shadow = tools / "java-home"
    (shadow / "bin").mkdir(parents=True, exist_ok=True)
    for entry in real_home.iterdir():
        if entry.name != "bin":
            link(entry, shadow / entry.name)
    for entry in (real_home / "bin").iterdir():
        if entry.name != "java":
            link(entry, shadow / "bin" / entry.name)
    launcher = tools / "bin" / "java"
    launcher.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(Path(__file__).with_name("java-analysis.py"), launcher)
    launcher.chmod(0o755)
    link(launcher, shadow / "bin" / "java")
    env["IMPAD_REAL_JAVA"] = str(real_home / "bin" / "java")
    env["IMPAD_JAVA_LOCK"] = str(Path(env["IMPAD_JADX_LOCK"]).with_name("java-analysis.lock"))
    env["JAVA_HOME"] = str(shadow)


def runtime_tools(directory, env):
    workspace = directory / "checkout"
    for suffix in ("JADX_HEAP", "JADX_LOCK", "DEBUG_KEYSTORE"):
        if env.get("MODULE_CI_" + suffix):
            key = "WECHATPAD_DEBUG_KEYSTORE" if suffix == "DEBUG_KEYSTORE" else "IMPAD_" + suffix
            env[key] = env["MODULE_CI_" + suffix]
    tools = directory / "device-tools"
    (tools / "bin").mkdir(parents=True, exist_ok=True)
    wrapper = tools / "bin/adb"
    shutil.copyfile(Path(__file__).with_name("adb-device.sh"), wrapper)
    shutil.copyfile(Path(__file__).with_name("adb_relay_client.py"), tools / "bin/adb_relay_client.py")
    wrapper.chmod(0o755)
    builder = tools / "bin/impad-build"
    shutil.copyfile(Path(__file__).with_name("host-build.sh"), builder)
    builder.chmod(0o755)
    prepare_analysis_java(tools, env)
    if env.get("APP_ID") == "qq":
        smoke = tools / "bin/impad-smoke"
        shutil.copyfile(Path(__file__).with_name("host-runtime.sh"), smoke)
        smoke.chmod(0o755)
    env["IMPAD_ADB_RELAY"] = str(workspace / "work/analysis/adb-relay")
    return tools


def model_command(directory, env, command):
    from scripts.ci.framework import shared

    return shared("codex_sandbox").model_command(directory, env, command)
