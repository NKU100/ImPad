package io.github.nku100.impad.runtime

import android.content.pm.ApplicationInfo
import java.nio.file.Files
import java.nio.file.attribute.FileTime
import java.util.Comparator
import java.util.zip.ZipEntry
import java.util.zip.ZipOutputStream
import kotlin.test.assertEquals
import kotlin.test.assertFailsWith
import kotlin.test.assertNotEquals
import org.junit.jupiter.api.Test

class InstalledBuildIdentityReaderTest {
    @Test
    fun splitArchivesAreVerifiedAsOnePackageCluster() = withFixture { directory, base ->
        val split = directory.resolve("split_config.apk").toFile()
        Files.copy(base.toPath(), split.toPath())
        val files = listOf(base, split)
        val identity = PackageApkIdentity("com.tencent.mobileqq", "9.3.1", 14378, "a".repeat(64))
        var verified = false
        val metadata = object : InstalledApkMetadataReader {
            override fun installed(packageName: String) = identity
            override fun archive(apk: java.io.File): PackageApkIdentity? =
                error("Android rejects split APKs parsed as monolithic archives")
            override fun archives(apks: List<java.io.File>): List<PackageApkIdentity?> {
                assertEquals(files, apks)
                assertEquals(directory.toFile().canonicalFile, packageArchiveInput(apks))
                verified = true
                return apks.map { identity }
            }
        }
        val build = InstalledBuildIdentityReader(supportedAbisProvider = { listOf("arm64-v8a") })
            .readForRules(applicationInfo(directory, base, listOf(split)), metadata)
        assertEquals(true, verified)
        assertEquals(2, build.apkFileSha256.size)
        assertEquals(base.canonicalFile, packageArchiveInput(listOf(base)))
        val extra = directory.resolve("unexpected.apk").toFile()
        Files.copy(base.toPath(), extra.toPath())
        assertFailsWith<IllegalArgumentException> { packageArchiveInput(files) }
    }

    @Test
    fun installedHashesChangeEvenWhenPathSizeAndModifiedTimeStayTheSame() = withFixture { directory, apk ->
        val reader = InstalledBuildIdentityReader { listOf("arm64-v8a") }
        val appInfo = applicationInfo(directory, apk, emptyList())
        val metadata = object : InstalledApkMetadataReader {
            override fun installed(packageName: String) = PackageApkIdentity(packageName, "9.3.1", 14378, "a".repeat(64))
            override fun archive(apk: java.io.File) = installed(appInfo.packageName)
        }
        val first = reader.readForRules(appInfo, metadata)
        val modified = apk.lastModified()
        val secondApk = directory.resolve("replacement.apk").toFile()
        ZipOutputStream(Files.newOutputStream(secondApk.toPath())).use { zip ->
            zip.putNextEntry(ZipEntry("lib/arm64-v8a/libwechat.so"))
            zip.write(byteArrayOf(3, 2, 1))
            zip.closeEntry()
        }
        assertEquals(apk.length(), secondApk.length())
        Files.copy(secondApk.toPath(), apk.toPath(), java.nio.file.StandardCopyOption.REPLACE_EXISTING)
        Files.setLastModifiedTime(apk.toPath(), FileTime.fromMillis(modified))

        val second = reader.readForRules(appInfo, metadata)

        assertNotEquals(first.apkFileSha256, second.apkFileSha256)
        assertNotEquals(first.identity.apkSha256, second.identity.apkSha256)
    }

    @Test
    fun ruleIdentityUsesPackageManagerVersionSignerAndEverySplit() = withFixture { directory, apk ->
        val split = directory.resolve("split_config.apk").toFile()
        Files.copy(apk.toPath(), split.toPath())
        val appInfo = applicationInfo(directory, apk, listOf(split))
        val signer = "a".repeat(64)
        val metadata = object : InstalledApkMetadataReader {
            override fun installed(packageName: String) =
                PackageApkIdentity(packageName, "9.3.1", 14378, signer)

            override fun archive(apk: java.io.File) =
                PackageApkIdentity("com.tencent.mobileqq", "9.3.1", 14378, signer)
        }

        val build = InstalledBuildIdentityReader(supportedAbisProvider = { listOf("arm64-v8a") })
            .readForRules(appInfo, metadata)

        assertEquals("arm64-v8a", build.identity.abi)
        assertEquals("com.tencent.mobileqq", build.identity.packageName)
        assertEquals(14378L, build.identity.versionCode)
        assertEquals(signer, build.identity.signerSha256)
        assertEquals(2, build.apkFileSha256.size)
        assertEquals(build.apkFileSha256.first(), build.identity.apkSha256)
    }

    @Test
    fun rejectsMissingSignerAndSplitWithDifferentPackageVersionOrSigner() = withFixture { directory, apk ->
        val split = directory.resolve("split_config.apk").toFile()
        Files.copy(apk.toPath(), split.toPath())
        val appInfo = applicationInfo(directory, apk, listOf(split))
        val signer = "a".repeat(64)
        fun metadata(installedSigner: String, splitIdentity: PackageApkIdentity) = object : InstalledApkMetadataReader {
            override fun installed(packageName: String) =
                PackageApkIdentity(packageName, "9.3.1", 14378, installedSigner)

            override fun archive(apk: java.io.File) = if (apk == split) splitIdentity else
                PackageApkIdentity("com.tencent.mobileqq", "9.3.1", 14378, signer)
        }
        val reader = InstalledBuildIdentityReader(supportedAbisProvider = { listOf("arm64-v8a") })

        assertFailsWith<IllegalArgumentException> {
            reader.readForRules(appInfo, metadata("", PackageApkIdentity("com.tencent.mobileqq", "9.3.1", 14378, signer)))
        }
        for (identity in listOf(
            PackageApkIdentity("com.other.app", "9.3.1", 14378, signer),
            PackageApkIdentity("com.tencent.mobileqq", "9.3.1", 14379, signer),
            PackageApkIdentity("com.tencent.mobileqq", "9.3.1", 14378, "b".repeat(64)),
        )) {
            assertFailsWith<IllegalArgumentException> { reader.readForRules(appInfo, metadata(signer, identity)) }
        }
    }

    private fun applicationInfo(directory: java.nio.file.Path, base: java.io.File, splits: List<java.io.File>) =
        ApplicationInfo().apply {
            packageName = "com.tencent.mobileqq"
            sourceDir = base.absolutePath
            splitSourceDirs = splits.map(java.io.File::getAbsolutePath).toTypedArray()
            dataDir = directory.resolve("data").toString()
        }

    private fun withFixture(block: (java.nio.file.Path, java.io.File) -> Unit) {
        val directory = Files.createTempDirectory("impad installed build")
        try {
            val apk = directory.resolve("base.apk").toFile()
            ZipOutputStream(Files.newOutputStream(apk.toPath())).use { zip ->
                zip.putNextEntry(ZipEntry("lib/arm64-v8a/libwechat.so"))
                zip.write(byteArrayOf(1, 2, 3))
                zip.closeEntry()
            }
            block(directory, apk)
        } finally {
            Files.walk(directory).use { paths ->
                paths.sorted(Comparator.reverseOrder<java.nio.file.Path>()).forEach(Files::deleteIfExists)
            }
        }
    }

}
