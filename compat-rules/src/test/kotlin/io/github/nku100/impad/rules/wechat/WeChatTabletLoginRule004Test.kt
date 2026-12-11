package io.github.nku100.impad.rules.wechat

import io.github.nku100.impad.compat.BuildIdentity
import io.github.nku100.impad.compat.code.CodeDelegation
import io.github.nku100.impad.compat.rules.CompletePlanSelection
import io.github.nku100.impad.compat.rules.RecognitionResult
import io.github.nku100.impad.compat.rules.RuleResolution
import io.github.nku100.impad.compat.rules.VersionRouter
import io.github.nku100.impad.rules.CodeLoaderInput
import io.github.nku100.impad.rules.EffectiveCodeRuleSession
import io.github.nku100.impad.rules.RecognitionContext
import io.github.nku100.impad.rules.RuleSession
import io.github.nku100.impad.rules.RuleSessionBackend
import io.github.nku100.impad.rules.SemanticRuleResolver
import io.github.nku100.impad.rules.StartupCodeSnapshot
import io.github.nku100.impad.rules.wechat.WeChatTabletLoginRule004DexFixture.CallerGuard
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertIs
import kotlin.test.assertTrue

class WeChatTabletLoginRule004Test {
    @Test
    fun recognizesTheCachedDecisionWrapperAndApplicationEntryCaller() = withCandidate { context ->
        val recognized = assertIs<RecognitionResult.Plans>(WeChatTabletLoginRule004.recognize(context))
        val plan = recognized.plans.single().plan
        assertEquals("wechat_tablet_login_callbacks", plan.strategyId)
        assertEquals(listOf("inner", "tablet", "login"), plan.hooks.map { it.role })
        assertEquals(mapOf("wrapperMode" to "aggregate"), recognized.plans.single().behaviorFeatures)
        context.validate(plan)

        val identity = BuildIdentity(
            "com.tencent.mm", "test", 3240, "arm64-v8a", "a".repeat(64),
            WeChatSemanticRules.catalog.policy.signerSha256,
        )
        assertIs<CompletePlanSelection.Selected>(SemanticRuleResolver.resolveDetailed(
            identity, WeChatSemanticRules.catalog, context,
        ).outcome)
    }

    @Test
    fun routesTheNewRecognizerForwardFromItsFirstSupportedVersion() {
        val bindings = WeChatTabletLoginRule004.tinkerCatalog.bindings
        assertEquals(listOf("wechat_tablet_login_001"), VersionRouter.candidates(3040, bindings))
        assertEquals(listOf("wechat_tablet_login_002"), VersionRouter.candidates(3199, bindings))
        assertEquals(listOf("wechat_tablet_login_003"), VersionRouter.candidates(3200, bindings))
        assertEquals(listOf("wechat_tablet_login_003"), VersionRouter.candidates(3239, bindings))
        assertEquals(listOf("wechat_tablet_login_004"), VersionRouter.candidates(3240, bindings))
        assertEquals(listOf("wechat_tablet_login_004"), VersionRouter.candidates(8000, bindings))
        assertEquals("wechat_tablet_login_behavior_004",
            WeChatTabletLoginRule004.tinkerCatalog.query("wechat_tablet_login_004")?.definition?.strategyId)
    }

    @Test
    fun missingCallerRelationshipKeepsAllRequiredTargetsClosed() = withCandidate(
        alternateCallerPresent = false,
    ) { context ->
        assertIs<RecognitionResult.NoMatch>(WeChatTabletLoginRule004.recognize(context))
    }

    @Test
    fun duplicateCompleteAlternateEntriesRemainAmbiguous() = withCandidate(
        alternateLoginOwners = listOf("Lfixture/AlternateLoginA;", "Lfixture/AlternateLoginB;"),
    ) { context ->
        val plans = assertIs<RecognitionResult.Plans>(WeChatTabletLoginRule004.recognize(context)).plans
        assertEquals(2, plans.size)
        assertIs<RuleResolution.Ambiguous>(WeChatTabletLoginRule004.resolve(context.session))
        val identity = BuildIdentity(
            "com.tencent.mm", "test", 3240, "arm64-v8a", "a".repeat(64),
            WeChatSemanticRules.catalog.policy.signerSha256,
        )
        assertIs<CompletePlanSelection.Conflict>(SemanticRuleResolver.resolveDetailed(
            identity, WeChatSemanticRules.catalog, context,
        ).outcome)
    }

    @Test
    fun semanticallySimilarWidthLookalikeDoesNotBecomeAPlan() = withCandidate(
        widthThreshold = 601,
    ) { context ->
        assertIs<RecognitionResult.NoMatch>(WeChatTabletLoginRule004.recognize(context))
        assertIs<RuleResolution.Missing>(WeChatTabletLoginRule004.resolve(context.session))
    }

    @Test
    fun entryWithoutTheTabletDecisionCallIsRejected() = withCandidate(
        alternateLoginCallsTabletWrapper = false,
    ) { context ->
        val noMatch = assertIs<RecognitionResult.NoMatch>(WeChatTabletLoginRule004.recognize(context))
        assertTrue(noMatch.diagnostics.isNotEmpty())
    }

    @Test
    fun missingApplicationCallerDoesNotResolveAnImmutableRule() = withCandidate(
        alternateCallerPresent = false,
    ) { context ->
        val missing = assertIs<RuleResolution.Missing>(WeChatTabletLoginRule004.resolve(context.session))
        assertEquals(mapOf("tablet" to 0, "login" to 0), missing.candidateCounts)
    }

    @Test
    fun alternateGateCanEnableTheSameLoginEntry() = withCandidate(callerGuard = CallerGuard.TABLET_OR_ALTERNATE) { context ->
        assertIs<RecognitionResult.Plans>(WeChatTabletLoginRule004.recognize(context))
    }

    @Test
    fun callerBranchesThatDoNotGuardLoginAreRejected() {
        for (guard in listOf(CallerGuard.RECONVERGED, CallerGuard.FALSE_ONLY, CallerGuard.ALTERNATE_ONLY)) {
            withCandidate(callerGuard = guard) { context ->
                assertIs<RecognitionResult.NoMatch>(WeChatTabletLoginRule004.recognize(context), guard.name)
                assertIs<RuleResolution.Missing>(WeChatTabletLoginRule004.resolve(context.session), guard.name)
            }
        }
    }

    private fun withCandidate(
        alternateLoginOwners: List<String> = listOf("Lfixture/AlternateLogin;"),
        alternateLoginCallsTabletWrapper: Boolean = true,
        alternateCallerPresent: Boolean = true,
        widthThreshold: Int = 600,
        callerGuard: CallerGuard = CallerGuard.TABLET,
        block: (RecognitionContext) -> Unit,
    ) {
        val apk = WeChatTabletLoginRule004DexFixture.apk(WeChatTabletLoginRule004DexFixture.Options(
            alternateLoginOwners = alternateLoginOwners,
            loginCallsTabletWrapper = alternateLoginCallsTabletWrapper,
            callerPresent = alternateCallerPresent,
            widthThreshold = widthThreshold,
            callerGuard = callerGuard,
        ))
        try {
            StartupCodeSnapshot().capture(
                "ready",
                listOf(CodeLoaderInput("ready", null, CodeDelegation.PARENT_FIRST, listOf(apk))),
            ).use { snapshot ->
                EffectiveCodeRuleSession.open(snapshot) { dex ->
                    object : RuleSessionBackend {
                        private val delegate = FixtureDexSession(dex)
                        override fun findMethods(query: io.github.nku100.impad.rules.MethodQuery) = delegate.findMethods(query)
                        override fun findClasses(typeName: String) = delegate.findClasses(typeName)
                        override fun readInstructions(descriptor: String) =
                            delegate.readInstructions(delegate.findMethods(io.github.nku100.impad.rules.MethodQuery()).single {
                                it.descriptor == descriptor
                            })
                        override fun close() = delegate.close()
                    }
                }.use { session ->
                    val catalog = WeChatSemanticRules.catalog
                    block(RecognitionContext(session, snapshot, catalog))
                }
            }
        } finally {
            apk.delete()
        }
    }
}
