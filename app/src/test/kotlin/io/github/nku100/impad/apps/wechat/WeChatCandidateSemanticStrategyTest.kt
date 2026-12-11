package io.github.nku100.impad.apps.wechat

import android.view.View
import io.github.nku100.impad.compat.rules.CompletePlan
import io.github.nku100.impad.compat.rules.MethodShape
import io.github.nku100.impad.compat.rules.PlanHook
import io.github.nku100.impad.compat.rules.ResolvedPlan
import io.github.nku100.impad.compat.rules.ResolvedTarget
import io.github.nku100.impad.compat.rules.RuleRef
import io.github.nku100.impad.compat.rules.TargetCodeSource
import io.github.nku100.impad.runtime.SemanticHookStrategies
import io.github.nku100.impad.rules.SemanticAppCatalogs
import java.lang.reflect.Method
import java.lang.reflect.Modifier
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertSame
import kotlin.test.assertTrue

class WeChatCandidateSemanticStrategyTest {
    class RuleTargets {
        companion object {
            @JvmField var cached: Boolean? = null
            @JvmField var lock: Any = Any()

            @JvmStatic fun decision(@Suppress("UNUSED_PARAMETER") environment: String): Boolean = false
        }

        fun tablet(): Boolean = false
        fun login(@Suppress("UNUSED_PARAMETER") view: View) = Unit
    }

    @Test
    fun candidateRuleUsesItsExplicitCompleteCallbackStrategy() {
        val catalog = SemanticAppCatalogs.forApp("wechat")
        val strategy = catalog.strategies.single { it.id == "wechat_tablet_login_callbacks" }
        val methods = mapOf(
            "inner" to RuleTargets::class.java.getDeclaredMethod("decision", String::class.java),
            "tablet" to RuleTargets::class.java.getDeclaredMethod("tablet"),
            "login" to RuleTargets::class.java.getDeclaredMethod("login", View::class.java),
        )
        val owner = RuleTargets::class.java.name.replace('.', '/')
        val source = TargetCodeSource("ready", 0, "a".repeat(64))
        val hooks = strategy.roles.map { role ->
            val method = methods.getValue(role.role)
            val configuration = if (role.role == "inner") role.configuration + mapOf(
                "cacheField" to "L$owner;->cached:Ljava/lang/Boolean;",
                "monitorField" to "L$owner;->lock:Ljava/lang/Object;",
            ) else role.configuration
            PlanHook(role.role, method.descriptor(), method.shape(), source, role.phase, configuration)
        }
        val plan = CompletePlan(
            "b".repeat(64), catalog.contractId, catalog.contractRevision,
            strategy.id, strategy.revision, hooks,
        )

        val prepared = SemanticHookStrategies().prepare(plan, methods)
        assertEquals(listOf("wechat_inner_after", "wechatpad_tablet", "wechatpad_login"), prepared.map { it.id })
        assertSame(methods.getValue("tablet"), prepared[1].method)
        assertSame(methods.getValue("login"), prepared[2].method)
    }

    @Test
    fun immutableCandidateRuleUsesItsExplicitInstallerStrategy() {
        val methods = mapOf(
            "tablet" to RuleTargets::class.java.getDeclaredMethod("tablet"),
            "login" to RuleTargets::class.java.getDeclaredMethod("login", View::class.java),
        )
        val plan = ResolvedPlan(
            RuleRef("wechat_tablet_login_004", "wechat_tablet_login_behavior_004"),
            methods.mapValues { (_, method) -> ResolvedTarget(method.descriptor(), method.shape()) },
        )

        assertTrue(WeChatHookInstaller.supports(plan))
    }

    private fun Method.shape() = MethodShape(
        parameterTypes.map(Class<*>::getName), returnType.name, Modifier.isStatic(modifiers),
    )

    private fun Method.descriptor(): String =
        "L${declaringClass.name.replace('.', '/')};->$name(${parameterTypes.joinToString("") { it.descriptor() }})${returnType.descriptor()}"

    private fun Class<*>.descriptor(): String = when {
        this == java.lang.Void.TYPE -> "V"
        this == java.lang.Boolean.TYPE -> "Z"
        this == java.lang.Integer.TYPE -> "I"
        else -> "L${name.replace('.', '/')};"
    }
}
