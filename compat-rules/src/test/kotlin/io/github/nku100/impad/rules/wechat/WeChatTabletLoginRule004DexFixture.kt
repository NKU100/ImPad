package io.github.nku100.impad.rules.wechat

import com.android.tools.smali.dexlib2.Opcodes
import com.android.tools.smali.dexlib2.Opcode
import com.android.tools.smali.dexlib2.iface.instruction.Instruction
import com.android.tools.smali.dexlib2.immutable.ImmutableClassDef
import com.android.tools.smali.dexlib2.immutable.ImmutableDexFile
import com.android.tools.smali.dexlib2.immutable.ImmutableMethod
import com.android.tools.smali.dexlib2.immutable.ImmutableMethodImplementation
import com.android.tools.smali.dexlib2.immutable.ImmutableMethodParameter
import com.android.tools.smali.dexlib2.immutable.instruction.ImmutableInstruction10t
import com.android.tools.smali.dexlib2.immutable.instruction.ImmutableInstruction10x
import com.android.tools.smali.dexlib2.immutable.instruction.ImmutableInstruction11n
import com.android.tools.smali.dexlib2.immutable.instruction.ImmutableInstruction11x
import com.android.tools.smali.dexlib2.immutable.instruction.ImmutableInstruction21c
import com.android.tools.smali.dexlib2.immutable.instruction.ImmutableInstruction21t
import com.android.tools.smali.dexlib2.immutable.instruction.ImmutableInstruction35c
import com.android.tools.smali.dexlib2.immutable.reference.ImmutableMethodReference
import com.android.tools.smali.dexlib2.immutable.reference.ImmutableStringReference
import com.android.tools.smali.dexlib2.immutable.reference.ImmutableTypeReference
import com.android.tools.smali.dexlib2.writer.pool.DexPool
import java.io.File
import java.nio.file.Files
import java.util.zip.ZipEntry
import java.util.zip.ZipFile
import java.util.zip.ZipOutputStream

/** Adds an instance based alternate-device entry and its real activity caller to the shared DEX shape. */
internal object WeChatTabletLoginRule004DexFixture {
    data class Options(
        val alternateLoginOwners: List<String> = listOf("Lfixture/AlternateLogin;"),
        val loginCallsTabletWrapper: Boolean = true,
        val callerPresent: Boolean = true,
        val callerCallsTabletWrapper: Boolean = true,
        val callerCallsAllLoginOwners: Boolean = true,
        val widthThreshold: Int = 600,
        val callerGuard: CallerGuard = CallerGuard.TABLET,
    )

    enum class CallerGuard { TABLET, TABLET_OR_ALTERNATE, RECONVERGED, FALSE_ONLY, ALTERNATE_ONLY }

    fun apk(options: Options = Options()): File {
        val base = WeChatForwardRuleDexFixture.apk(WeChatForwardRuleDexFixture.Options(
            loginOwners = emptyList(),
            reloadCachedResult = true,
            cachedWrapper = true,
            widthThreshold = options.widthThreshold,
        ))
        val output = Files.createTempFile("wechat-rule-004-fixture", ".apk").toFile()
        val dexPath = Files.createTempFile("wechat-rule-004-fixture", ".dex")
        try {
            val classes: MutableList<com.android.tools.smali.dexlib2.iface.ClassDef> = ZipFile(base).use { zip ->
                zip.getInputStream(zip.getEntry("classes.dex")).buffered().use { input ->
                    com.android.tools.smali.dexlib2.dexbacked.DexBackedDexFile.fromInputStream(Opcodes.getDefault(), input)
                        .classes.map { it as com.android.tools.smali.dexlib2.iface.ClassDef }.toMutableList()
                }
            }
            val tabletIndex = classes.indexOfFirst { it.type == TABLET_OWNER }
            require(tabletIndex >= 0) { "Base DEX fixture has no tablet decision class" }
            classes[tabletIndex] = withAlternateGate(classes[tabletIndex])
            classes += options.alternateLoginOwners.map { owner -> alternateLoginClass(owner, options) }
            if (options.callerPresent) classes += inputCallerClass(options)
            DexPool.writeTo(dexPath.toString(), ImmutableDexFile(Opcodes.getDefault(), classes))
            ZipOutputStream(output.outputStream().buffered()).use { zip ->
                zip.putNextEntry(ZipEntry("classes.dex"))
                Files.copy(dexPath, zip)
                zip.closeEntry()
            }
            return output
        } catch (error: Throwable) {
            output.delete()
            throw error
        } finally {
            base.delete()
            Files.deleteIfExists(dexPath)
        }
    }

    private fun withAlternateGate(original: com.android.tools.smali.dexlib2.iface.ClassDef): ImmutableClassDef =
        ImmutableClassDef(
            original.type,
            original.accessFlags,
            original.superclass,
            original.interfaces,
            original.sourceFile,
            original.annotations,
            original.fields,
            original.methods + staticMethod(TABLET_OWNER, "secondaryGate", emptyList(), "Z", 1, listOf(
                ImmutableInstruction11n(Opcode.CONST_4, 0, 1),
                ImmutableInstruction11x(Opcode.RETURN, 0),
            )),
        )

    private fun alternateLoginClass(owner: String, options: Options): ImmutableClassDef {
        val constructor = ImmutableMethod(
            owner, "<init>", emptyList(), "V", ACC_PUBLIC, emptySet(), emptySet(),
            ImmutableMethodImplementation(1, listOf(
                invokeDirect(0, ImmutableMethodReference(OBJECT, "<init>", emptyList(), "V")),
                ImmutableInstruction10x(Opcode.RETURN_VOID),
            ), emptyList(), emptyList()),
        )
        val body = mutableListOf<Node>(
            Code(ImmutableInstruction21c(Opcode.CONST_STRING, 0, ImmutableStringReference(LOGIN_TRACE_OWNER))),
            Code(ImmutableInstruction21c(Opcode.CONST_STRING, 0, ImmutableStringReference(LOGIN_TRACE_METHOD))),
        )
        if (options.loginCallsTabletWrapper) body += listOf(
            Code(invokeStatic(TABLET_OWNER, "isTablet", emptyList(), "Z")),
            Code(ImmutableInstruction11x(Opcode.MOVE_RESULT, 0)),
            Branch(Opcode.IF_NEZ, 0, "alternate"),
            Code(invokeStatic(TABLET_OWNER, "secondaryGate", emptyList(), "Z")),
            Code(ImmutableInstruction11x(Opcode.MOVE_RESULT, 0)),
            Branch(Opcode.IF_NEZ, 0, "alternate"),
        )
        body += listOf(
            Code(ImmutableInstruction11n(Opcode.CONST_4, 0, 0)),
            Code(ImmutableInstruction35c(Opcode.INVOKE_VIRTUAL, 2, 1, 0, 0, 0, 0,
                ImmutableMethodReference(VIEW, "setVisibility", listOf("I"), "V"))),
            Jump("done"),
            Label("alternate"),
            Code(ImmutableInstruction21c(Opcode.NEW_INSTANCE, 0, ImmutableTypeReference(LIFECYCLE_SCOPE))),
            Code(invokeDirect(0, ImmutableMethodReference(LIFECYCLE_SCOPE, "<init>", emptyList(), "V"))),
            Code(ImmutableInstruction35c(Opcode.INVOKE_INTERFACE, 1, 3, 0, 0, 0, 0,
                ImmutableMethodReference(RUNNABLE, "run", emptyList(), "V"))),
            Label("done"),
            Code(ImmutableInstruction10x(Opcode.RETURN_VOID)),
        )
        val method = ImmutableMethod(
            owner,
            "updateAlternateDevice",
            listOf(
                ImmutableMethodParameter(VIEW, emptySet(), null),
                ImmutableMethodParameter(LIFECYCLE_OWNER, emptySet(), null),
                ImmutableMethodParameter(RUNNABLE, emptySet(), null),
            ),
            "V",
            ACC_PUBLIC,
            emptySet(),
            emptySet(),
            ImmutableMethodImplementation(4, assemble(body), emptyList(), emptyList()),
        )
        return ImmutableClassDef(owner, ACC_PUBLIC, OBJECT, emptyList(), null, emptySet(), emptyList(), listOf(constructor, method))
    }

    private fun inputCallerClass(options: Options): ImmutableClassDef {
        val owners = if (options.callerCallsAllLoginOwners) options.alternateLoginOwners
        else options.alternateLoginOwners.take(1)
        val body = mutableListOf<Node>()
        if (options.callerCallsTabletWrapper) body += listOf(
            Code(invokeStatic(TABLET_OWNER, "isTablet", emptyList(), "Z")),
            Code(ImmutableInstruction11x(Opcode.MOVE_RESULT, 4)),
            when (options.callerGuard) {
                CallerGuard.TABLET -> Branch(Opcode.IF_EQZ, 4, "done")
                CallerGuard.TABLET_OR_ALTERNATE -> Branch(Opcode.IF_NEZ, 4, "login")
                CallerGuard.RECONVERGED -> Branch(Opcode.IF_EQZ, 4, "login")
                CallerGuard.FALSE_ONLY -> Branch(Opcode.IF_NEZ, 4, "done")
                CallerGuard.ALTERNATE_ONLY -> Branch(Opcode.IF_EQZ, 4, "alternate")
            },
        )
        if (options.callerGuard == CallerGuard.ALTERNATE_ONLY) {
            body += Code(ImmutableInstruction10x(Opcode.NOP))
            body += Label("alternate")
        }
        if (options.callerGuard in setOf(CallerGuard.TABLET_OR_ALTERNATE, CallerGuard.ALTERNATE_ONLY)) {
            body += Code(invokeStatic(TABLET_OWNER, "secondaryGate", emptyList(), "Z"))
            body += Code(ImmutableInstruction11x(Opcode.MOVE_RESULT, 4))
            body += Branch(Opcode.IF_EQZ, 4, "done")
        }
        if (options.callerGuard == CallerGuard.RECONVERGED) {
            body += Code(ImmutableInstruction10x(Opcode.NOP))
        }
        body += Label("login")
        body += Code(ImmutableInstruction11n(Opcode.CONST_4, 1, 0))
        body += Code(ImmutableInstruction11n(Opcode.CONST_4, 2, 0))
        body += Code(ImmutableInstruction11n(Opcode.CONST_4, 3, 0))
        owners.forEach { owner ->
            body += Code(ImmutableInstruction21c(Opcode.NEW_INSTANCE, 0, ImmutableTypeReference(owner)))
            body += Code(invokeDirect(0, ImmutableMethodReference(owner, "<init>", emptyList(), "V")))
            body += Code(ImmutableInstruction35c(Opcode.INVOKE_VIRTUAL, 4, 0, 1, 2, 3, 0,
                ImmutableMethodReference(owner, "updateAlternateDevice", listOf(VIEW, LIFECYCLE_OWNER, RUNNABLE), "V")))
        }
        body += Label("done")
        body += Code(ImmutableInstruction10x(Opcode.RETURN_VOID))
        val onCreate = ImmutableMethod(
            MOBILE_INPUT_UI,
            "onCreate",
            listOf(ImmutableMethodParameter(BUNDLE, emptySet(), null)),
            "V",
            ACC_PUBLIC,
            emptySet(),
            emptySet(),
            ImmutableMethodImplementation(7, assemble(body), emptyList(), emptyList()),
        )
        return ImmutableClassDef(MOBILE_INPUT_UI, ACC_PUBLIC, OBJECT, emptyList(), null, emptySet(), emptyList(), listOf(onCreate))
    }

    private fun staticMethod(
        owner: String,
        name: String,
        parameters: List<String>,
        returnType: String,
        registerCount: Int,
        instructions: List<Instruction>,
    ) = ImmutableMethod(
        owner, name, parameters.map { ImmutableMethodParameter(it, emptySet(), null) }, returnType,
        ACC_PUBLIC or ACC_STATIC, emptySet(), emptySet(),
        ImmutableMethodImplementation(registerCount, instructions, emptyList(), emptyList()),
    )

    private fun invokeStatic(owner: String, name: String, parameters: List<String>, returnType: String) =
        ImmutableInstruction35c(Opcode.INVOKE_STATIC, 0, 0, 0, 0, 0, 0,
            ImmutableMethodReference(owner, name, parameters, returnType))

    private fun invokeDirect(register: Int, method: ImmutableMethodReference) =
        ImmutableInstruction35c(Opcode.INVOKE_DIRECT, 1, register, 0, 0, 0, 0, method)

    private sealed interface Node
    private data class Code(val instruction: Instruction) : Node
    private data class Label(val name: String) : Node
    private data class Branch(val opcode: Opcode, val register: Int, val target: String) : Node
    private data class Jump(val target: String) : Node

    private fun assemble(nodes: List<Node>): List<Instruction> {
        val labels = mutableMapOf<String, Int>()
        val addresses = mutableListOf<Int>()
        var address = 0
        nodes.forEach { node ->
            addresses += address
            when (node) {
                is Label -> labels[node.name] = address
                is Code -> address += node.instruction.codeUnits
                is Branch -> address += 2
                is Jump -> address += 1
            }
        }
        return nodes.mapIndexedNotNull { index, node ->
            val here = addresses[index]
            when (node) {
                is Label -> null
                is Code -> node.instruction
                is Branch -> ImmutableInstruction21t(node.opcode, node.register, labels.getValue(node.target) - here)
                is Jump -> ImmutableInstruction10t(Opcode.GOTO, labels.getValue(node.target) - here)
            }
        }
    }

    private const val TABLET_OWNER = "Lfixture/TabletDecision;"
    private const val OBJECT = "Ljava/lang/Object;"
    private const val VIEW = "Landroid/view/View;"
    private const val LIFECYCLE_OWNER = "Landroidx/lifecycle/LifecycleOwner;"
    private const val RUNNABLE = "Ljava/lang/Runnable;"
    private const val LIFECYCLE_SCOPE = "Lcom/tencent/mm/sdk/coroutines/LifecycleScope;"
    private const val BUNDLE = "Landroid/os/Bundle;"
    private const val MOBILE_INPUT_UI = "Lcom/tencent/mm/plugin/account/ui/MobileInputUI;"
    private const val LOGIN_TRACE_OWNER = "com/tencent/mm/plugin/account/model/LoginUtil\$Companion"
    private const val LOGIN_TRACE_METHOD = "updateLoginAsExdevice"
    private const val ACC_PUBLIC = 0x0001
    private const val ACC_STATIC = 0x0008
}
