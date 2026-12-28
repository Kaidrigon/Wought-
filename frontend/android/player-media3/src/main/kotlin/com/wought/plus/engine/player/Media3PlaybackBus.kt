package com.wought.plus.engine.player

import com.wought.plus.engine.core.InternalResolvedSource
import java.time.Instant
import java.util.concurrent.CopyOnWriteArraySet
import java.util.concurrent.atomic.AtomicInteger

/**
 * Process-wide playback event bus bridging `Media3PlaybackActivity` back to
 * `WoughtEnginePlugin` without holding static Activity references.
 */
object Media3PlaybackBus {
    data class PlaybackEventPayload(
        val playbackSessionId: String,
        val seq: Int,
        val timestampUtc: String,
        val type: String,
        val fields: Map<String, Any?> = emptyMap(),
    )

    interface Listener {
        fun onPlaybackEvent(event: PlaybackEventPayload)
    }

    private val listeners = CopyOnWriteArraySet<Listener>()
    private val seqCounter = AtomicInteger(0)

    @Volatile
    var activeSource: InternalResolvedSource? = null

    @Volatile
    var activeSessionId: String? = null

    @Volatile
    var activeTitle: String = "Wought+"

    @Volatile
    var activeResumeMs: Long = 0L

    @Volatile
    var activeAutoPlay: Boolean = true

    @Volatile
    var activePreferredSubLang: String? = null

    @Volatile
    var sharedHttpClient: com.wought.plus.engine.net.SharedHttpClient? = null

    fun addListener(listener: Listener) {
        listeners.add(listener)
    }

    fun removeListener(listener: Listener) {
        listeners.remove(listener)
    }

    fun emit(sessionId: String, type: String, fields: Map<String, Any?> = emptyMap()) {
        val payload = PlaybackEventPayload(
            playbackSessionId = sessionId,
            seq = seqCounter.incrementAndGet(),
            timestampUtc = Instant.now().toString(),
            type = type,
            fields = fields,
        )
        for (listener in listeners) {
            listener.onPlaybackEvent(payload)
        }
    }

    fun clearSession() {
        activeSource = null
        activeSessionId = null
        activeResumeMs = 0L
        activePreferredSubLang = null
        sharedHttpClient = null
    }
}
