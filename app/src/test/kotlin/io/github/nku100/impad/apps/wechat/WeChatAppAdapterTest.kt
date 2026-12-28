package io.github.nku100.impad.apps.wechat

import android.content.Context
import android.content.ContextWrapper
import com.tencent.tinker.loader.app.TinkerApplication
import io.github.nku100.impad.runtime.HookCall
import io.github.nku100.impad.runtime.HookCallback
import io.github.nku100.impad.runtime.HookRegistrar
import io.github.nku100.impad.runtime.HookRegistration
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertSame
import kotlin.test.assertTrue

class WeChatAppAdapterTest {
    @Test
    fun acceptsOnlyTheMainWeChatProcessAndUsesTinkerReady() {
        val adapter = WeChatAppAdapter()
        assertTrue(adapter.acceptsProcess("com.tencent.mm"))
        assertFalse(adapter.acceptsProcess("com.tencent.mm:tools"))
        assertFalse(adapter.acceptsProcess("com.tencent.mmx"))
        assertFalse(adapter.acceptsProcess(null))
        assertEquals("tinker_ready", adapter.classLoaderReadyEvent)
    }

    @Test
    fun deliversTheApplicationLoaderOnlyAfterTinkerAttachReturns() {
        val adapter = WeChatAppAdapter()
        val loader = javaClass.classLoader!!
        val application = TinkerApplication(loader)
        val contextLoader = object : ClassLoader(loader) {}
        val context = object : ContextWrapper(null) {
            override fun getClassLoader(): ClassLoader = contextLoader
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

        adapter.prepareClassLoader(loader, registrar, onLaterReady = { laterReadyCalls++ }) { readyContextValue, readyLoaderValue ->
            assertTrue(attached)
            readyContext = readyContextValue
            readyLoader = readyLoaderValue
        }
        val result = callbacks.getValue("impad_wechat_tinker_bootstrap").intercept(
            HookCall(application, arrayOf(context, 0L, 0L)) { attached = true; "attached" },
        )

        assertEquals("attached", result)
        assertSame(context, readyContext)
        assertSame(loader, readyLoader)
        callbacks.getValue("impad_wechat_tinker_bootstrap").intercept(
            HookCall(application, arrayOf(context, 0L, 0L)) { "later" },
        )
        assertEquals(1, laterReadyCalls)
    }
}
