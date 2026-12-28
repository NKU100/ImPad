package io.github.nku100.impad.apps.wecom

import android.content.Context
import android.content.ContextWrapper
import io.github.nku100.impad.runtime.HookCall
import io.github.nku100.impad.runtime.HookCallback
import io.github.nku100.impad.runtime.HookRegistrar
import io.github.nku100.impad.runtime.HookRegistration
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertSame
import kotlin.test.assertTrue
import org.junit.jupiter.api.Test

class WeComAppAdapterTest {
    @Test
    fun acceptsTheMainAndAllPackageScopedProcessesOnly() {
        val adapter = WeComAppAdapter()

        assertTrue(adapter.acceptsProcess("com.tencent.wework"))
        assertTrue(adapter.acceptsProcess("com.tencent.wework:wemeet"))
        assertTrue(adapter.acceptsProcess("com.tencent.wework:push"))
        assertTrue(adapter.acceptsProcess("com.tencent.wework:wxa_container0"))
        assertFalse(adapter.acceptsProcess("com.tencent.weworkx"))
        assertFalse(adapter.acceptsProcess(null))
    }

    @Test
    fun deliversTheApplicationLoaderOnlyAfterTinkerAttachReturns() {
        val adapter = WeComAppAdapter()
        val loader = javaClass.classLoader!!
        val application = com.tencent.tinker.loader.app.TinkerApplication(loader)
        val attachContextLoader = object : ClassLoader(loader) {}
        val attachContext = object : ContextWrapper(null) {
            override fun getClassLoader(): ClassLoader = attachContextLoader
        }
        val callbacks = mutableMapOf<String, HookCallback>()
        val registrar = HookRegistrar { _, id, callback ->
            callbacks[id] = callback
            HookRegistration { callbacks.remove(id) }
        }
        var attached = false
        var readyContext: Context? = null
        var readyLoader: ClassLoader? = null
        var laterReadyCalls = 0

        adapter.prepareClassLoader(loader, registrar, onLaterReady = { laterReadyCalls++ }) { context, contextLoader ->
            assertTrue(attached)
            readyContext = context
            readyLoader = contextLoader
        }

        assertEquals(setOf("impad_wecom_tinker_bootstrap"), callbacks.keys)
        val originalResult = callbacks.getValue("impad_wecom_tinker_bootstrap").intercept(
            HookCall(application, arrayOf(attachContext, 0L, 0L)) { attached = true; "attached" },
        )

        assertEquals("attached", originalResult)
        assertSame(attachContext, readyContext)
        assertSame(loader, readyLoader)
        assertEquals("tinker_ready", adapter.classLoaderReadyEvent)
        callbacks.getValue("impad_wecom_tinker_bootstrap").intercept(
            HookCall(application, arrayOf(attachContext, 0L, 0L)) { "later" },
        )
        assertEquals(1, laterReadyCalls)
    }
}
