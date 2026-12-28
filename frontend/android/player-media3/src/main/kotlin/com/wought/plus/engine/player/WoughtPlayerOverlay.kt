package com.wought.plus.engine.player

import android.content.pm.ActivityInfo
import android.content.res.ColorStateList
import android.graphics.Color
import android.graphics.Typeface
import android.graphics.drawable.GradientDrawable
import android.net.Uri
import android.os.Handler
import android.os.Looper
import android.text.TextUtils
import android.view.Gravity
import android.view.LayoutInflater
import android.view.View
import android.view.ViewGroup
import android.view.WindowManager
import android.widget.FrameLayout
import android.widget.ImageButton
import android.widget.LinearLayout
import android.widget.ProgressBar
import android.widget.ScrollView
import android.widget.SeekBar
import android.widget.TextView
import androidx.activity.OnBackPressedCallback
import androidx.annotation.OptIn
import androidx.appcompat.app.AppCompatActivity
import androidx.core.view.ViewCompat
import androidx.core.view.WindowCompat
import androidx.core.view.WindowInsetsCompat
import androidx.core.view.WindowInsetsControllerCompat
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
 * Custom in-app Wought+ Media3 playback overlay attached directly inside
 * `MainActivity`'s root view hierarchy (NO separate fullscreen Activity launch!).
 *
 * Uses a `TextureView`-backed `PlayerView` for clean compositing with Wought+'s
 * custom controls and one-tap bottom/overlay pickers for:
 * - Play / Pause, Seek -10s / +10s, interactive SeekBar
 * - Real Media3 Subtitles (Off + embedded/external WebVTT/SRT/ASS)
 * - Real Media3 Audio tracks
 * - Playback speed (0.5x – 2.0x)
 * - Real Media3 Quality tracks (Auto + actual resolutions when >1 exist)
 * - Previous / Next episode transitions
 * - Orientation toggle (portrait ↔ landscape)
 * - Hardware back button handling
 * - Zero player recreation or stream re-resolution when changing tracks/speed
 */
@OptIn(UnstableApi::class)
class WoughtPlayerOverlay(
    private val activity: AppCompatActivity,
    private val resolved: InternalResolvedSource,
    private val config: WoughtPlayerLaunchConfig,
    private val sharedHttpClient: SharedHttpClient,
    private val onDismissed: () -> Unit,
) : FrameLayout(activity) {

    private var player: ExoPlayer? = null
    private var mediaSession: MediaSession? = null
    private var playerView: PlayerView? = null
    private var ownedOriginalOrientation: Int = ActivityInfo.SCREEN_ORIENTATION_UNSPECIFIED
    private var isLandscape: Boolean = false
    private var endedEmitted: Boolean = false
    private var isScrubbing: Boolean = false
    private var controlsVisible: Boolean = true
    private var disposed: Boolean = false
    private var preferredSubApplied: Boolean = false
    private var currentSpeed: Float = 1.0f
    private var lastPositionMs: Long = config.resumePositionMs.coerceAtLeast(0L)
    private var lastDurationMs: Long = 0L
    private var activePicker: WoughtPickerTab = WoughtPickerTab.NONE

    private var subtitleOptions: List<WoughtTrackOption> = emptyList()
    private var audioOptions: List<WoughtTrackOption> = emptyList()
    private var qualityOptions: List<WoughtTrackOption> = emptyList()

    private val subtitleGroups = HashMap<String, Tracks.Group>()
    private val audioGroups = HashMap<String, Tracks.Group>()
    private val qualityGroups = HashMap<String, Tracks.Group>()

    private val density = resources.displayMetrics.density
    private fun dp(value: Int): Int = (value * density).toInt()

    private val accentColor = Color.parseColor("#59E7CB")
    private val surfaceBg = Color.parseColor("#E60A0F0F")
    private val pillBgColor = Color.parseColor("#B80D1414")
    private val mutedText = Color.parseColor("#B8C7C3")
    private val dangerColor = Color.parseColor("#F08A81")

    private lateinit var controlsContainer: FrameLayout
    private lateinit var loadingSpinner: ProgressBar
    private lateinit var errorCard: LinearLayout
    private lateinit var errorText: TextView
    private lateinit var playPauseBtn: ImageButton
    private lateinit var seekBar: SeekBar
    private lateinit var currentTimeView: TextView
    private lateinit var totalTimeView: TextView
    private lateinit var subBtn: TextView
    private lateinit var audioBtn: TextView
    private lateinit var speedBtn: TextView
    private lateinit var qualityBtn: TextView
    private lateinit var pickerBackdrop: FrameLayout
    private lateinit var pickerTitle: TextView
    private lateinit var pickerList: LinearLayout

    private val handler = Handler(Looper.getMainLooper())
    private val hideControlsRunnable = Runnable {
        if (player?.isPlaying == true && activePicker == WoughtPickerTab.NONE && errorCard.visibility != View.VISIBLE) {
            setControlsVisible(false)
        }
    }
    private val progressRunnable = object : Runnable {
        override fun run() {
            val p = player ?: return
            val pos = p.currentPosition.coerceAtLeast(0L)
            val dur = p.duration.takeIf { it != C.TIME_UNSET && it > 0L } ?: 0L
            val buf = p.bufferedPosition.coerceAtLeast(0L)
            lastPositionMs = pos
            if (dur > 0L) lastDurationMs = dur
            if (!isScrubbing) {
                currentTimeView.text = WoughtPlayerStateMachine.formatClock(pos)
                totalTimeView.text = if (dur > 0L) WoughtPlayerStateMachine.formatClock(dur) else "--:--"
                if (dur > 0L) {
                    seekBar.max = (dur / 1000L).toInt().coerceAtLeast(1)
                    seekBar.progress = (pos / 1000L).toInt().coerceIn(0, seekBar.max)
                    seekBar.secondaryProgress = (buf / 1000L).toInt().coerceIn(0, seekBar.max)
                }
            }
            if (p.isPlaying) {
                Media3PlaybackBus.emit(
                    config.sessionId,
                    "timeupdate",
                    mapOf("positionMs" to pos, "durationMs" to dur, "bufferedMs" to buf),
                )
            }
            handler.postDelayed(this, 500L)
        }
    }

    private val backCallback = object : OnBackPressedCallback(true) {
        override fun handleOnBackPressed() {
            if (activePicker != WoughtPickerTab.NONE) {
                closePicker()
            } else {
                closeOverlay()
            }
        }
    }

    init {
        setBackgroundColor(Color.parseColor("#040606"))
        isClickable = true
        isFocusable = true
        isFocusableInTouchMode = true
        elevation = dp(40).toFloat()

        buildViewHierarchy()
        attachInsetsAndGestures()
    }

    private fun pillBackground(strokeColor: Int = Color.parseColor("#5559E7CB"), bg: Int = pillBgColor): GradientDrawable =
        GradientDrawable().apply {
            shape = GradientDrawable.RECTANGLE
            cornerRadius = dp(6).toFloat()
            setColor(bg)
            setStroke(dp(1), strokeColor)
        }

    private fun circleBackground(strokeColor: Int, bg: Int = Color.parseColor("#C2091211")): GradientDrawable =
        GradientDrawable().apply {
            shape = GradientDrawable.OVAL
            setColor(bg)
            setStroke(dp(2), strokeColor)
        }

    private fun buildPillButton(text: String, onClick: () -> Unit): TextView =
        TextView(activity).apply {
            this.text = text
            setTextColor(Color.WHITE)
            textSize = 11f
            typeface = Typeface.create(Typeface.MONOSPACE, Typeface.BOLD)
            setPadding(dp(10), dp(7), dp(10), dp(7))
            background = pillBackground(Color.parseColor("#44FFFFFF"))
            setOnClickListener {
                onClick()
                scheduleAutoHide()
            }
        }

    private fun buildViewHierarchy() {
        // 1. Real TextureView-backed Media3 surface
        val pv = LayoutInflater.from(activity).inflate(R.layout.wought_player_surface, this, false) as PlayerView
        pv.layoutParams = LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT)
        addView(pv)
        playerView = pv

        // 2. Buffering spinner
        loadingSpinner = ProgressBar(activity).apply {
            indeterminateTintList = ColorStateList.valueOf(accentColor)
            layoutParams = LayoutParams(dp(44), dp(44), Gravity.CENTER)
            visibility = View.VISIBLE
        }
        addView(loadingSpinner)

        // 3. Controls container (custom Wought+ chrome)
        controlsContainer = FrameLayout(activity).apply {
            layoutParams = LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT)
        }

        // Top gradient bar
        val topBar = LinearLayout(activity).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
            setPadding(dp(12), dp(12), dp(12), dp(16))
            background = GradientDrawable(
                GradientDrawable.Orientation.TOP_BOTTOM,
                intArrayOf(Color.parseColor("#CC050808"), Color.TRANSPARENT),
            )
            layoutParams = LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT, Gravity.TOP)
        }

        val closeBtn = ImageButton(activity).apply {
            setImageResource(android.R.drawable.ic_menu_revert)
            setColorFilter(Color.WHITE)
            background = circleBackground(Color.parseColor("#44FFFFFF"), Color.parseColor("#990A1010"))
            contentDescription = "Back to Wought+"
            layoutParams = LinearLayout.LayoutParams(dp(40), dp(40))
            setOnClickListener { closeOverlay() }
        }
        topBar.addView(closeBtn)

        val titleCol = LinearLayout(activity).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(dp(10), 0, dp(8), 0)
            layoutParams = LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f)
        }
        val titleView = TextView(activity).apply {
            text = config.title
            setTextColor(Color.WHITE)
            textSize = 14f
            typeface = Typeface.DEFAULT_BOLD
            maxLines = 1
            ellipsize = TextUtils.TruncateAt.END
        }
        val metaView = TextView(activity).apply {
            text = "${config.providerName.uppercase()} · ${config.audioMode.uppercase()} · ${config.formatLabel.uppercase()} · MEDIA3"
            setTextColor(accentColor)
            textSize = 10f
            typeface = Typeface.create(Typeface.MONOSPACE, Typeface.BOLD)
            maxLines = 1
            ellipsize = TextUtils.TruncateAt.END
        }
        titleCol.addView(titleView)
        titleCol.addView(metaView)
        topBar.addView(titleCol)

        val quickRow = LinearLayout(activity).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
        }
        subBtn = buildPillButton("CC") { openPicker(WoughtPickerTab.SUBTITLES) }.apply {
            layoutParams = LinearLayout.LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT).apply {
                marginEnd = dp(6)
            }
        }
        audioBtn = buildPillButton("AUD") { openPicker(WoughtPickerTab.AUDIO) }.apply {
            layoutParams = LinearLayout.LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT).apply {
                marginEnd = dp(6)
            }
        }
        speedBtn = buildPillButton("1x") { openPicker(WoughtPickerTab.SPEED) }.apply {
            layoutParams = LinearLayout.LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT).apply {
                marginEnd = dp(6)
            }
        }
        qualityBtn = buildPillButton("AUTO") { openPicker(WoughtPickerTab.QUALITY) }.apply {
            visibility = View.GONE
        }
        quickRow.addView(subBtn)
        quickRow.addView(audioBtn)
        quickRow.addView(speedBtn)
        quickRow.addView(qualityBtn)
        topBar.addView(quickRow)
        controlsContainer.addView(topBar)

        // Center playback controls (-10s, Play/Pause, +10s)
        val centerRow = LinearLayout(activity).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER
            layoutParams = LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT, Gravity.CENTER)
        }
        val seekBackBtn = buildPillButton("-10s") {
            seekBy(-WoughtPlayerStateMachine.SEEK_STEP_MS)
        }.apply {
            textSize = 12f
            setPadding(dp(14), dp(10), dp(14), dp(10))
            layoutParams = LinearLayout.LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT).apply {
                marginEnd = dp(24)
            }
        }
        playPauseBtn = ImageButton(activity).apply {
            setImageResource(android.R.drawable.ic_media_pause)
            setColorFilter(accentColor)
            background = circleBackground(accentColor)
            contentDescription = "Play or Pause"
            layoutParams = LinearLayout.LayoutParams(dp(64), dp(64))
            setOnClickListener {
                togglePlayPause()
                scheduleAutoHide()
            }
        }
        val seekFwdBtn = buildPillButton("+10s") {
            seekBy(WoughtPlayerStateMachine.SEEK_STEP_MS)
        }.apply {
            textSize = 12f
            setPadding(dp(14), dp(10), dp(14), dp(10))
            layoutParams = LinearLayout.LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT).apply {
                marginStart = dp(24)
            }
        }
        centerRow.addView(seekBackBtn)
        centerRow.addView(playPauseBtn)
        centerRow.addView(seekFwdBtn)
        controlsContainer.addView(centerRow)

        // Bottom timeline + episode/rotation bar
        val bottomWrap = LinearLayout(activity).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(dp(14), dp(18), dp(14), dp(12))
            background = GradientDrawable(
                GradientDrawable.Orientation.BOTTOM_TOP,
                intArrayOf(Color.parseColor("#DD050808"), Color.TRANSPARENT),
            )
            layoutParams = LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT, Gravity.BOTTOM)
        }

        val scrubRow = LinearLayout(activity).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
        }
        currentTimeView = TextView(activity).apply {
            text = "00:00"
            setTextColor(Color.WHITE)
            textSize = 11f
            typeface = Typeface.create(Typeface.MONOSPACE, Typeface.BOLD)
            minWidth = dp(48)
        }
        seekBar = SeekBar(activity).apply {
            layoutParams = LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f).apply {
                marginStart = dp(6)
                marginEnd = dp(6)
            }
            progressTintList = ColorStateList.valueOf(accentColor)
            thumbTintList = ColorStateList.valueOf(accentColor)
            secondaryProgressTintList = ColorStateList.valueOf(Color.parseColor("#6659E7CB"))
            progressBackgroundTintList = ColorStateList.valueOf(Color.parseColor("#55FFFFFF"))
            setOnSeekBarChangeListener(object : SeekBar.OnSeekBarChangeListener {
                override fun onProgressChanged(sb: SeekBar?, progress: Int, fromUser: Boolean) {
                    if (fromUser) {
                        currentTimeView.text = WoughtPlayerStateMachine.formatClock(progress * 1000L)
                    }
                }
                override fun onStartTrackingTouch(sb: SeekBar?) {
                    isScrubbing = true
                    handler.removeCallbacks(hideControlsRunnable)
                }
                override fun onStopTrackingTouch(sb: SeekBar?) {
                    isScrubbing = false
                    val target = (sb?.progress ?: 0) * 1000L
                    seekTo(target)
                    scheduleAutoHide()
                }
            })
        }
        totalTimeView = TextView(activity).apply {
            text = "--:--"
            setTextColor(mutedText)
            textSize = 11f
            typeface = Typeface.create(Typeface.MONOSPACE, Typeface.NORMAL)
            gravity = Gravity.END
            minWidth = dp(48)
        }
        scrubRow.addView(currentTimeView)
        scrubRow.addView(seekBar)
        scrubRow.addView(totalTimeView)
        bottomWrap.addView(scrubRow)

        val actionRow = LinearLayout(activity).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
            setPadding(0, dp(8), 0, 0)
        }
        val prevBtn = buildPillButton("◀ PREV EP") {
            requestEpisode(-1)
        }.apply {
            isEnabled = config.hasPrevEpisode
            alpha = if (config.hasPrevEpisode) 1f else 0.35f
            layoutParams = LinearLayout.LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT).apply {
                marginEnd = dp(8)
            }
        }
        val nextBtn = buildPillButton("NEXT EP ▶") {
            requestEpisode(1)
        }.apply {
            isEnabled = config.hasNextEpisode
            alpha = if (config.hasNextEpisode) 1f else 0.35f
        }
        val spacer = View(activity).apply {
            layoutParams = LinearLayout.LayoutParams(0, 1, 1f)
        }
        val rotateBtn = buildPillButton("ROTATE") {
            toggleOrientation()
        }
        actionRow.addView(prevBtn)
        actionRow.addView(nextBtn)
        actionRow.addView(spacer)
        actionRow.addView(rotateBtn)
        bottomWrap.addView(actionRow)
        controlsContainer.addView(bottomWrap)

        addView(controlsContainer)

        // 4. Error card
        errorCard = LinearLayout(activity).apply {
            orientation = LinearLayout.VERTICAL
            gravity = Gravity.CENTER
            setPadding(dp(22), dp(20), dp(22), dp(20))
            background = pillBackground(dangerColor, surfaceBg)
            layoutParams = LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT, Gravity.CENTER).apply {
                marginStart = dp(24)
                marginEnd = dp(24)
            }
            visibility = View.GONE
        }
        errorText = TextView(activity).apply {
            setTextColor(Color.WHITE)
            textSize = 13f
            gravity = Gravity.CENTER
            setPadding(0, 0, 0, dp(14))
        }
        val errBtns = LinearLayout(activity).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER
        }
        val retryBtn = buildPillButton("RETRY") {
            errorCard.visibility = View.GONE
            loadingSpinner.visibility = View.VISIBLE
            player?.prepare()
            player?.play()
        }.apply {
            background = pillBackground(accentColor, Color.parseColor("#2B59E7CB"))
            setTextColor(accentColor)
            layoutParams = LinearLayout.LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT).apply {
                marginEnd = dp(10)
            }
        }
        val errCloseBtn = buildPillButton("CLOSE") { closeOverlay() }
        errBtns.addView(retryBtn)
        errBtns.addView(errCloseBtn)
        errorCard.addView(errorText)
        errorCard.addView(errBtns)
        addView(errorCard)

        // 5. Accessible one-tap picker overlay (Subtitles / Audio / Speed / Quality)
        pickerBackdrop = FrameLayout(activity).apply {
            setBackgroundColor(Color.parseColor("#AA000000"))
            layoutParams = LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT)
            visibility = View.GONE
            setOnClickListener { closePicker() }
        }
        val pickerCard = LinearLayout(activity).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(dp(16), dp(14), dp(16), dp(14))
            background = pillBackground(Color.parseColor("#5559E7CB"), surfaceBg)
            layoutParams = LayoutParams(dp(300), ViewGroup.LayoutParams.WRAP_CONTENT, Gravity.CENTER)
            isClickable = true
        }
        val pickerHeader = LinearLayout(activity).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
            setPadding(0, 0, 0, dp(8))
        }
        pickerTitle = TextView(activity).apply {
            setTextColor(accentColor)
            textSize = 12f
            typeface = Typeface.create(Typeface.MONOSPACE, Typeface.BOLD)
            layoutParams = LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f)
        }
        val pickerClose = buildPillButton("DONE") { closePicker() }
        pickerHeader.addView(pickerTitle)
        pickerHeader.addView(pickerClose)
        pickerCard.addView(pickerHeader)

        val scroll = ScrollView(activity).apply {
            layoutParams = LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT)
        }
        pickerList = LinearLayout(activity).apply {
            orientation = LinearLayout.VERTICAL
        }
        scroll.addView(pickerList)
        pickerCard.addView(scroll)
        pickerBackdrop.addView(pickerCard)
        addView(pickerBackdrop)
    }

    private fun attachInsetsAndGestures() {
        setOnClickListener {
            if (activePicker != WoughtPickerTab.NONE) return@setOnClickListener
            setControlsVisible(!controlsVisible)
            if (controlsVisible) scheduleAutoHide()
        }
        ViewCompat.setOnApplyWindowInsetsListener(controlsContainer) { view, insets ->
            val bars = insets.getInsets(WindowInsetsCompat.Type.systemBars() or WindowInsetsCompat.Type.displayCutout())
            view.setPadding(bars.left, bars.top, bars.right, bars.bottom)
            insets
        }
    }

    fun showAndStart() {
        ownedOriginalOrientation = activity.requestedOrientation
        activity.window.addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
        hideSystemBars()
        activity.onBackPressedDispatcher.addCallback(activity, backCallback)
        val rootContent = activity.findViewById<FrameLayout>(android.R.id.content)
        rootContent.addView(
            this,
            LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT),
        )
        ViewCompat.requestApplyInsets(controlsContainer)
        initPlayer()
        scheduleAutoHide()
    }

    private fun hideSystemBars() {
        WindowCompat.getInsetsController(activity.window, this).apply {
            systemBarsBehavior = WindowInsetsControllerCompat.BEHAVIOR_SHOW_TRANSIENT_BARS_BY_SWIPE
            hide(WindowInsetsCompat.Type.systemBars())
        }
    }

    private fun restoreSystemBars() {
        WindowCompat.getInsetsController(activity.window, this)
            .show(WindowInsetsCompat.Type.systemBars())
    }

    private fun initPlayer() {
        val playbackOkHttp = Media3HttpFactory.buildPlaybackClient(sharedHttpClient, resolved)
        val dataSourceFactory = OkHttpDataSource.Factory(playbackOkHttp)
        val mediaSourceFactory = DefaultMediaSourceFactory(dataSourceFactory)

        val audioAttrs = AudioAttributes.Builder()
            .setUsage(C.USAGE_MEDIA)
            .setContentType(C.AUDIO_CONTENT_TYPE_MOVIE)
            .build()

        val exo = ExoPlayer.Builder(activity)
            .setMediaSourceFactory(mediaSourceFactory)
            .setAudioAttributes(audioAttrs, /* handleAudioFocus = */ true)
            .setHandleAudioBecomingNoisy(true)
            .build()

        val subtitleConfigs = resolved.publicSource.subtitles
            .filter {
                it.format == EngineSubtitleFormat.VTT ||
                    it.format == EngineSubtitleFormat.SRT ||
                    it.format == EngineSubtitleFormat.ASS ||
                    it.format == EngineSubtitleFormat.SSA
            }
            .map { sub ->
                val mime = when (sub.format) {
                    EngineSubtitleFormat.SRT -> MimeTypes.APPLICATION_SUBRIP
                    EngineSubtitleFormat.ASS, EngineSubtitleFormat.SSA -> MimeTypes.TEXT_SSA
                    else -> MimeTypes.TEXT_VTT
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
            .setMediaMetadata(MediaMetadata.Builder().setTitle(config.title).build())
            .setSubtitleConfigurations(subtitleConfigs)
        if (mimeType != null) mediaItemBuilder.setMimeType(mimeType)

        exo.addListener(object : Player.Listener {
            override fun onPlaybackStateChanged(playbackState: Int) {
                when (playbackState) {
                    Player.STATE_BUFFERING -> {
                        loadingSpinner.visibility = View.VISIBLE
                        Media3PlaybackBus.emit(config.sessionId, "statechange", mapOf("state" to "buffering"))
                    }
                    Player.STATE_READY -> {
                        loadingSpinner.visibility = View.GONE
                        errorCard.visibility = View.GONE
                        Media3PlaybackBus.emit(
                            config.sessionId,
                            "statechange",
                            mapOf("state" to if (exo.playWhenReady) "playing" else "ready"),
                        )
                    }
                    Player.STATE_ENDED -> {
                        loadingSpinner.visibility = View.GONE
                        setControlsVisible(true)
                        if (!endedEmitted) {
                            endedEmitted = true
                            val dur = exo.duration.takeIf { it != C.TIME_UNSET && it > 0L } ?: lastDurationMs
                            Media3PlaybackBus.emit(
                                config.sessionId,
                                "ended",
                                mapOf("positionMs" to dur, "durationMs" to dur),
                            )
                        }
                    }
                    Player.STATE_IDLE -> {
                        Media3PlaybackBus.emit(config.sessionId, "statechange", mapOf("state" to "idle"))
                    }
                }
            }

            override fun onIsPlayingChanged(isPlaying: Boolean) {
                playPauseBtn.setImageResource(
                    if (isPlaying) android.R.drawable.ic_media_pause else android.R.drawable.ic_media_play
                )
                if (isPlaying) scheduleAutoHide() else setControlsVisible(true)
                if (!endedEmitted) {
                    Media3PlaybackBus.emit(
                        config.sessionId,
                        "statechange",
                        mapOf("state" to if (isPlaying) "playing" else "paused"),
                    )
                }
            }

            override fun onTracksChanged(tracks: Tracks) {
                refreshRealTracks(exo, tracks)
            }

            override fun onPlayerError(error: PlaybackException) {
                loadingSpinner.visibility = View.GONE
                setControlsVisible(true)
                val msg = error.localizedMessage ?: "Media3 playback error."
                errorText.text = "${config.providerName} playback error:\n$msg"
                errorCard.visibility = View.VISIBLE
                val pos = exo.currentPosition.coerceAtLeast(0L)
                Media3PlaybackBus.emit(
                    config.sessionId,
                    "source_failed",
                    mapOf(
                        "positionMs" to pos,
                        "error" to mapOf(
                            "scope" to "playback_engine",
                            "code" to mapPlaybackErrorCode(error),
                            "message" to msg,
                            "retryable" to true,
                            "affectsProviderHealth" to false,
                        ),
                    ),
                )
            }
        })

        player = exo
        playerView?.player = exo
        mediaSession = MediaSession.Builder(activity, exo).build()

        exo.setMediaItem(mediaItemBuilder.build())
        if (lastPositionMs > 0L) exo.seekTo(lastPositionMs)
        exo.prepare()
        exo.playWhenReady = config.autoPlay
        handler.post(progressRunnable)
    }

    private fun refreshRealTracks(exo: ExoPlayer, tracks: Tracks) {
        val subs = mutableListOf<WoughtTrackOption>()
        val audios = mutableListOf<WoughtTrackOption>()
        val videos = mutableListOf<WoughtTrackOption>()
        subtitleGroups.clear()
        audioGroups.clear()
        qualityGroups.clear()

        tracks.groups.forEachIndexed { gIdx, group ->
            for (tIdx in 0 until group.length) {
                if (!group.isTrackSupported(tIdx)) continue
                val fmt = group.getTrackFormat(tIdx)
                val selected = group.isTrackSelected(tIdx)
                when (group.type) {
                    C.TRACK_TYPE_TEXT -> {
                        val id = "sub:$gIdx:$tIdx"
                        val lang = fmt.language.orEmpty()
                        val label = fmt.label?.takeIf { it.isNotBlank() }
                            ?: lang.takeIf { it.isNotBlank() }?.uppercase()
                            ?: "Subtitle ${subs.size + 1}"
                        subs.add(WoughtTrackOption(id, gIdx, tIdx, label, lang, selected))
                        subtitleGroups[id] = group
                    }
                    C.TRACK_TYPE_AUDIO -> {
                        val id = "aud:$gIdx:$tIdx"
                        val lang = fmt.language.orEmpty()
                        val label = fmt.label?.takeIf { it.isNotBlank() }
                            ?: lang.takeIf { it.isNotBlank() }?.uppercase()
                            ?: "${config.audioMode.uppercase()} Track ${audios.size + 1}"
                        audios.add(WoughtTrackOption(id, gIdx, tIdx, label, lang, selected))
                        audioGroups[id] = group
                    }
                    C.TRACK_TYPE_VIDEO -> {
                        val id = "vid:$gIdx:$tIdx"
                        videos.add(
                            WoughtTrackOption(
                                id = id,
                                groupIndex = gIdx,
                                trackIndex = tIdx,
                                label = if (fmt.height > 0) "${fmt.height}p" else "Video",
                                selected = selected,
                                heightPx = fmt.height.coerceAtLeast(0),
                                bitrate = fmt.bitrate.coerceAtLeast(0),
                            )
                        )
                        qualityGroups[id] = group
                    }
                }
            }
        }

        subtitleOptions = subs
        audioOptions = audios
        qualityOptions = WoughtPlayerStateMachine.deduplicateQualityOptions(videos)

        // Apply preferred subtitle language ONCE on initial load (never overrides manual user choice).
        if (!preferredSubApplied && subs.isNotEmpty() && !config.preferredSubtitleLang.isNullOrBlank()) {
            val wanted = config.preferredSubtitleLang
            val match = subs.firstOrNull {
                it.language.equals(wanted, ignoreCase = true) || it.language.startsWith(wanted, ignoreCase = true)
            }
            if (match != null) {
                preferredSubApplied = true
                applySubtitleSelection(match.id)
            }
        }

        val subsDisabled = exo.trackSelectionParameters.disabledTrackTypes.contains(C.TRACK_TYPE_TEXT)
        subBtn.text = if (subs.isEmpty()) "CC —" else if (subsDisabled) "CC OFF" else "CC ON"
        audioBtn.text = if (audios.size > 1) "AUD (${audios.size})" else "AUD"
        if (qualityOptions.size > 1) {
            val activeQ = qualityOptions.firstOrNull { it.selected }
            qualityBtn.text = activeQ?.label ?: "AUTO"
            qualityBtn.visibility = View.VISIBLE
        } else {
            qualityBtn.visibility = View.GONE
        }
    }

    private fun applySubtitleSelection(optionId: String?) {
        val exo = player ?: return
        preferredSubApplied = true
        if (optionId == null) {
            exo.trackSelectionParameters = exo.trackSelectionParameters.buildUpon()
                .clearOverridesOfType(C.TRACK_TYPE_TEXT)
                .setTrackTypeDisabled(C.TRACK_TYPE_TEXT, true)
                .build()
            subBtn.text = "CC OFF"
        } else {
            val group = subtitleGroups[optionId] ?: return
            val opt = subtitleOptions.firstOrNull { it.id == optionId } ?: return
            exo.trackSelectionParameters = exo.trackSelectionParameters.buildUpon()
                .setTrackTypeDisabled(C.TRACK_TYPE_TEXT, false)
                .setOverrideForType(TrackSelectionOverride(group.mediaTrackGroup, opt.trackIndex))
                .build()
            subBtn.text = "CC ON"
        }
    }

    private fun applyAudioSelection(optionId: String) {
        val exo = player ?: return
        val group = audioGroups[optionId] ?: return
        val opt = audioOptions.firstOrNull { it.id == optionId } ?: return
        exo.trackSelectionParameters = exo.trackSelectionParameters.buildUpon()
            .setOverrideForType(TrackSelectionOverride(group.mediaTrackGroup, opt.trackIndex))
            .build()
    }

    private fun applyQualitySelection(optionId: String?) {
        val exo = player ?: return
        if (optionId == null) {
            exo.trackSelectionParameters = exo.trackSelectionParameters.buildUpon()
                .clearOverridesOfType(C.TRACK_TYPE_VIDEO)
                .build()
            qualityBtn.text = "AUTO"
        } else {
            val group = qualityGroups[optionId] ?: return
            val opt = qualityOptions.firstOrNull { it.id == optionId } ?: return
            exo.trackSelectionParameters = exo.trackSelectionParameters.buildUpon()
                .setOverrideForType(TrackSelectionOverride(group.mediaTrackGroup, opt.trackIndex))
                .build()
            qualityBtn.text = opt.label
        }
    }

    private fun openPicker(tab: WoughtPickerTab) {
        activePicker = tab
        handler.removeCallbacks(hideControlsRunnable)
        pickerList.removeAllViews()

        fun addRow(label: String, selected: Boolean, onTap: () -> Unit) {
            val row = TextView(activity).apply {
                text = if (selected) "●  $label" else "    $label"
                setTextColor(if (selected) accentColor else Color.WHITE)
                textSize = 13f
                typeface = if (selected) Typeface.DEFAULT_BOLD else Typeface.DEFAULT
                setPadding(dp(12), dp(12), dp(12), dp(12))
                background = if (selected) pillBackground(accentColor, Color.parseColor("#2459E7CB")) else null
                setOnClickListener {
                    onTap()
                    closePicker()
                }
            }
            pickerList.addView(row)
        }

        when (tab) {
            WoughtPickerTab.SUBTITLES -> {
                pickerTitle.text = "SUBTITLES"
                val disabled = player?.trackSelectionParameters?.disabledTrackTypes?.contains(C.TRACK_TYPE_TEXT) == true
                addRow("Off", disabled || subtitleOptions.none { it.selected }) {
                    applySubtitleSelection(null)
                }
                if (subtitleOptions.isEmpty()) {
                    addRow("No subtitles reported by stream", false) {}
                } else {
                    subtitleOptions.forEach { opt ->
                        val label = if (opt.language.isNotBlank() && !opt.label.contains(opt.language, true)) {
                            "${opt.label} (${opt.language.uppercase()})"
                        } else {
                            opt.label
                        }
                        addRow(label, !disabled && opt.selected) {
                            applySubtitleSelection(opt.id)
                        }
                    }
                }
            }
            WoughtPickerTab.AUDIO -> {
                pickerTitle.text = "AUDIO TRACKS"
                if (audioOptions.isEmpty()) {
                    addRow("${config.audioMode.uppercase()} (Single stream track)", true) {}
                } else {
                    audioOptions.forEach { opt ->
                        addRow(opt.label, opt.selected) {
                            applyAudioSelection(opt.id)
                        }
                    }
                }
            }
            WoughtPickerTab.SPEED -> {
                pickerTitle.text = "PLAYBACK SPEED"
                WoughtPlayerStateMachine.PLAYBACK_SPEEDS.forEach { spd ->
                    val active = kotlin.math.abs(currentSpeed - spd) < 0.01f
                    addRow(WoughtPlayerStateMachine.formatSpeed(spd), active) {
                        currentSpeed = WoughtPlayerStateMachine.normalizeSpeed(spd)
                        player?.setPlaybackSpeed(currentSpeed)
                        speedBtn.text = WoughtPlayerStateMachine.formatSpeed(currentSpeed)
                    }
                }
            }
            WoughtPickerTab.QUALITY -> {
                pickerTitle.text = "VIDEO QUALITY"
                val hasOverride = player?.trackSelectionParameters?.overrides?.values?.any {
                    it.type == C.TRACK_TYPE_VIDEO
                } == true
                addRow("Auto", !hasOverride) {
                    applyQualitySelection(null)
                }
                qualityOptions.forEach { opt ->
                    addRow(opt.label, hasOverride && opt.selected) {
                        applyQualitySelection(opt.id)
                    }
                }
            }
            WoughtPickerTab.NONE -> return
        }

        pickerBackdrop.visibility = View.VISIBLE
    }

    private fun closePicker() {
        activePicker = WoughtPickerTab.NONE
        pickerBackdrop.visibility = View.GONE
        scheduleAutoHide()
    }

    private fun togglePlayPause() {
        val exo = player ?: return
        if (exo.isPlaying) exo.pause() else exo.play()
    }

    private fun seekBy(deltaMs: Long) {
        val exo = player ?: return
        val dur = exo.duration.takeIf { it != C.TIME_UNSET && it > 0L } ?: lastDurationMs
        val target = WoughtPlayerStateMachine.clampSeekTarget(exo.currentPosition.coerceAtLeast(0L), deltaMs, dur)
        exo.seekTo(target)
        currentTimeView.text = WoughtPlayerStateMachine.formatClock(target)
    }

    private fun seekTo(targetMs: Long) {
        val exo = player ?: return
        val dur = exo.duration.takeIf { it != C.TIME_UNSET && it > 0L } ?: lastDurationMs
        val target = WoughtPlayerStateMachine.clampSeekTarget(targetMs, 0L, dur)
        exo.seekTo(target)
    }

    private fun requestEpisode(delta: Int) {
        val pos = player?.currentPosition?.coerceAtLeast(0L) ?: lastPositionMs
        Media3PlaybackBus.emit(
            config.sessionId,
            "navigate_episode",
            mapOf("delta" to delta, "positionMs" to pos, "durationMs" to lastDurationMs),
        )
        closeOverlay()
    }

    private fun toggleOrientation() {
        isLandscape = !isLandscape
        activity.requestedOrientation = if (isLandscape) {
            ActivityInfo.SCREEN_ORIENTATION_SENSOR_LANDSCAPE
        } else {
            ActivityInfo.SCREEN_ORIENTATION_UNSPECIFIED
        }
    }

    private fun setControlsVisible(visible: Boolean) {
        controlsVisible = visible
        controlsContainer.visibility = if (visible) View.VISIBLE else View.GONE
    }

    private fun scheduleAutoHide() {
        handler.removeCallbacks(hideControlsRunnable)
        handler.postDelayed(hideControlsRunnable, 3500L)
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

    fun pauseForHostLifecycle() {
        player?.pause()
        Media3PlaybackBus.emit(config.sessionId, "statechange", mapOf("state" to "background"))
    }

    fun closeOverlay() {
        if (disposed) return
        disposed = true
        handler.removeCallbacks(progressRunnable)
        handler.removeCallbacks(hideControlsRunnable)
        backCallback.remove()

        player?.let { lastPositionMs = it.currentPosition.coerceAtLeast(0L) }
        mediaSession?.release()
        mediaSession = null
        playerView?.player = null
        player?.release()
        player = null

        restoreSystemBars()
        activity.window.clearFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
        activity.requestedOrientation = ownedOriginalOrientation

        (parent as? ViewGroup)?.removeView(this)
        Media3PlaybackBus.emit(
            config.sessionId,
            "disposed",
            mapOf("positionMs" to lastPositionMs, "durationMs" to lastDurationMs),
        )
        onDismissed()
    }
}
