package com.wought.plus.engine.anifam

import com.google.gson.JsonElement
import com.google.gson.JsonParser
import com.google.gson.annotations.SerializedName
import com.wought.plus.engine.core.AudioMode
import com.wought.plus.engine.core.EngineError
import com.wought.plus.engine.core.EngineErrorCode
import com.wought.plus.engine.core.EngineException
import com.wought.plus.engine.core.EngineStreamFormat
import com.wought.plus.engine.core.EngineSubtitleFormat
import com.wought.plus.engine.core.FailureScope
import com.wought.plus.engine.core.GenreItem
import com.wought.plus.engine.core.InternalResolvedSource
import com.wought.plus.engine.core.MediaKind
import com.wought.plus.engine.core.NormalizedStreamSource
import com.wought.plus.engine.core.PlaybackHeaderDescriptor
import com.wought.plus.engine.core.ProviderEpisodeItem
import com.wought.plus.engine.core.ProviderMediaDetails
import com.wought.plus.engine.core.ProviderSearchItem
import com.wought.plus.engine.core.ProviderSearchResult
import com.wought.plus.engine.core.SkipWindow
import com.wought.plus.engine.core.SubtitleAsset
import java.net.URI

data class AniFamGenreDto(
    val id: Int = 0,
    val slug: String = "",
    val name: String = "",
    val image: String? = null,
)

data class AniFamAnimeItemDto(
    val id: Int = 0,
    val slug: String? = null,
    val title: String? = null,
    val name: String? = null,
    @SerializedName("title_jp") val titleJp: String? = null,
    @SerializedName("title_romaji") val titleRomaji: String? = null,
    val poster: String? = null,
    val banner: String? = null,
    val type: String? = null,
    val sub: Int? = null,
    val dub: Int? = null,
    val eps: Int? = null,
    val score: Double? = null,
    val status: String? = null,
    val synopsis: String? = null,
)

data class AniFamBrowseMetaDto(
    val page: Int? = null,
    @SerializedName("has_more") val hasMore: Boolean? = null,
)

data class AniFamBrowseResponseDto(
    val data: List<AniFamAnimeItemDto> = emptyList(),
    val meta: AniFamBrowseMetaDto? = null,
)

data class AniFamEpisodeItemDto(
    val id: Int = 0,
    val number: Double? = 1.0,
    val title: String? = null,
    @SerializedName("is_filler") val isFiller: JsonElement? = null,
    @SerializedName("has_sub") val hasSub: JsonElement? = null,
    @SerializedName("has_dub") val hasDub: JsonElement? = null,
)

data class AniFamEpisodesResponseDto(
    val data: List<AniFamEpisodeItemDto> = emptyList(),
)

data class AniFamAnimeDetailDto(
    val id: Int = 0,
    val title: String? = null,
    @SerializedName("title_jp") val titleJp: String? = null,
    @SerializedName("title_romaji") val titleRomaji: String? = null,
    val poster: String? = null,
    val banner: String? = null,
    val synopsis: String? = null,
    val type: String? = null,
    val sub: Int? = null,
    val dub: Int? = null,
    val eps: Int? = null,
    val score: Double? = null,
    val status: String? = null,
    val genres: List<AniFamGenreDto> = emptyList(),
    val seasons: List<AniFamAnimeItemDto> = emptyList(),
)

data class AniFamQualityDto(
    val height: Int? = null,
    val bandwidth: Int? = null,
)

data class AniFamSubtitleDto(
    val lang: String? = null,
    val label: String? = null,
    val url: String? = null,
    val default: Boolean? = false,
)

data class AniFamSkipInfoDto(
    val intro: List<Int>? = null,
    val outro: List<Int>? = null,
)

data class AniFamPlaySourceDto(
    val kind: String? = null,
    val server: String? = null,
    @SerializedName("server_id") val serverId: Int? = null,
    val url: String? = null,
    @SerializedName("media_headers") val mediaHeaders: Map<String, String>? = null,
    val qualities: List<AniFamQualityDto> = emptyList(),
    val subtitles: List<AniFamSubtitleDto> = emptyList(),
    val skip: AniFamSkipInfoDto? = null,
)

data class AniFamPlayResponseDto(
    @SerializedName("episode_id") val episodeId: Int? = null,
    val track: String? = null,
    val tracks: List<String> = emptyList(),
    val sources: List<AniFamPlaySourceDto> = emptyList(),
)

object AniFamParser {
    private val UPLOADER_RE = Regex("""\s*\(subtitled by[^)]*\)""", RegexOption.IGNORE_CASE)
    private val SLUG_RE = Regex("""[^a-z0-9]+""")

    fun fullUrl(raw: String?, baseUrl: String): String? {
        val cleaned = raw?.trim().orEmpty()
        if (cleaned.isEmpty()) return null
        if (cleaned.startsWith("https://", ignoreCase = true) ||
            cleaned.startsWith("http://", ignoreCase = true)
        ) {
            return cleaned
        }
        return "${baseUrl.trimEnd('/')}/${cleaned.trimStart('/')}"
    }

    private fun parseBoolFlag(el: JsonElement?, default: Boolean): Boolean {
        if (el == null || el.isJsonNull) return default
        return runCatching {
            val prim = el.asJsonPrimitive
            when {
                prim.isBoolean -> prim.asBoolean
                prim.isNumber -> prim.asDouble != 0.0
                prim.isString -> when (prim.asString.trim().lowercase()) {
                    "true", "1", "yes" -> true
                    "false", "0", "no" -> false
                    else -> default
                }
                else -> default
            }
        }.getOrDefault(default)
    }

    private fun languages(subCount: Int?, dubCount: Int?): List<String> = buildList {
        if ((subCount ?: 0) > 0) add("sub")
        if ((dubCount ?: 0) > 0) add("dub")
    }

    fun parseGenre(dto: AniFamGenreDto, baseUrl: String): GenreItem = GenreItem(
        id = dto.id,
        slug = dto.slug,
        name = dto.name,
        image = fullUrl(dto.image, baseUrl),
    )

    fun parseSearchResponse(
        dto: AniFamBrowseResponseDto,
        query: String,
        page: Int,
        baseUrl: String,
    ): ProviderSearchResult = ProviderSearchResult(
        providerId = AniFamConfig.PROVIDER_ID,
        query = query.trim(),
        page = page.coerceAtLeast(1),
        hasNextPage = dto.meta?.hasMore == true,
        items = dto.data.map { item ->
            val title = listOf(item.title, item.name, item.titleJp, item.titleRomaji)
                .firstOrNull { !it.isNullOrBlank() }?.trim() ?: "Anime #${item.id}"
            val mediaType = if (item.type?.trim().equals("movie", ignoreCase = true)) {
                MediaKind.MOVIE
            } else {
                MediaKind.TV
            }
            ProviderSearchItem(
                providerId = AniFamConfig.PROVIDER_ID,
                externalId = item.id.toString(),
                title = title,
                mediaType = mediaType,
                posterUrl = fullUrl(item.poster, baseUrl),
                rating = item.score?.takeIf { it > 0.0 },
                availableLanguages = languages(item.sub, item.dub),
            )
        },
    )

    fun parseDetails(dto: AniFamAnimeDetailDto, baseUrl: String): ProviderMediaDetails {
        val title = listOf(dto.title, dto.titleJp, dto.titleRomaji)
            .firstOrNull { !it.isNullOrBlank() }?.trim() ?: "Anime #${dto.id}"
        val mediaType = if (dto.type?.trim().equals("movie", ignoreCase = true)) {
            MediaKind.MOVIE
        } else {
            MediaKind.TV
        }
        return ProviderMediaDetails(
            providerId = AniFamConfig.PROVIDER_ID,
            externalId = dto.id.toString(),
            title = title,
            mediaType = mediaType,
            description = dto.synopsis,
            posterUrl = fullUrl(dto.poster, baseUrl),
            backdropUrl = fullUrl(dto.banner, baseUrl) ?: fullUrl(dto.poster, baseUrl),
            rating = dto.score?.takeIf { it > 0.0 },
            status = dto.status,
            genres = dto.genres.mapNotNull { it.name.takeIf(String::isNotBlank) },
            totalSeasons = if (dto.seasons.isNotEmpty()) dto.seasons.size else 1,
            totalEpisodes = dto.eps,
            availableLanguages = languages(dto.sub, dto.dub),
        )
    }

    fun parseEpisode(dto: AniFamEpisodeItemDto): ProviderEpisodeItem {
        val epNum = dto.number?.toInt() ?: 1
        val hasSub = parseBoolFlag(dto.hasSub, default = true)
        val hasDub = parseBoolFlag(dto.hasDub, default = false)
        val langs = buildList {
            if (hasSub) add("sub")
            if (hasDub) add("dub")
        }
        val isFiller = dto.isFiller?.takeUnless { it.isJsonNull }?.let {
            parseBoolFlag(it, default = false)
        }
        return ProviderEpisodeItem(
            externalId = dto.id.toString(),
            seasonNumber = 1,
            episodeNumber = epNum,
            title = dto.title?.takeIf(String::isNotBlank) ?: "Episode $epNum",
            isFiller = isFiller,
            availableLanguages = langs,
        )
    }

    fun detectSubtitleFormat(url: String): EngineSubtitleFormat {
        val path = runCatching { URI(url).path.lowercase() }.getOrDefault(url.lowercase())
        return when {
            path.endsWith(".vtt") -> EngineSubtitleFormat.VTT
            path.endsWith(".srt") -> EngineSubtitleFormat.SRT
            path.endsWith(".ass") -> EngineSubtitleFormat.ASS
            path.endsWith(".ssa") -> EngineSubtitleFormat.SSA
            else -> EngineSubtitleFormat.UNKNOWN
        }
    }

    fun parseSubtitle(dto: AniFamSubtitleDto, index: Int): SubtitleAsset? {
        val url = dto.url?.trim().orEmpty()
        if (!url.startsWith("https://", ignoreCase = true) &&
            !url.startsWith("http://", ignoreCase = true)
        ) {
            return null
        }
        val rawLabel = dto.label?.trim().orEmpty()
        val cleanLabel = UPLOADER_RE.replace(rawLabel, "").trim().ifEmpty {
            when (dto.lang?.trim()?.lowercase()) {
                "en" -> "English"
                null, "" -> "Subtitle ${index + 1}"
                else -> dto.lang.trim().uppercase()
            }
        }
        val lang = dto.lang?.trim()?.lowercase()?.ifEmpty { null } ?: cleanLabel.lowercase()
        return SubtitleAsset(
            id = "anifam-sub-$index-$lang",
            language = lang,
            label = cleanLabel,
            format = detectSubtitleFormat(url),
            url = url,
            isDefault = dto.default == true,
            hasEngineManagedHeaders = true,
        )
    }

    fun deduplicateSubtitles(tracks: List<SubtitleAsset>): List<SubtitleAsset> {
        val seen = HashSet<String>()
        return tracks.filter { seen.add(it.url.trim().lowercase()) }
    }

    fun parseSkipWindows(skip: AniFamSkipInfoDto?): List<SkipWindow> {
        if (skip == null) return emptyList()
        val out = mutableListOf<SkipWindow>()
        fun addWindow(pair: List<Int>?, kind: String) {
            if (pair == null || pair.size < 2) return
            val start = pair[0]
            val end = pair[1]
            if (start >= 0 && end > start) {
                out.add(SkipWindow(startSec = start, endSec = end, kind = kind))
            }
        }
        addWindow(skip.intro, "intro")
        addWindow(skip.outro, "outro")
        return out
    }

    fun inferStreamFormat(rawKind: String?, url: String): EngineStreamFormat {
        val kind = rawKind?.trim()?.lowercase().orEmpty()
        return when (kind) {
            "hls" -> EngineStreamFormat.HLS
            "dash" -> EngineStreamFormat.DASH
            "mp4" -> EngineStreamFormat.MP4
            "iframe" -> EngineStreamFormat.IFRAME
            else -> {
                val path = runCatching { URI(url).path.lowercase() }.getOrDefault(url.lowercase())
                when {
                    path.endsWith(".m3u8") -> EngineStreamFormat.HLS
                    path.endsWith(".mpd") -> EngineStreamFormat.DASH
                    path.endsWith(".mp4") -> EngineStreamFormat.MP4
                    else -> EngineStreamFormat.UNKNOWN
                }
            }
        }
    }

    fun buildSourceId(source: AniFamPlaySourceDto, index: Int): String {
        if (source.serverId != null) return "anifam_srv_${source.serverId}"
        val slug = SLUG_RE.replace((source.server ?: "src_$index").lowercase(), "_").trim('_')
        return "anifam_${slug.ifEmpty { "src_$index" }}"
    }

    fun parseStreamSource(
        dto: AniFamPlaySourceDto,
        index: Int,
        requestedTrack: AudioMode,
    ): InternalResolvedSource? {
        val rawUrl = dto.url?.trim().orEmpty()
        if (!rawUrl.startsWith("https://", ignoreCase = true) &&
            !rawUrl.startsWith("http://", ignoreCase = true)
        ) {
            return null
        }

        val format = inferStreamFormat(dto.kind, rawUrl)
        val sourceId = buildSourceId(dto, index)
        val serverName = dto.server?.trim()?.ifEmpty { null } ?: "Server ${index + 1}"
        val internalHeaders = linkedMapOf<String, String>()
        if (!dto.mediaHeaders.isNullOrEmpty()) {
            internalHeaders.putAll(dto.mediaHeaders)
        } else if (format != EngineStreamFormat.IFRAME) {
            internalHeaders.putAll(AniFamConfig.inferFallbackMediaHeaders(rawUrl))
        }

        val quality = dto.qualities
            .mapNotNull { it.height?.takeIf { h -> h > 0 } }
            .maxOrNull()
            ?.let { "${it}p" }

        val subtitles = deduplicateSubtitles(
            dto.subtitles.mapIndexedNotNull { idx, sub -> parseSubtitle(sub, idx) }
        )

        val publicSource = NormalizedStreamSource(
            sourceId = sourceId,
            providerId = AniFamConfig.PROVIDER_ID,
            serverName = serverName,
            format = format,
            // Direct native playback uses internal URL inside Media3; expose opaque handle marker only.
            url = if (format == EngineStreamFormat.IFRAME) rawUrl else "native://$sourceId",
            mimeType = when (format) {
                EngineStreamFormat.HLS -> "application/vnd.apple.mpegurl"
                EngineStreamFormat.MP4 -> "video/mp4"
                EngineStreamFormat.DASH -> "application/dash+xml"
                else -> null
            },
            quality = quality,
            audio = requestedTrack,
            headerInfo = PlaybackHeaderDescriptor(
                hasEngineManagedHeaders = internalHeaders.isNotEmpty(),
            ),
            requiresProxy = false,
            refreshable = true,
            subtitles = subtitles,
            skipWindows = parseSkipWindows(dto.skip),
            supportsSeek = format != EngineStreamFormat.IFRAME,
            supportsExternalSubtitles = true,
        )

        return InternalResolvedSource(
            publicSource = publicSource,
            realStreamUrl = rawUrl,
            upstreamHeaders = internalHeaders,
            subtitleHeaders = internalHeaders,
        )
    }

    fun requireJsonObject(raw: String, label: String): String {
        val trimmed = raw.trim()
        val parsed = runCatching { JsonParser.parseString(trimmed) }.getOrNull()
        if (parsed == null || !parsed.isJsonObject) {
            throw EngineException(
                EngineError.create(
                    scope = FailureScope.PROVIDER_REQUEST,
                    code = EngineErrorCode.MALFORMED,
                    message = "AniFam returned malformed JSON for $label.",
                    providerId = AniFamConfig.PROVIDER_ID,
                )
            )
        }
        return trimmed
    }

    fun requireJsonArray(raw: String, label: String): String {
        val trimmed = raw.trim()
        val parsed = runCatching { JsonParser.parseString(trimmed) }.getOrNull()
        if (parsed == null || !parsed.isJsonArray) {
            throw EngineException(
                EngineError.create(
                    scope = FailureScope.PROVIDER_REQUEST,
                    code = EngineErrorCode.MALFORMED,
                    message = "AniFam returned malformed JSON array for $label.",
                    providerId = AniFamConfig.PROVIDER_ID,
                )
            )
        }
        return trimmed
    }
}
