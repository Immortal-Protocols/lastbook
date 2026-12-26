package local.lastbook.core.ai

import android.os.Build
import java.io.File

/** Result of checking whether this device's CPU supports the native llama.cpp ARMv8.2+dotprod+fp16 runner. */
data class CpuSupport(
    val supported: Boolean,
    val missingFeatures: Set<String> = emptySet(),
    val reason: String? = null,
)

/**
 * Guards [LlamaAndroid] before `System.loadLibrary("lastbook_llm")` is ever invoked.
 *
 * `liblastbook_llm.so` is compiled with `-march=armv8.2-a+dotprod+fp16` (requiring ARMv8.1 LSE atomics, CRC32, RDM,
 * plus ARMv8.2 scalar/vector FP16 and dot-product instructions). Older ARMv8.0/8.1 arm64-v8a Android 10+ phones would
 * crash with SIGILL if the library were loaded or executed; checking `/proc/cpuinfo` lets local AI fail gracefully
 * while keeping full library search, reading, videos, and maps working.
 */
object LocalAiSupport {
    val REQUIRED_FEATURES: Set<String> = setOf("asimddp", "fphp", "asimdhp", "atomics", "crc32", "asimdrdm")

    private const val UNSUPPORTED_ABI_MESSAGE =
        "This device is not an arm64-v8a phone, so the local AI cannot run here. These library pages match your question."
    private const val UNSUPPORTED_CPU_MESSAGE =
        "This phone’s processor does not support the ARMv8.2 instructions (FP16 and dot-product) required by the local AI. These library pages match your question."
    private const val UNVERIFIED_CPU_MESSAGE =
        "Could not verify ARMv8.2 processor support (FP16 and dot-product) for the local AI on this phone. These library pages match your question."

    private val cached: CpuSupport by lazy {
        val abis = runCatching { Build.SUPPORTED_ABIS?.toList().orEmpty() }.getOrDefault(emptyList())
        val cpuInfo = runCatching { File("/proc/cpuinfo").readText() }.getOrNull()
        check(abis, cpuInfo)
    }

    fun current(): CpuSupport = cached

    internal fun check(abis: List<String>, cpuInfo: String?): CpuSupport {
        if (abis.none { it == "arm64-v8a" }) {
            return CpuSupport(false, REQUIRED_FEATURES, UNSUPPORTED_ABI_MESSAGE)
        }
        if (cpuInfo.isNullOrBlank()) {
            return CpuSupport(false, REQUIRED_FEATURES, UNVERIFIED_CPU_MESSAGE)
        }
        val featureSets = cpuInfo.lineSequence()
            .mapNotNull { line ->
                val idx = line.indexOf(':')
                if (idx <= 0) return@mapNotNull null
                val key = line.substring(0, idx).trim()
                if (!key.equals("Features", ignoreCase = true)) return@mapNotNull null
                line.substring(idx + 1)
                    .trim()
                    .split(Regex("\\s+"))
                    .filter { it.isNotEmpty() }
                    .map { it.lowercase() }
                    .toSet()
            }
            .toList()
        if (featureSets.isEmpty()) {
            return CpuSupport(false, REQUIRED_FEATURES, UNVERIFIED_CPU_MESSAGE)
        }
        val common = featureSets.reduce { acc, next -> acc.intersect(next) }
        val missing = REQUIRED_FEATURES - common
        return if (missing.isEmpty()) {
            CpuSupport(true)
        } else {
            CpuSupport(false, missing, UNSUPPORTED_CPU_MESSAGE)
        }
    }
}
