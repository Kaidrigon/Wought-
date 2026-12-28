package com.wought.plus.engine.player

import android.content.Context
import android.graphics.Color
import android.graphics.drawable.GradientDrawable
import android.net.Uri
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.view.Gravity
import android.view.ViewGroup
import android.view.WindowManager
import android.widget.FrameLayout
import android.widget.ImageButton
import androidx.annotation.OptIn
import androidx.appcompat.app.AppCompatActivity
import androidx.core.view.ViewCompat
import androidx.core.view.WindowInsetsCompat
import androidx.media3.common.AudioAttributes
import androidx.media3.common.C
import androidx.media3.common.MediaItem
import androidx.media3.common.MediaMetadata
import androidx.media3.common.MimeTypes
import androidx.media3.common.PlaybackException
import androidx.media3.common.Player
import androidx.media3.common.TrackSelectionOverride
import androidx.media3.common.Tracks
import androidx.media3.common.util.UnstableApi
import androidx.media3.datasource.okhttp.OkHttpDataSource
import androidx.media3.exoplayer.ExoPlayer
import androidx.media3.exoplayer.source.DefaultMediaSourceFactory
import androidx.media3.session.MediaSession
import androidx.media3.ui.PlayerView
import com.wought.plus.engine.core.EngineStreamFormat
import com.wought.plus.engine.core.EngineSubtitleFormat
import com.wought.plus.engine.core.InternalResolvedSource
import com.wought.plus.engine.net.SharedHttpClient

/**
 * Shared fullscreen AndroidX Media3 playback Activity supporting HLS, MP4,
 * external WebVTT/SRT subtitles, audio/subtitle track selection, seeking,
 * audio focus, MediaSession, rotation, background/resume, and disguised
 * MPEG-TS segment sniffing.
 *
 * One single player implementation shared across all native providers.
 */
@OptIn(UnstableApi::class)
class Media3PlaybackActivity : AppCompatActivity() {

    private var player: ExoPlayer? = null
    private var mediaSession: MediaSession? = null
    private var playerView: PlayerView? = null
    private var sessionId: String = ""
    private var ownedHttpClient: SharedHttpClient? = null
    private var lastPositionMs: Long = 0L
    private var lastDurationMs: Long = 0L
    private var endedEmitted: Boolean = false

    private val handler = Handler(Looper.getMainLooper())
    private val progressRunnable = object : Runnable {
        override fun run() {
            val p = player ?: return
            val pos = p.currentPosition.coerceAtLeast(0L)
            val dur = p.duration.takeIf { it != C.TIME_UNSET && it > 0L } ?: 0L
            val buf = p.bufferedPosition.coerceAtLeast(0L)
            lastPositionMs = pos
            if (dur > 0L) lastDurationMs = dur
            if (p.isPlaying) {
                Media3PlaybackBus.emit(
                    sessionId,
                    "timeupdate",
                    mapOf("positionMs" to pos, "durationMs" to dur, "bufferedMs" to buf),
                )
            }
            handler.postDelayed(this, 2000L)
        }
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        window.addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)

        val resolved = Media3PlaybackBus.activeSource
        val activeId = Media3PlaybackBus.activeSessionId
        if (resolved == null || activeId.isNullOrBlank()) {
            finish()
            return
        }
        sessionId = activeId
        lastPositionMs = savedInstanceState?.getLong(KEY_POSITION_MS) ?: Media3PlaybackBus.activeResumeMs

        val root = FrameLayout(this).apply {
            setBackgroundColor(0xFF0A0A0A.toInt())
        }
        val pv = PlayerView(this).apply {
            layoutParams = FrameLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT,
                ViewGroup.LayoutParams.MATCH_PARENT,
            )
            useController = true
            controllerAutoShow = true
            controllerHideOnTouch = true
            controllerShowTimeoutMs = 3500
            setShowBuffering(PlayerView.SHOW_BUFFERING_WHEN_PLAYING)
            setShowSubtitleButton(true)
        }
        val closeSizePx = (44 * resources.displayMetrics.density).toInt()
        val baseMarginPx = (14 * resources.displayMetrics.density).toInt()
        val closeBg = GradientDrawable().apply {
            shape = GradientDrawable.OVAL
            setColor(0x99000000.toInt())
            setStroke((1 * resources.displayMetrics.density).toInt(), 0x55FFFFFF)
        }
        val closeButton = ImageButton(this).apply {
            setImageResource(android.R.drawable.ic_menu_close_clear_cancel)
            setColorFilter(Color.WHITE)
            background = closeBg
            contentDescription = "Close player"
            layoutParams = FrameLayout.LayoutParams(closeSizePx, closeSizePx, Gravity.TOP or Gravity.START).apply {
                setMargins(baseMarginPx, baseMarginPx, 0, 0)
            }
            setOnClickListener { finish() }
        }
        ViewCompat.setOnApplyWindowInsetsListener(closeButton) { view, insets ->
            val bars = insets.getInsets(
                WindowInsetsCompat.Type.statusBars() or WindowInsetsCompat.Type.displayCutout()
            )
            val lp = view.layoutParams as FrameLayout.LayoutParams
            lp.topMargin = baseMarginPx + bars.top
            lp.leftMargin = baseMarginPx + bars.left
            view.layoutParams = lp
            insets
        }
        root.addView(pv)
        root.addView(closeButton)
        setContentView(root)
        ViewCompat.requestApplyInsets(closeButton)
        playerView = pv

        initPlayer(resolved, Media3PlaybackBus.activeTitle, Media3PlaybackBus.activeAutoPlay)
    }

    private fun initPlayer(
        resolved: InternalResolvedSource,
        title: String,
        autoPlay: Boolean,
    ) {
        val http = Media3PlaybackBus.sharedHttpClient ?: SharedHttpClient().also { ownedHttpClient = it }
        val playbackOkHttp = Media3HttpFactory.buildPlaybackClient(http, resolved)
        val dataSourceFactory = OkHttpDataSource.Factory(playbackOkHttp)
        val mediaSourceFactory = DefaultMediaSourceFactory(dataSourceFactory)

        val audioAttrs = AudioAttributes.Builder()
            .setUsage(C.USAGE_MEDIA)
            .setContentType(C.AUDIO_CONTENT_TYPE_MOVIE)
            .build()

        val exo = ExoPlayer.Builder(this)
            .setMediaSourceFactory(mediaSourceFactory)
            .setAudioAttributes(audioAttrs, /* handleAudioFocus = */ true)
            .setHandleAudioBecomingNoisy(true)
            .build()

        val subtitleConfigs = resolved.publicSource.subtitles
            .filter { it.format == EngineSubtitleFormat.VTT || it.format == EngineSubtitleFormat.SRT }
            .map { sub ->
                val mime = if (sub.format == EngineSubtitleFormat.SRT) {
                    MimeTypes.APPLICATION_SUBRIP
                } else {
                    MimeTypes.TEXT_VTT
                }
                val flags = if (sub.isDefault) C.SELECTION_FLAG_DEFAULT else 0
                MediaItem.SubtitleConfiguration.Builder(Uri.parse(sub.url))
                    .setMimeType(mime)
                    .setLanguage(sub.language)
                    .setLabel(sub.label)
                    .setSelectionFlags(flags)
                    .build()
            }

        val mimeType = when (resolved.publicSource.format) {
            EngineStreamFormat.HLS -> MimeTypes.APPLICATION_M3U8
            EngineStreamFormat.MP4 -> MimeTypes.VIDEO_MP4
            EngineStreamFormat.DASH -> MimeTypes.APPLICATION_MPD
            else -> null
        }

        val mediaItemBuilder = MediaItem.Builder()
            .setUri(Uri.parse(resolved.realStreamUrl))
            .setMediaMetadata(MediaMetadata.Builder().setTitle(title).build())
            .setSubtitleConfigurations(subtitleConfigs)
        if (mimeType != null) {
            mediaItemBuilder.setMimeType(mimeType)
        }

        exo.addListener(object : Player.Listener {
            override fun onPlaybackStateChanged(playbackState: Int) {
                when (playbackState) {
                    Player.STATE_BUFFERING ->
                        Media3PlaybackBus.emit(sessionId, "statechange", mapOf("state" to "buffering"))
                    Player.STATE_READY ->
                        Media3PlaybackBus.emit(
                            sessionId,
                            "statechange",
                            mapOf("state" to if (exo.playWhenReady) "playing" else "ready"),
                        )
                    Player.STATE_ENDED -> {
                        if (!endedEmitted) {
                            endedEmitted = true
                            val dur = exo.duration.takeIf { it != C.TIME_UNSET && it > 0L } ?: lastDurationMs
                            Media3PlaybackBus.emit(
                                sessionId,
                                "ended",
                                mapOf("positionMs" to dur, "durationMs" to dur),
                            )
                        }
                    }
                    Player.STATE_IDLE ->
                        Media3PlaybackBus.emit(sessionId, "statechange", mapOf("state" to "idle"))
                }
            }

            override fun onIsPlayingChanged(isPlaying: Boolean) {
                if (!endedEmitted) {
                    Media3PlaybackBus.emit(
                        sessionId,
                        "statechange",
                        mapOf("state" to if (isPlaying) "playing" else "paused"),
                    )
                }
            }

            override fun onTracksChanged(tracks: Tracks) {
                val preferredLang = Media3PlaybackBus.activePreferredSubLang ?: return
                val textGroup = tracks.groups.firstOrNull { group ->
                    group.type == C.TRACK_TYPE_TEXT &&
                        (0 until group.length).any { idx ->
                            val lang = group.getTrackFormat(idx).language.orEmpty()
                            lang.equals(preferredLang, ignoreCase = true) ||
                                lang.startsWith(preferredLang, ignoreCase = true)
                        }
                }
                if (textGroup != null) {
                    val idx = (0 until textGroup.length).first {
                        val lang = textGroup.getTrackFormat(it).language.orEmpty()
                        lang.equals(preferredLang, ignoreCase = true) ||
                            lang.startsWith(preferredLang, ignoreCase = true)
                    }
                    exo.trackSelectionParameters = exo.trackSelectionParameters
                        .buildUpon()
                        .setOverrideForType(TrackSelectionOverride(textGroup.mediaTrackGroup, idx))
                        .build()
                }
            }

            override fun onPlayerError(error: PlaybackException) {
                val pos = exo.currentPosition.coerceAtLeast(0L)
                Media3PlaybackBus.emit(
                    sessionId,
                    "source_failed",
                    mapOf(
                        "positionMs" to pos,
                        "error" to mapOf(
                            "scope" to "playback_engine",
                            "code" to mapPlaybackErrorCode(error),
                            "message" to (error.localizedMessage ?: "Media3 playback error."),
                            "retryable" to (error.errorCode == PlaybackException.ERROR_CODE_IO_NETWORK_CONNECTION_FAILED),
                            "affectsProviderHealth" to false,
                        ),
                    ),
                )
            }
        })

        player = exo
        playerView?.player = exo
        mediaSession = MediaSession.Builder(this, exo).build()

        exo.setMediaItem(mediaItemBuilder.build())
        if (lastPositionMs > 0L) {
            exo.seekTo(lastPositionMs)
        }
        exo.prepare()
        exo.playWhenReady = autoPlay
        handler.post(progressRunnable)
    }

    private fun mapPlaybackErrorCode(error: PlaybackException): String = when (error.errorCode) {
        PlaybackException.ERROR_CODE_IO_NETWORK_CONNECTION_TIMEOUT -> "timeout"
        PlaybackException.ERROR_CODE_IO_NETWORK_CONNECTION_FAILED -> "network"
        PlaybackException.ERROR_CODE_IO_BAD_HTTP_STATUS -> "access_denied"
        PlaybackException.ERROR_CODE_DRM_UNSPECIFIED,
        PlaybackException.ERROR_CODE_DRM_SCHEME_UNSUPPORTED,
        PlaybackException.ERROR_CODE_DRM_LICENSE_ACQUISITION_FAILED -> "drm_protected"
        PlaybackException.ERROR_CODE_DECODING_FAILED,
        PlaybackException.ERROR_CODE_DECODING_FORMAT_UNSUPPORTED -> "unsupported_codec"
        else -> "internal"
    }

    override fun onSaveInstanceState(outState: Bundle) {
        super.onSaveInstanceState(outState)
        outState.putLong(KEY_POSITION_MS, player?.currentPosition?.coerceAtLeast(0L) ?: lastPositionMs)
    }

    override fun onPause() {
        super.onPause()
        player?.pause()
        Media3PlaybackBus.emit(sessionId, "statechange", mapOf("state" to "background"))
    }

    override fun onDestroy() {
        handler.removeCallbacks(progressRunnable)
        player?.let { lastPositionMs = it.currentPosition.coerceAtLeast(0L) }
        mediaSession?.release()
        mediaSession = null
        playerView?.player = null
        player?.release()
        player = null
        ownedHttpClient?.close()
        ownedHttpClient = null
        Media3PlaybackBus.emit(sessionId, "disposed")
        if (isFinishing) {
            Media3PlaybackBus.clearSession()
        }
        super.onDestroy()
    }

    companion object {
        private const val KEY_POSITION_MS = "media3_position_ms"

        fun createIntent(context: Context): android.content.Intent =
            android.content.Intent(context, Media3PlaybackActivity::class.java)
    }
}
