package io.github.nku100.impad.apps.qq

import io.github.nku100.impad.runtime.HookCallback
import io.github.nku100.impad.runtime.HookSpec
import java.lang.reflect.Method
import java.lang.reflect.Modifier

internal object QqHookInstaller {
    fun prepareBound(deviceType: Method): HookSpec {
        require(Modifier.isStatic(deviceType.modifiers) && deviceType.returnType.isEnum &&
            deviceType.parameterTypes.contentEquals(arrayOf(android.content.Context::class.java))) {
            "QQ device type Getter must be static, accept Context, and return an enum"
        }
        val tablet = requireNotNull(deviceType.returnType.enumConstants?.singleOrNull {
            (it as? Enum<*>)?.name == "TABLET"
        }) { "QQ device enum must contain exactly one TABLET value" }
        return HookSpec(deviceType, "impad_qq_device_type", HookCallback { tablet })
    }
}
