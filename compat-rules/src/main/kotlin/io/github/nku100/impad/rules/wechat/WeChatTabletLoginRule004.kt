package io.github.nku100.impad.rules.wechat

import io.github.nku100.impad.compat.rules.HookPhase
import io.github.nku100.impad.compat.rules.MethodShape
import io.github.nku100.impad.compat.rules.RecognitionResult
import io.github.nku100.impad.compat.rules.RecognizedPlan
import io.github.nku100.impad.compat.rules.ResolvedPlan
import io.github.nku100.impad.compat.rules.ResolvedTarget
import io.github.nku100.impad.compat.rules.RuleDefinition
import io.github.nku100.impad.compat.rules.RuleRef
import io.github.nku100.impad.compat.rules.RuleResolution
import io.github.nku100.impad.compat.rules.VersionBinding
import io.github.nku100.impad.rules.AnalysisIncompleteException
import io.github.nku100.impad.rules.HookRoleContract
import io.github.nku100.impad.rules.MethodQuery
import io.github.nku100.impad.rules.RecognitionContext
import io.github.nku100.impad.rules.RuleInstruction
import io.github.nku100.impad.rules.RuleInstructionReference
import io.github.nku100.impad.rules.RuleMethod
import io.github.nku100.impad.rules.RuleMethodReference
import io.github.nku100.impad.rules.RuleCatalog
import io.github.nku100.impad.rules.RuleQuery
import io.github.nku100.impad.rules.RuleSession
import io.github.nku100.impad.rules.RuleStrategyContract
import io.github.nku100.impad.rules.SemanticRuleQuery

/** The cached tablet wrapper and instance based alternate-device entry introduced in WeChat 8.0.81. */
object WeChatTabletLoginRule004 : SemanticRuleQuery, RuleQuery {
    override val id = RECOGNIZER_ID

    override val definition = RuleDefinition(
        RULE_ID,
        STRATEGY_ID,
        setOf("tablet", "login"),
    )

    override fun resolve(session: RuleSession): RuleResolution {
        val paths = completePaths(session) { true }
        val tabletTargets = paths.map { it.wrapper }.distinctBy { it.descriptor }
        val loginTargets = paths.map { it.login }.distinctBy { it.descriptor }
        val counts = linkedMapOf("tablet" to tabletTargets.size, "login" to loginTargets.size)
        if (counts.values.any { it > 1 }) return RuleResolution.Ambiguous(
            counts,
            listOf("Multiple complete WeChat cached tablet and alternate-device paths matched"),
        )
        if (counts.values.any { it == 0 }) return RuleResolution.Missing(
            counts,
            listOf("A complete WeChat cached tablet and alternate-device path was not found"),
        )
        return RuleResolution.Unique(
            ResolvedPlan(
                definition.ref,
                mapOf("tablet" to tabletTargets.single().toTarget(), "login" to loginTargets.single().toTarget()),
            ),
            counts,
        )
    }

    val tinkerCatalog: RuleCatalog by lazy {
        val base = WeChatTabletLoginRule.catalog
        RuleCatalog(
            appId = base.appId,
            queries = base.queries + this,
            bindings = base.bindings.map { binding ->
                if (binding.ruleId == WeChatTabletLoginRule002.definition.ruleId) binding.copy(max = 3199)
                else binding
            } + listOf(
                VersionBinding(WeChatTabletLoginRule003.definition.ruleId, 3200, 3239),
                VersionBinding(RULE_ID, 3240, null),
            ),
            strategyIds = base.strategyIds + STRATEGY_ID,
            policy = base.policy,
        )
    }

    override fun recognize(context: RecognitionContext): RecognitionResult {
        val plans = mutableListOf<RecognizedPlan>()
        try {
            context.snapshot.metadata.resolutionOrder().forEach { namespace ->
                context.session.inNamespace(namespace).use { session ->
                    completePaths(session, context::isVisibleFromReady).forEach { path ->
                        val cache = WeChatTabletCacheField.resolve(session, path.decision) ?: return@forEach
                        val monitor = WeChatTabletMonitor.extract(
                            path.decision.descriptor,
                            session.readInstructions(path.wrapper),
                        ) ?: return@forEach
                        plans += context.plan(
                            SEMANTIC_STRATEGY_ID,
                            mapOf("inner" to path.decision, "tablet" to path.wrapper, "login" to path.login),
                            listOf("Cached model and width decision reaches the alternate-device entry from MobileInputUI"),
                            mapOf("inner" to mapOf(
                                "policy" to "cache_true_after",
                                "cacheField" to cache.descriptor,
                                "monitorField" to monitor,
                            )),
                            mapOf("wrapperMode" to "aggregate"),
                        )
                    }
                }
            }
        } catch (incomplete: AnalysisIncompleteException) {
            return RecognitionResult.Incomplete(
                incomplete.message?.takeIf(String::isNotBlank) ?: "WeChat alternate-device path analysis incomplete",
                plans,
            )
        }
        return if (plans.isEmpty()) RecognitionResult.NoMatch(listOf("No complete cached tablet and alternate-device path"))
        else RecognitionResult.Plans(plans)
    }

    private fun completePaths(
        session: RuleSession,
        visibleFromReady: (RuleMethod) -> Boolean,
    ): List<WeChatCandidatePath> {
        val paths = mutableListOf<WeChatCandidatePath>()
        val decisions = WeChatTabletLoginRule002.candidateDecisionMethods(session)
        for (decision in decisions) {
            if (!visibleFromReady(decision)) continue
            val decisionReference = decision.invocationReference()
            val cache = WeChatTabletCacheField.resolve(session, decision) ?: continue
            val wrappers = session.findMethods(
                MethodQuery(
                    declaredClass = decision.className,
                    parameterTypes = emptyList(),
                    returnType = BOOLEAN,
                    staticOnly = true,
                ),
            ).filter { wrapper ->
                wrapper.invokes.count { it.matches(decision) } == 1 &&
                    visibleFromReady(wrapper) &&
                    wrapperForwardsDecision(session.readInstructions(wrapper), decisionReference) &&
                    WeChatTabletMonitor.extract(decision.descriptor, session.readInstructions(wrapper)) != null
            }
            for (wrapper in wrappers) {
                val wrapperReference = wrapper.invocationReference()
                val logins = session.findMethods(
                    MethodQuery(requiredStrings = setOf(LOGIN_TRACE_METHOD), returnType = VOID),
                ).filter { login -> isAlternateDeviceEntry(session, login, wrapper) }
                for (login in logins) {
                    if (!visibleFromReady(login)) continue
                    val alternateGates = login.invokes.filter { it.isAlternateGate(wrapper) }
                        .map { RuleInstructionReference(it.className, it.name, it.parameterTypes, it.returnType) }
                        .toSet()
                    val callers = session.findMethods(
                        MethodQuery(
                            declaredClass = MOBILE_INPUT_UI,
                            parameterTypes = listOf(BUNDLE),
                            returnType = VOID,
                        ),
                    ).filter { caller ->
                        caller.methodName() == ON_CREATE && visibleFromReady(caller) &&
                            session.resolvesInvocation(caller, login) &&
                            isGuardedByTabletWrapper(
                                session.readInstructions(caller), wrapperReference, alternateGates, login.invocationReference(),
                            )
                    }
                    if (callers.isNotEmpty() && cache.decisionDescriptor == decision.descriptor) {
                        paths += WeChatCandidatePath(decision, wrapper, login)
                    }
                }
            }
        }
        return paths.distinctBy { Triple(it.decision.descriptor, it.wrapper.descriptor, it.login.descriptor) }
    }

    private fun isAlternateDeviceEntry(session: RuleSession, method: RuleMethod, wrapper: RuleMethod): Boolean {
        if (method.isStatic || method.returnType != VOID || method.parameterTypes.size != 3 ||
            method.parameterTypes[0] != VIEW || method.parameterTypes[1] in PRIMITIVE_TYPES ||
            method.parameterTypes[2] != RUNNABLE ||
            !method.strings.containsAll(setOf(LOGIN_TRACE_OWNER, LOGIN_TRACE_METHOD))) return false

        val callsWrapper = method.invokes.count { it.matches(wrapper) } == 1
        val usesAlternateGate = method.invokes.any { it.isAlternateGate(wrapper) }
        val viewVisibility = method.invokes.any {
            it.className == VIEW && it.name == SET_VISIBILITY &&
                it.parameterTypes == listOf(INT) && it.returnType == VOID
        }
        val lifecycleWork = method.invokes.any {
            it.className == LIFECYCLE_SCOPE && it.name == CONSTRUCTOR
        }
        val callbackPath = method.invokes.any {
            it.className == RUNNABLE && it.name == RUN && it.parameterTypes.isEmpty() && it.returnType == VOID
        }
        return callsWrapper && usesAlternateGate && viewVisibility && lifecycleWork && callbackPath &&
            WeChatLoginControlFlow.controlsVisibility(session.readInstructions(method), wrapper.invocationReference())
    }

    private fun RuleMethodReference.isAlternateGate(wrapper: RuleMethod): Boolean =
        className == wrapper.className && parameterTypes.isEmpty() &&
            returnType == BOOLEAN && name != wrapper.methodName()

    private fun isGuardedByTabletWrapper(
        instructions: List<RuleInstruction>,
        wrapper: RuleInstructionReference,
        alternateGates: Set<RuleInstructionReference>,
        login: RuleInstructionReference,
    ): Boolean {
        val byAddress = instructions.withIndex().associate { it.value.codeAddress to it.index }
        fun booleanBranch(index: Int): Pair<Int, Int>? {
            val result = instructions.getOrNull(index + 1)?.takeIf { it.opcode == MOVE_RESULT } ?: return null
            val branch = instructions.getOrNull(index + 2) ?: return null
            if (result.registerA == null || branch.registerA != result.registerA) return null
            val target = branch.branchTarget?.let(byAddress::get) ?: return null
            val fallthrough = index + 3
            return when (branch.opcode) {
                "IF_NEZ" -> target to fallthrough
                "IF_EQZ" -> fallthrough to target
                else -> null
            }
        }
        return instructions.indices.any { index ->
            val call = instructions[index]
            if (call.opcode != INVOKE_STATIC || call.methodReference != wrapper) return@any false
            val (tablet, phone) = booleanBranch(index) ?: return@any false
            if (reachesCall(instructions, byAddress, tablet, login) != true) return@any false
            if (reachesCall(instructions, byAddress, phone, login) == false) return@any true

            // In 3240 the phone branch can reach the entry through a second gate used by the login method.
            val alternate = instructions.getOrNull(phone) ?: return@any false
            if (alternate.opcode != INVOKE_STATIC || alternate.methodReference !in alternateGates) return@any false
            val (alternateEnabled, bothDisabled) = booleanBranch(phone) ?: return@any false
            tablet == alternateEnabled &&
                reachesCall(instructions, byAddress, bothDisabled, login) == false
        }
    }

    private fun reachesCall(
        instructions: List<RuleInstruction>,
        byAddress: Map<Int, Int>,
        start: Int,
        target: RuleInstructionReference,
    ): Boolean? {
        val pending = ArrayDeque<Int>()
        val visited = mutableSetOf<Int>()
        var incomplete = false
        pending.add(start)
        while (pending.isNotEmpty()) {
            val index = pending.removeFirst()
            if (!visited.add(index)) continue
            val instruction = instructions.getOrNull(index) ?: return null
            if (instruction.methodReference == target) return true
            when {
                instruction.opcode.startsWith("RETURN") || instruction.opcode == THROW -> Unit
                instruction.opcode.startsWith("GOTO") -> {
                    val branch = instruction.branchTarget?.let(byAddress::get) ?: return null
                    pending.add(branch)
                }
                instruction.opcode.startsWith("IF_") -> {
                    val branch = instruction.branchTarget?.let(byAddress::get) ?: return null
                    pending.add(branch)
                    pending.add(index + 1)
                }
                instruction.opcode.contains("SWITCH") -> incomplete = true
                else -> pending.add(index + 1)
            }
        }
        return if (incomplete) null else false
    }

    private fun wrapperForwardsDecision(
        instructions: List<RuleInstruction>,
        target: RuleInstructionReference,
    ): Boolean {
        val calls = instructions.withIndex().filter { it.value.opcode == INVOKE_STATIC && it.value.methodReference == target }
        val call = calls.singleOrNull() ?: return false
        val result = instructions.getOrNull(call.index + 1)?.takeIf { it.opcode == MOVE_RESULT } ?: return false
        var aliases = mutableSetOf(result.registerA ?: return false)
        var index = call.index + 2
        val visited = mutableSetOf<Int>()
        while (visited.add(index)) {
            val instruction = instructions.getOrNull(index) ?: return false
            when {
                instruction.opcode == NOP || instruction.opcode == MONITOR_EXIT -> index++
                instruction.opcode in MOVE_OPCODES -> {
                    val destination = instruction.registerA ?: return false
                    val source = instruction.registerB ?: return false
                    if (source in aliases) aliases.add(destination) else aliases.remove(destination)
                    index++
                }
                instruction.opcode.startsWith("GOTO") -> {
                    index = instruction.branchTarget?.let { targetAddress ->
                        instructions.indexOfFirst { it.codeAddress == targetAddress }
                    }?.takeIf { it >= 0 } ?: return false
                }
                instruction.opcode == RETURN -> return instruction.registerA?.let(aliases::contains) == true
                else -> return false
            }
        }
        return false
    }

    private fun RuleMethodReference.matches(method: RuleMethod): Boolean =
        className == method.className && name == method.methodName() &&
            parameterTypes == method.parameterTypes && returnType == method.returnType

    private fun RuleMethod.methodName(): String = descriptor.substringAfter("->", "").substringBefore('(')

    private fun RuleMethod.toTarget() = ResolvedTarget(
        descriptor = descriptor,
        shape = MethodShape(parameterTypes, returnType, isStatic),
    )

    private data class WeChatCandidatePath(val decision: RuleMethod, val wrapper: RuleMethod, val login: RuleMethod)

    private const val RECOGNIZER_ID = "wechat_tablet_login_structures_004"
    const val RULE_ID = "wechat_tablet_login_004"
    const val STRATEGY_ID = "wechat_tablet_login_behavior_004"
    private const val SEMANTIC_STRATEGY_ID = "wechat_tablet_login_callbacks"
    private const val BUILD = "android.os.Build"
    private const val BUNDLE = "android.os.Bundle"
    private const val BOOLEAN = "boolean"
    private const val INT = "int"
    private const val VOID = "void"
    private const val VIEW = "android.view.View"
    private const val RUNNABLE = "java.lang.Runnable"
    private const val LIFECYCLE_SCOPE = "com.tencent.mm.sdk.coroutines.LifecycleScope"
    private const val LOGIN_TRACE_OWNER = "com/tencent/mm/plugin/account/model/LoginUtil\$Companion"
    private const val LOGIN_TRACE_METHOD = "updateLoginAsExdevice"
    private const val MOBILE_INPUT_UI = "com.tencent.mm.plugin.account.ui.MobileInputUI"
    private const val ON_CREATE = "onCreate"
    private const val SET_VISIBILITY = "setVisibility"
    private const val RUN = "run"
    private const val CONSTRUCTOR = "<init>"
    private const val INVOKE_STATIC = "INVOKE_STATIC"
    private const val MOVE_RESULT = "MOVE_RESULT"
    private const val NOP = "NOP"
    private const val MONITOR_EXIT = "MONITOR_EXIT"
    private const val RETURN = "RETURN"
    private const val THROW = "THROW"
    private val PRIMITIVE_TYPES = setOf("boolean", "byte", "char", "short", "int", "long", "float", "double")
    private val MOVE_OPCODES = setOf("MOVE", "MOVE_FROM16", "MOVE_16")
}
