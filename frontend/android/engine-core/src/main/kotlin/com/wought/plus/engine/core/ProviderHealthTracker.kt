package com.wought.plus.engine.core

import java.time.Instant
import java.util.concurrent.ConcurrentHashMap

/**
 * Tracks per-provider health with strict failure-scope separation.
 * Individual source failures, HTTP 403 denials, and cancellations NEVER poison
 * a healthy provider's cooldown state.
 */
class ProviderHealthTracker(
    private val failureThreshold: Int = 3,
    private val cooldownMillis: Long = 60_000L,
    private val clockMillis: () -> Long = { System.currentTimeMillis() },
) {
    private data class Record(
        var consecutiveFailures: Int = 0,
        var cooldownUntilMs: Long = 0L,
        var hasSuccess: Boolean = false,
    )

    private val records = ConcurrentHashMap<String, Record>()

    fun recordSuccess(providerId: String) {
        records.compute(providerId.lowercase()) { _, existing ->
            val rec = existing ?: Record()
            rec.consecutiveFailures = 0
            rec.cooldownUntilMs = 0L
            rec.hasSuccess = true
            rec
        }
    }

    fun recordError(providerId: String, error: EngineError) {
        if (!error.affectsProviderHealth) {
            return
        }
        val now = clockMillis()
        records.compute(providerId.lowercase()) { _, existing ->
            val rec = existing ?: Record()
            rec.consecutiveFailures += 1
            if (rec.consecutiveFailures >= failureThreshold) {
                rec.cooldownUntilMs = now + cooldownMillis
            }
            rec
        }
    }

    fun isCoolingDown(providerId: String): Boolean {
        val rec = records[providerId.lowercase()] ?: return false
        return rec.cooldownUntilMs > clockMillis()
    }

    fun snapshot(providerId: String, enabled: Boolean): Triple<ProviderHealthState, Int, String?> {
        if (!enabled) {
            return Triple(ProviderHealthState.DISABLED, 0, null)
        }
        val rec = records[providerId.lowercase()]
            ?: return Triple(ProviderHealthState.UNKNOWN, 0, null)
        val now = clockMillis()
        return when {
            rec.cooldownUntilMs > now -> Triple(
                ProviderHealthState.COOLDOWN,
                rec.consecutiveFailures,
                Instant.ofEpochMilli(rec.cooldownUntilMs).toString(),
            )
            rec.consecutiveFailures > 0 -> Triple(ProviderHealthState.DEGRADED, rec.consecutiveFailures, null)
            rec.hasSuccess -> Triple(ProviderHealthState.HEALTHY, 0, null)
            else -> Triple(ProviderHealthState.UNKNOWN, 0, null)
        }
    }
}
