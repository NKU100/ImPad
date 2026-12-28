package io.github.nku100.impad.apps.wecom

import android.content.Context
import io.github.nku100.impad.compat.apps.wecom.WeComCompatibilityPolicy
import io.github.nku100.impad.runtime.AppAdapter
import io.github.nku100.impad.runtime.HookRegistrar
import io.github.nku100.impad.runtime.TinkerClassLoaderBridge

class WeComAppAdapter : AppAdapter {
    override val compatibilityPolicy = WeComCompatibilityPolicy.policy
    override val classLoaderReadyEvent: String = "tinker_ready"

    override fun acceptsProcess(processName: String?): Boolean =
        processName == packageName || processName?.startsWith("$packageName:") == true

    override fun prepareClassLoader(
        loader: ClassLoader,
        registrar: HookRegistrar,
        onLaterReady: () -> Unit,
        onReady: (Context, ClassLoader) -> Unit,
    ) {
        TinkerClassLoaderBridge(registrar).installMonitoredWithContext(
            loader,
            "impad_wecom_tinker_bootstrap",
            onReady = onReady,
            onLaterReady = onLaterReady,
        )
    }
}
