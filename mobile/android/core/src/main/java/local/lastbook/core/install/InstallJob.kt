package local.lastbook.core.install

import org.json.JSONObject
import java.io.File

/** Persisted state for an in-progress or interrupted install (`install-job.json`). */
data class InstallJob(
    val packId: String,
    val stateId: String?,
    val modelId: String?,
    val wantAI: Boolean,
    val targetRoot: String?,
    val firstInstall: Boolean?,
    val customModelUri: String? = null,
    val customModelName: String? = null,
) {
    /** True when the interrupted install targeted a user-picked custom GGUF file rather than a catalog model. */
    val isCustomModel: Boolean
        get() = wantAI && modelId.isNullOrEmpty() && (!customModelName.isNullOrEmpty() || !customModelUri.isNullOrEmpty())

    fun toJson(): JSONObject = JSONObject().apply {
        put("pack", packId)
        put("state", stateId ?: "")
        put("model", modelId ?: "")
        put("ai", wantAI)
        if (!targetRoot.isNullOrEmpty()) put("target", targetRoot)
        if (firstInstall != null) put("firstInstall", firstInstall)
        if (!customModelUri.isNullOrEmpty()) put("customModelUri", customModelUri)
        if (!customModelName.isNullOrEmpty()) put("customModelName", customModelName)
    }

    companion object {
        fun fromJson(o: JSONObject): InstallJob = InstallJob(
            packId = o.optString("pack").takeIf { it.isNotEmpty() } ?: "small",
            stateId = o.optString("state").takeIf { it.isNotEmpty() },
            modelId = o.optString("model").takeIf { it.isNotEmpty() },
            wantAI = o.optBoolean("ai", true),
            targetRoot = o.optString("target").takeIf { it.isNotEmpty() },
            firstInstall = if (o.has("firstInstall")) o.optBoolean("firstInstall", false) else null,
            customModelUri = o.optString("customModelUri").takeIf { it.isNotEmpty() },
            customModelName = o.optString("customModelName").takeIf { it.isNotEmpty() },
        )

        fun read(file: File): InstallJob? =
            file.takeIf { it.isFile }?.let { runCatching { fromJson(JSONObject(it.readText())) }.getOrNull() }

        fun write(file: File, job: InstallJob) {
            file.parentFile?.mkdirs()
            file.writeText(job.toJson().toString())
        }

        /** Normalizes a custom GGUF display name to a single safe filename ending in `.gguf`. */
        fun safeCustomModelName(raw: String?): String {
            val base = raw?.replace('\\', '/')?.substringAfterLast('/')?.trim().orEmpty()
            val clean = if (base.isEmpty() || base == "." || base == ".." || base.startsWith(".")) {
                "custom-model.gguf"
            } else {
                base
            }
            return if (clean.endsWith(".gguf", ignoreCase = true)) clean else "$clean.gguf"
        }

        /** Returns true if the named custom GGUF file is already copied and valid inside [targetRoot]/models. */
        fun isCustomModelInstalled(targetRoot: File, customName: String?): Boolean {
            if (customName.isNullOrBlank()) return false
            val f = File(targetRoot, "models/${safeCustomModelName(customName)}")
            if (!f.isFile || f.length() < 4L) return false
            return runCatching {
                val head = ByteArray(4)
                f.inputStream().use { it.read(head) == 4 && String(head, Charsets.US_ASCII) == "GGUF" }
            }.getOrDefault(false)
        }
    }
}
