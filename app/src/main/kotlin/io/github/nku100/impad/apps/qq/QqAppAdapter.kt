package io.github.nku100.impad.apps.qq

import android.content.Context
import io.github.nku100.impad.compat.apps.qq.QqCompatibilityPolicy
import io.github.nku100.impad.runtime.AppAdapter
import io.github.nku100.impad.runtime.HookRegistrar
import io.github.nku100.impad.runtime.PostAttachClassLoaderBridge

class QqAppAdapter : AppAdapter {
    override val compatibilityPolicy = QqCompatibilityPolicy.policy

    override fun acceptsProcess(processName: String?): Boolean = processName == "$packageName:MSF"

    override fun prepareClassLoader(
        loader: ClassLoader,
        registrar: HookRegistrar,
        onLaterReady: () -> Unit,
        onReady: (Context, ClassLoader) -> Unit,
    ) {
        val application = loader.loadClass("com.tencent.common.app.QFixApplicationImplProxy")
        val attach = application.getDeclaredMethod("attachBaseContext", Context::class.java)
        PostAttachClassLoaderBridge(registrar).installMonitoredWithContext(
            attach,
            "impad_qq_classloader_bootstrap",
            onReady = onReady,
            onLaterReady = onLaterReady,
        )
    }
}
