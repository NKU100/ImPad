package io.github.nku100.impad.apps.wechat

import android.content.Context
import io.github.nku100.impad.compat.apps.wechat.WeChatCompatibilityPolicy
import io.github.nku100.impad.runtime.AppAdapter
import io.github.nku100.impad.runtime.HookRegistrar
import io.github.nku100.impad.runtime.TinkerClassLoaderBridge

class WeChatAppAdapter : AppAdapter {
    override val compatibilityPolicy = WeChatCompatibilityPolicy.policy
    override val classLoaderReadyEvent: String = "tinker_ready"

    override fun acceptsProcess(processName: String?): Boolean = processName == packageName

    override fun prepareClassLoader(
        loader: ClassLoader,
        registrar: HookRegistrar,
        onLaterReady: () -> Unit,
        onReady: (Context, ClassLoader) -> Unit,
    ) {
        TinkerClassLoaderBridge(registrar).installMonitoredWithContext(
            loader,
            WECHAT_TINKER_HOOK_ID,
            onReady = onReady,
            onLaterReady = onLaterReady,
        )
    }

    private companion object {
        const val WECHAT_TINKER_HOOK_ID = "impad_wechat_tinker_bootstrap"
    }
}
