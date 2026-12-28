package io.github.nku100.impad.apps.wecom

import io.github.nku100.impad.runtime.HookCallback
import io.github.nku100.impad.runtime.HookSpec
import java.lang.reflect.Method

internal object WeComHookInstaller {
    private const val DEVICE_TYPE_HOOK_ID = "impad_wecom_device_type"
    private const val APPLICATION_PAD_HOOK_ID = "impad_wecom_app_pad"
    private const val SERVICE_PAD_HOOK_ID = "impad_wecom_service_pad"

    fun prepareBound(methods: Map<String, Method>, callbacks: WeComHookCallbacks) = listOf(
        HookSpec(methods.getValue("device_type"), DEVICE_TYPE_HOOK_ID, HookCallback(callbacks::deviceType)),
        HookSpec(methods.getValue("app_pad"), APPLICATION_PAD_HOOK_ID, HookCallback(callbacks::applicationIsPad)),
        HookSpec(methods.getValue("service_pad"), SERVICE_PAD_HOOK_ID, HookCallback(callbacks::serviceIsPad)),
    )
}
