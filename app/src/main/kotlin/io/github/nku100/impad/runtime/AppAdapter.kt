package io.github.nku100.impad.runtime

import android.content.Context

interface AppAdapter {
    val compatibilityPolicy: io.github.nku100.impad.compat.AppCompatibilityPolicy
    val packageName: String get() = compatibilityPolicy.packageName
    val classLoaderReadyEvent: String get() = "qfix_ready"
    fun acceptsProcess(processName: String?): Boolean
    fun prepareClassLoader(
        loader: ClassLoader,
        registrar: HookRegistrar,
        onLaterReady: () -> Unit = {},
        onReady: (Context, ClassLoader) -> Unit,
    ) {
        error("${compatibilityPolicy.appId} does not provide a rule class-loader bridge")
    }
}

fun interface ModuleLog {
    fun write(priority: Int, message: String, error: Throwable?)
}
