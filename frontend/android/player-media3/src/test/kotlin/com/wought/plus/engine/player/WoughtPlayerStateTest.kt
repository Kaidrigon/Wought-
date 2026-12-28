package com.wought.plus.engine.player

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class WoughtPlayerStateTest {

    private val baseConfig = WoughtPlayerLaunchConfig(
        sessionId = "pb-1",
        title = "Frieren · Ep 1",
        providerName = "AniFam",
        audioMode = "sub",
        formatLabel = "hls",
        resumePositionMs = 95_000L,
        autoPlay = true,
        preferredSubtitleLang = "en",
        hasPrevEpisode = false,
        hasNextEpisode = true,
    )

    @Test
    fun initializesWithResumeAndHandlesPlayPauseSeekSpeedWithoutReResolving() {
        var s = WoughtPlayerStateMachine.init(baseConfig)
        assertTrue(s.initialized)
        assertTrue(s.isPlaying)
        assertEquals(95_000L, s.positionMs)
        assertEquals(1, s.streamResolveCount)

        s = s.copy(durationMs = 1_440_000L)
        s = WoughtPlayerStateMachine.togglePlayPause(s)
        assertFalse(s.isPlaying)
        s = WoughtPlayerStateMachine.togglePlayPause(s)
        assertTrue(s.isPlaying)

        // Seek forward/backward + clamp bounds
        s = WoughtPlayerStateMachine.seekBy(s, 10_000L)
        assertEquals(105_000L, s.positionMs)
        s = WoughtPlayerStateMachine.seekBy(s, -500_000L)
        assertEquals(0L, s.positionMs)
        s = WoughtPlayerStateMachine.seekTo(s, 9_999_999L)
        assertEquals(1_440_000L, s.positionMs)

        // Speed changes never increment streamResolveCount
        s = WoughtPlayerStateMachine.setSpeed(s, 1.5f)
        assertEquals(1.5f, s.speed, 0.001f)
        assertEquals("1.5x", WoughtPlayerStateMachine.formatSpeed(s.speed))
        assertEquals("1x", WoughtPlayerStateMachine.formatSpeed(1.0f))
        assertEquals(1, s.streamResolveCount)
    }

    @Test
    fun handlesSubtitleAudioQualitySelectionsWithoutInventingOptions() {
        var s = WoughtPlayerStateMachine.init(baseConfig)
        s = WoughtPlayerStateMachine.selectSubtitle(s, "sub:0:1")
        assertFalse(s.subtitlesDisabled)
        assertEquals("sub:0:1", s.selectedSubtitleId)
        s = WoughtPlayerStateMachine.selectSubtitle(s, null)
        assertTrue(s.subtitlesDisabled)
        assertNull(s.selectedSubtitleId)

        s = WoughtPlayerStateMachine.selectAudio(s, "aud:1:0")
        assertEquals("aud:1:0", s.selectedAudioId)

        s = WoughtPlayerStateMachine.selectQuality(s, "vid:0:2")
        assertEquals("vid:0:2", s.selectedQualityId)
        s = WoughtPlayerStateMachine.selectQuality(s, null)
        assertNull(s.selectedQualityId)

        // Only real video tracks with heightPx > 0 are returned, deduplicated & descending
        val dedup = WoughtPlayerStateMachine.deduplicateQualityOptions(
            listOf(
                WoughtTrackOption("a", 0, 0, "?", heightPx = 0, bitrate = 100),
                WoughtTrackOption("b", 0, 1, "720", heightPx = 720, bitrate = 1200),
                WoughtTrackOption("c", 0, 2, "1080", heightPx = 1080, bitrate = 3000),
                WoughtTrackOption("d", 0, 3, "1080-hi", heightPx = 1080, bitrate = 5000),
            )
        )
        assertEquals(listOf("1080p", "720p"), dedup.map { it.label })
        assertEquals("d", dedup[0].id)
        assertEquals(1, s.streamResolveCount)
    }

    @Test
    fun handlesErrorRetryEpisodeTransitionAndBackButtonDismissal() {
        var s = WoughtPlayerStateMachine.init(baseConfig)
        s = WoughtPlayerStateMachine.setError(s, "Network dropped")
        assertEquals("Network dropped", s.errorMessage)
        assertFalse(s.isPlaying)

        s = WoughtPlayerStateMachine.retry(s)
        assertNull(s.errorMessage)
        assertTrue(s.isPlaying)

        s = WoughtPlayerStateMachine.requestEpisode(s, 1)
        assertEquals(1, s.episodeDeltaRequested)

        // Back closes open picker first, then closes overlay
        s = s.copy(activePicker = WoughtPickerTab.SUBTITLES)
        s = WoughtPlayerStateMachine.handleBack(s)
        assertEquals(WoughtPickerTab.NONE, s.activePicker)
        assertFalse(s.closed)

        s = WoughtPlayerStateMachine.handleBack(s)
        assertTrue(s.closed)
        assertFalse(s.isPlaying)
    }

    @Test
    fun formatsPlayerClockAccurately() {
        assertEquals("00:00", WoughtPlayerStateMachine.formatClock(-50L))
        assertEquals("04:12", WoughtPlayerStateMachine.formatClock(252_000L))
        assertEquals("1:02:05", WoughtPlayerStateMachine.formatClock(3_725_000L))
    }
}
