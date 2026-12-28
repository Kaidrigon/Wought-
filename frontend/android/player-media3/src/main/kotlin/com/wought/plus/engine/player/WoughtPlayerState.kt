package com.wought.plus.engine.player

import kotlin.math.abs

/**
 * Pure, JVM-testable state and formatting helpers for the custom in-app
 * Wought+ Media3 player overlay. Zero Android framework imports so every
 * transition and track-mapping rule can be unit-tested on the JVM.
 */
data class WoughtTrackOption(
    val id: String,
    val groupIndex: Int,
    val trackIndex: Int,
    val label: String,
    val language: String = "",
    val selected: Boolean = false,
    val heightPx: Int = 0,
    val bitrate: Int = 0,
)

enum class WoughtPickerTab {
    NONE,
    SUBTITLES,
    AUDIO,
    SPEED,
    QUALITY,
}

data class WoughtPlayerLaunchConfig(
    val sessionId: String,
    val title: String,
    val providerName: String,
    val audioMode: String,
    val formatLabel: String,
    val resumePositionMs: Long = 0L,
    val autoPlay: Boolean = true,
    val preferredSubtitleLang: String? = null,
    val hasPrevEpisode: Boolean = false,
    val hasNextEpisode: Boolean = true,
)

data class WoughtPlayerSessionState(
    val initialized: Boolean = false,
    val isPlaying: Boolean = false,
    val isBuffering: Boolean = false,
    val positionMs: Long = 0L,
    val durationMs: Long = 0L,
    val speed: Float = 1.0f,
    val subtitlesDisabled: Boolean = false,
    val selectedSubtitleId: String? = null,
    val selectedAudioId: String? = null,
    val selectedQualityId: String? = null, // null == Auto
    val activePicker: WoughtPickerTab = WoughtPickerTab.NONE,
    val episodeDeltaRequested: Int = 0,
    val errorMessage: String? = null,
    val closed: Boolean = false,
    val streamResolveCount: Int = 1,
)

object WoughtPlayerStateMachine {
    val PLAYBACK_SPEEDS: List<Float> = listOf(0.5f, 0.75f, 1.0f, 1.25f, 1.5f, 2.0f)
    const val SEEK_STEP_MS: Long = 10_000L

    fun formatClock(ms: Long): String {
        val totalSeconds = (ms.coerceAtLeast(0L) / 1000L)
        val hrs = totalSeconds / 3600L
        val mins = (totalSeconds % 3600L) / 60L
        val secs = totalSeconds % 60L
        return if (hrs > 0L) {
            String.format("%d:%02d:%02d", hrs, mins, secs)
        } else {
            String.format("%02d:%02d", mins, secs)
        }
    }

    fun formatSpeed(speed: Float): String {
        val s = normalizeSpeed(speed)
        return if (abs(s - s.toInt()) < 0.01f) "${s.toInt()}x" else "${s}x"
    }

    fun normalizeSpeed(speed: Float): Float =
        if (!speed.isFinite() || speed <= 0f) 1.0f else speed.coerceIn(0.25f, 3.0f)

    fun clampSeekTarget(currentMs: Long, deltaMs: Long, durationMs: Long): Long {
        val target = currentMs + deltaMs
        return if (durationMs > 0L) {
            target.coerceIn(0L, durationMs)
        } else {
            target.coerceAtLeast(0L)
        }
    }

    /**
     * Deduplicates real Media3 video tracks by vertical resolution, keeping
     * the highest-bitrate rendition per height, sorted descending (e.g. 1080p, 720p).
     * Never invents synthetic quality entries.
     */
    fun deduplicateQualityOptions(raw: List<WoughtTrackOption>): List<WoughtTrackOption> =
        raw.filter { it.heightPx > 0 }
            .groupBy { it.heightPx }
            .map { (height, group) ->
                val chosen = group.firstOrNull { it.selected }
                    ?: group.maxByOrNull { it.bitrate }
                    ?: group.first()
                chosen.copy(label = "${height}p")
            }
            .sortedByDescending { it.heightPx }

    fun init(config: WoughtPlayerLaunchConfig): WoughtPlayerSessionState =
        WoughtPlayerSessionState(
            initialized = true,
            isPlaying = config.autoPlay,
            isBuffering = true,
            positionMs = config.resumePositionMs.coerceAtLeast(0L),
            streamResolveCount = 1,
        )

    fun togglePlayPause(state: WoughtPlayerSessionState): WoughtPlayerSessionState =
        state.copy(isPlaying = !state.isPlaying, errorMessage = null)

    fun seekBy(state: WoughtPlayerSessionState, deltaMs: Long): WoughtPlayerSessionState =
        state.copy(positionMs = clampSeekTarget(state.positionMs, deltaMs, state.durationMs))

    fun seekTo(state: WoughtPlayerSessionState, targetMs: Long): WoughtPlayerSessionState =
        state.copy(positionMs = clampSeekTarget(targetMs, 0L, state.durationMs))

    fun setSpeed(state: WoughtPlayerSessionState, speed: Float): WoughtPlayerSessionState =
        state.copy(speed = normalizeSpeed(speed))

    fun selectSubtitle(state: WoughtPlayerSessionState, optionId: String?): WoughtPlayerSessionState =
        if (optionId == null) {
            state.copy(subtitlesDisabled = true, selectedSubtitleId = null)
        } else {
            state.copy(subtitlesDisabled = false, selectedSubtitleId = optionId)
        }

    fun selectAudio(state: WoughtPlayerSessionState, optionId: String): WoughtPlayerSessionState =
        state.copy(selectedAudioId = optionId)

    fun selectQuality(state: WoughtPlayerSessionState, optionId: String?): WoughtPlayerSessionState =
        state.copy(selectedQualityId = optionId)

    fun requestEpisode(state: WoughtPlayerSessionState, delta: Int): WoughtPlayerSessionState =
        state.copy(episodeDeltaRequested = delta)

    fun setError(state: WoughtPlayerSessionState, message: String): WoughtPlayerSessionState =
        state.copy(isPlaying = false, isBuffering = false, errorMessage = message)

    fun retry(state: WoughtPlayerSessionState): WoughtPlayerSessionState =
        state.copy(errorMessage = null, isBuffering = true, isPlaying = true)

    fun handleBack(state: WoughtPlayerSessionState): WoughtPlayerSessionState =
        if (state.activePicker != WoughtPickerTab.NONE) {
            state.copy(activePicker = WoughtPickerTab.NONE)
        } else {
            state.copy(isPlaying = false, closed = true)
        }
}
