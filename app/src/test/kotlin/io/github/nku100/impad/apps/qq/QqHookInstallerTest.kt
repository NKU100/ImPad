package io.github.nku100.impad.apps.qq

import android.content.Context
import io.github.nku100.impad.runtime.HookCall
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFailsWith

class QqHookInstallerTest {
    enum class Device { PHONE, TABLET }
    enum class WrongDevice { PHONE }

    class Fixture {
        companion object {
            @JvmStatic fun device(@Suppress("UNUSED_PARAMETER") context: Context): Device = Device.PHONE
            @JvmStatic fun wrong(@Suppress("UNUSED_PARAMETER") context: Context): WrongDevice = WrongDevice.PHONE
            @JvmStatic fun noContext(): Device = Device.PHONE
        }

        fun instance(@Suppress("UNUSED_PARAMETER") context: Context): Device = Device.PHONE
    }

    @Test
    fun missingTabletEnumAndWrongMethodShapesFailBeforeRegistration() {
        for (method in listOf(
            Fixture::class.java.getDeclaredMethod("wrong", Context::class.java),
            Fixture::class.java.getDeclaredMethod("noContext"),
            Fixture::class.java.getDeclaredMethod("instance", Context::class.java),
        )) {
            assertFailsWith<IllegalArgumentException> { QqHookInstaller.prepareBound(method) }
        }
    }

    @Test
    fun boundGetterReturnsTheTabletConstantWithoutCallingTheOriginal() {
        val method = Fixture::class.java.getDeclaredMethod("device", Context::class.java)
        val spec = QqHookInstaller.prepareBound(method)
        assertEquals("impad_qq_device_type", spec.id)
        assertEquals(Device.TABLET, spec.callback.intercept(HookCall(null, emptyArray()) { error("original called") }))
    }
}
