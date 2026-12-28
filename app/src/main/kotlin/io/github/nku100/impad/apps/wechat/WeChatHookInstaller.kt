package io.github.nku100.impad.apps.wechat

import io.github.nku100.impad.runtime.HookCallback
import io.github.nku100.impad.runtime.HookSpec
import java.lang.reflect.Method

internal object WeChatHookInstaller {
    fun prepareBound(methods: Map<String, Method>, callbacks: WeChatHookCallbacks) = listOf(
        HookSpec(methods.getValue("tablet"), "wechatpad_tablet", HookCallback(callbacks::tabletDetection)),
        HookSpec(methods.getValue("login"), "wechatpad_login", HookCallback(callbacks::loginEntry)),
    )
}
