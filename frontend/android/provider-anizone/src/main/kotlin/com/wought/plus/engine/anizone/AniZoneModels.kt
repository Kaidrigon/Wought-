package com.wought.plus.engine.anizone

import com.google.gson.JsonArray
import com.google.gson.JsonElement
import com.google.gson.JsonObject
import com.google.gson.JsonParser
import com.wought.plus.engine.core.AudioMode
import com.wought.plus.engine.core.EngineStreamFormat
import com.wought.plus.engine.core.EngineSubtitleFormat
import com.wought.plus.engine.core.InternalResolvedSource
import com.wought.plus.engine.core.MediaKind
import com.wought.plus.engine.core.NormalizedStreamSource
import com.wought.plus.engine.core.PlaybackHeaderDescriptor
import com.wought.plus.engine.core.ProviderEpisodeItem
import com.wought.plus.engine.core.ProviderMediaDetails
import com.wought.plus.engine.core.ProviderSearchItem
import com.wought.plus.engine.core.ProviderSearchResult
import com.wought.plus.engine.core.SafeJson
import com.wought.plus.engine.core.SafeJson.arr
import com.wought.plus.engine.core.SafeJson.bool
import com.wought.plus.engine.core.SafeJson.int
import com.wought.plus.engine.core.SafeJson.obj
import com.wought.plus.engine.core.SafeJson.objList
import com.wought.plus.engine.core.SafeJson.str
import com.wought.plus.engine.core.SubtitleAsset
import com.wought.plus.engine.core.TitleMatcher
import java.net.URI

data class AniZoneLivewireState(
    val items: JsonArray,
    val snapshot: String?,
    val cursor: String?,
    val hasMore: Boolean,
    val csrfToken: String?,
)

data class AniZoneSearchCandidate(
    val item: ProviderSearchItem,
    val allTitles: List<String>,
    val episodeCount: Int,
)

data class AniZoneWatchPayload(
    val hlsUrl: String,
    val subtitles: List<SubtitleAsset>,
    val storyboardUrl: String? = null,
    val chaptersUrl: String? = null,
)

/**
 * Defensive parsers for AniZone HTML/JSON/Livewire pages grounded in
 * `Anivexa-API/providers/anizone.js`.
 * Zero script execution; strictly regex + SafeJson parsing.
 */
object AniZoneParser {
    private val SLUG_RE = Regex("""^[a-z0-9-]+$""", RegexOption.IGNORE_CASE)
    private val VIDSTACK_RE = Regex("""vidstackPlayer\s*\(\s*JSON\.parse\('((?:[^'\\]|\\.)*)'\)\s*\)""", RegexOption.IGNORE_CASE)
    private val SNAPSHOT_RE = Regex("""wire:snapshot="([^"]*)"""", RegexOption.IGNORE_CASE)
    private val CURSOR_RE = Regex("""nextCursor:\s*'([^']+)'""", RegexOption.IGNORE_CASE)
    private val HAS_MORE_RE = Regex("""hasMore:\s*true""", RegexOption.IGNORE_CASE)
    private val CSRF_RE = Regex("""csrf-token"\s+content="([^"]+)"""", RegexOption.IGNORE_CASE)
    private val EP_URL_RE = Regex("""/(\d+)/?$""")
    private val ESCAPED_UNICODE_RE = Regex("""\\u([0-9a-fA-F]{4})""")
    private val DOUBLE_ESCAPED_UNICODE_RE = Regex("""\\\\u([0-9a-fA-F]{4})""")
    private val HTML_ENTITY_NUM_RE = Regex("""&#(\d+);""")
    private val HTML_ENTITY_HEX_RE = Regex("""&#x([0-9a-fA-F]+);""", RegexOption.IGNORE_CASE)

    fun normalizeEscapedUrl(raw: String?): String =
        raw.orEmpty().replace(Regex("""\\+/"""), "/").trim()

    fun decodeEntities(raw: String): String {
        var s = raw
            .replace("&quot;", "\"")
            .replace("&#039;", "'")
            .replace("&#39;", "'")
            .replace("&apos;", "'")
            .replace("&lt;", "<")
            .replace("&gt;", ">")
            .replace("&amp;", "&")
        s = HTML_ENTITY_NUM_RE.replace(s) { m ->
            m.groupValues[1].toIntOrNull()?.toChar()?.toString() ?: m.value
        }
        s = HTML_ENTITY_HEX_RE.replace(s) { m ->
            m.groupValues[1].toIntOrNull(16)?.toChar()?.toString() ?: m.value
        }
        return s
    }

    fun decodeJsonArgument(raw: String?): JsonElement? {
        if (raw.isNullOrBlank()) return null
        val marker = "\u0001U\u0001"
        var value = DOUBLE_ESCAPED_UNICODE_RE.replace(raw) { "$marker${it.groupValues[1]}" }
        value = ESCAPED_UNICODE_RE.replace(value) { m ->
            m.groupValues[1].toInt(16).toChar().toString()
        }
        value = value.replace(Regex("""\u0001U\u0001([0-9a-fA-F]{4})""")) { "\\u${it.groupValues[1]}" }
        return runCatching { JsonParser.parseString(value) }.getOrNull()
    }

    fun extractJsonArgument(html: String, name: String): JsonElement? {
        val pattern = Regex("""${Regex.escape(name)}\s*:\s*JSON\.parse\('((?:[^'\\]|\\.)*)'\)""", RegexOption.IGNORE_CASE)
        return decodeJsonArgument(pattern.find(html)?.groupValues?.get(1))
    }

    private fun pickTitle(titleList: JsonElement?): String? {
        val obj = SafeJson.asObject(titleList) ?: return null
        return obj.str("1")
            ?: obj.str("5")
            ?: obj.str("8")
            ?: obj.entrySet().firstNotNullOfOrNull { SafeJson.asString(it.value) }
    }

    /** Preserves every alternate title across `main_title` and `title_list`. */
    private fun collectAllTitles(obj: JsonObject, slug: String): List<String> {
        val titles = LinkedHashSet<String>()
        obj.str("main_title")?.let(titles::add)
        SafeJson.asObject(obj.get("title_list"))?.entrySet()?.forEach { (_, value) ->
            SafeJson.asString(value)?.let(titles::add)
        }
        titles.add(slug.replace('-', ' '))
        return titles.toList()
    }

    private fun mapMediaType(raw: String?): MediaKind =
        if (raw?.lowercase()?.contains("movie") == true) MediaKind.MOVIE else MediaKind.TV

    fun parseSearchCandidates(html: String, query: String, page: Int): Pair<ProviderSearchResult, List<AniZoneSearchCandidate>> {
        val arr = SafeJson.asArray(extractJsonArgument(html, "items")) ?: JsonArray()
        val candidates = mutableListOf<AniZoneSearchCandidate>()
        for (entry in arr) {
            val obj = SafeJson.asObject(entry) ?: continue
            val slug = obj.str("slug") ?: continue
            if (!SLUG_RE.matches(slug)) continue
            val allTitles = collectAllTitles(obj, slug)
            val displayTitle = pickTitle(obj.get("title_list")) ?: obj.str("main_title") ?: continue
            val item = ProviderSearchItem(
                providerId = AniZoneConfig.PROVIDER_ID,
                externalId = slug,
                title = displayTitle,
                mediaType = mapMediaType(obj.str("type")),
                year = obj.int("start_year")?.takeIf { it > 1900 },
                availableLanguages = listOf("sub"),
            )
            val epCount = obj.int("episode_count")?.coerceAtLeast(0) ?: 0
            candidates.add(AniZoneSearchCandidate(item, allTitles, epCount))
        }
        val result = ProviderSearchResult(
            providerId = AniZoneConfig.PROVIDER_ID,
            query = query.trim(),
            page = page.coerceAtLeast(1),
            hasNextPage = false,
            items = candidates.map { it.item },
        )
        return result to candidates
    }

    fun parseSearchItems(html: String, query: String, page: Int): ProviderSearchResult =
        parseSearchCandidates(html, query, page).first

    fun parseInitialLivewireState(html: String): AniZoneLivewireState {
        val items = SafeJson.asArray(extractJsonArgument(html, "items")) ?: JsonArray()
        val snapshot = SNAPSHOT_RE.findAll(html)
            .map { it.groupValues[1] }
            .firstOrNull { it.contains("pages.anime-detail") }
            ?.let(::decodeEntities)
        val cursor = CURSOR_RE.find(html)?.groupValues?.get(1)
        val hasMore = HAS_MORE_RE.containsMatchIn(html)
        val csrf = CSRF_RE.find(html)?.groupValues?.get(1)
        return AniZoneLivewireState(items, snapshot, cursor, hasMore, csrf)
    }

    fun parseLivewireContinuation(rawJson: String, previousCsrf: String?): AniZoneLivewireState? {
        val root = SafeJson.parseObjectOrNull(rawJson) ?: return null
        val component = root.objList("components").firstOrNull() ?: return null
        val nextSnapshot = component.str("snapshot")
        val dispatches = component.obj("effects")?.objList("dispatches") ?: return null
        val loaded = dispatches
            .firstOrNull { it.str("name") == "items-loaded" }
            ?.obj("params")
            ?: return null
        val items = loaded.arr("items") ?: JsonArray()
        val cursor = loaded.str("nextCursor")
        val hasMore = loaded.bool("hasMore") == true
        return AniZoneLivewireState(items, nextSnapshot, cursor, hasMore, previousCsrf)
    }

    fun parseEpisodes(items: JsonArray): List<ProviderEpisodeItem> {
        val seen = HashSet<Int>()
        val out = mutableListOf<ProviderEpisodeItem>()
        for (entry in items) {
            val obj = SafeJson.asObject(entry) ?: continue
            val num = obj.str("slug")?.toIntOrNull()?.takeIf { it > 0 }
                ?: EP_URL_RE.find(normalizeEscapedUrl(obj.str("url")))?.groupValues?.get(1)?.toIntOrNull()
                ?: continue
            if (!seen.add(num)) continue
            val videosCount = obj.int("videos_count") ?: 0
            val langs = if (videosCount > 0) listOf("sub") else emptyList()
            out.add(
                ProviderEpisodeItem(
                    externalId = num.toString(),
                    seasonNumber = 1,
                    episodeNumber = num,
                    title = pickTitle(obj.get("title_list")) ?: "Episode $num",
                    availableLanguages = langs,
                )
            )
        }
        return out.sortedBy { it.episodeNumber }
    }

    fun parseDetailsFromHtml(slug: String, html: String): ProviderMediaDetails {
        val titleMatch = Regex("""<h1\b[^>]*>([\s\S]*?)</h1>""", RegexOption.IGNORE_CASE).find(html)
        val rawTitle = titleMatch?.groupValues?.get(1)?.replace(Regex("""<[^>]+>"""), "")?.trim()
        val title = rawTitle?.let(::decodeEntities)?.takeIf(String::isNotBlank)
            ?: slug.replace('-', ' ').replaceFirstChar { it.uppercase() }
        val state = parseInitialLivewireState(html)
        val eps = parseEpisodes(state.items)
        return ProviderMediaDetails(
            providerId = AniZoneConfig.PROVIDER_ID,
            externalId = slug,
            title = title,
            mediaType = MediaKind.TV,
            totalSeasons = 1,
            totalEpisodes = if (state.hasMore) null else eps.size.takeIf { it > 0 },
            availableLanguages = listOf("sub"),
        )
    }

    /**
     * Sanitized HTML/structure summary for device diagnostics.
     * NEVER includes response bodies, cookies, CSRF values, or snapshot payloads.
     */
    fun describePageDiagnostics(html: String, statusCode: Int, finalHost: String, contentType: String?): String {
        val hasItems = html.contains("items: JSON.parse(", ignoreCase = true) ||
            html.contains("items:JSON.parse(", ignoreCase = true)
        val hasVidstack = html.contains("vidstackPlayer(", ignoreCase = true)
        val hasCsrf = CSRF_RE.containsMatchIn(html)
        val hasSnapshot = SNAPSHOT_RE.containsMatchIn(html)
        val looksChallenge = Regex("just a moment|cf-challenge|attention required|verify you are human", RegexOption.IGNORE_CASE)
            .containsMatchIn(html)
        return buildString {
            append("HTTP $statusCode")
            if (finalHost.isNotBlank()) append(", host=$finalHost")
            if (!contentType.isNullOrBlank()) append(", type=$contentType")
            append(", items=$hasItems, vidstack=$hasVidstack, csrf=$hasCsrf, snapshot=$hasSnapshot")
            if (looksChallenge) append(", challenge=true")
        }
    }

    private fun detectSubtitleFormat(declared: String?, url: String): EngineSubtitleFormat {
        val d = declared?.trim()?.lowercase().orEmpty()
        return when {
            d.contains("vtt") -> EngineSubtitleFormat.VTT
            d.contains("srt") -> EngineSubtitleFormat.SRT
            d.contains("ass") -> EngineSubtitleFormat.ASS
            d.contains("ssa") -> EngineSubtitleFormat.SSA
            else -> {
                val path = runCatching { URI(url).path.lowercase() }.getOrDefault(url.lowercase())
                when {
                    path.endsWith(".vtt") -> EngineSubtitleFormat.VTT
                    path.endsWith(".srt") -> EngineSubtitleFormat.SRT
                    path.endsWith(".ass") -> EngineSubtitleFormat.ASS
                    path.endsWith(".ssa") -> EngineSubtitleFormat.SSA
                    else -> EngineSubtitleFormat.UNKNOWN
                }
            }
        }
    }

    fun parseWatchPayload(html: String): AniZoneWatchPayload? {
        val rawArg = VIDSTACK_RE.find(html)?.groupValues?.get(1) ?: return null
        val obj = SafeJson.asObject(decodeJsonArgument(rawArg)) ?: return null
        val hlsUrl = normalizeEscapedUrl(obj.str("src"))
        if (!hlsUrl.startsWith("https://", ignoreCase = true) &&
            !hlsUrl.startsWith("http://", ignoreCase = true)
        ) {
            return null
        }

        val subs = mutableListOf<SubtitleAsset>()
        obj.objList("subtitles").forEachIndexed { idx, s ->
            val fileUrl = normalizeEscapedUrl(s.str("file"))
            if (!fileUrl.startsWith("https://", ignoreCase = true) &&
                !fileUrl.startsWith("http://", ignoreCase = true)
            ) {
                return@forEachIndexed
            }
            val lang = s.str("language")?.lowercase() ?: "und"
            val label = s.str("title") ?: lang.uppercase()
            val fmt = detectSubtitleFormat(s.str("format"), fileUrl)
            val isDefault = s.bool("default") == true
            subs.add(
                SubtitleAsset(
                    id = "anizone-sub-$idx-$lang",
                    language = lang,
                    label = label,
                    format = fmt,
                    url = fileUrl,
                    isDefault = isDefault,
                    hasEngineManagedHeaders = true,
                )
            )
        }

        val storyboard = normalizeEscapedUrl(obj.str("storyboard")).ifEmpty { null }
        val chapters = normalizeEscapedUrl(obj.str("chapter")).ifEmpty { null }
        return AniZoneWatchPayload(
            hlsUrl = hlsUrl,
            subtitles = subs,
            storyboardUrl = storyboard,
            chaptersUrl = chapters,
        )
    }

    fun toResolvedSource(
        payload: AniZoneWatchPayload,
        audio: AudioMode,
        config: AniZoneConfig,
    ): InternalResolvedSource {
        val sourceId = "anizone_hls"
        val internalHeaders = config.mediaHeaders.toMap()
        val publicSource = NormalizedStreamSource(
            sourceId = sourceId,
            providerId = AniZoneConfig.PROVIDER_ID,
            serverName = "AniZone",
            format = EngineStreamFormat.HLS,
            url = "native://$sourceId",
            mimeType = "application/vnd.apple.mpegurl",
            quality = null,
            audio = audio,
            headerInfo = PlaybackHeaderDescriptor(hasEngineManagedHeaders = internalHeaders.isNotEmpty()),
            requiresProxy = false,
            refreshable = true,
            subtitles = payload.subtitles,
            skipWindows = emptyList(),
            supportsSeek = true,
            supportsExternalSubtitles = true,
        )
        return InternalResolvedSource(
            publicSource = publicSource,
            realStreamUrl = payload.hlsUrl,
            upstreamHeaders = internalHeaders,
            subtitleHeaders = internalHeaders,
        )
    }

    fun scoreCandidate(
        candidate: AniZoneSearchCandidate,
        targetTitles: List<String>,
        expectedYear: Int?,
        expectedType: MediaKind,
    ): Double {
        val expectedFormat = if (expectedType == MediaKind.MOVIE) "MOVIE" else "TV"
        if (TitleMatcher.titleMarkersConflict(targetTitles, candidate.allTitles, expectedFormat, allowMissing = true)) {
            return 0.0
        }
        val titleScore = TitleMatcher.titleIdentityScore(targetTitles, candidate.allTitles)
        if (titleScore < 0.65) return 0.0
        val itemYear = candidate.item.year
        if (expectedYear != null && itemYear != null && expectedYear != itemYear) return 0.0
        val formatScore = if (candidate.item.mediaType == expectedType) 0.14 else 0.05
        val yearScore = if (expectedYear != null && itemYear == expectedYear) 0.1 else 0.04
        return (titleScore * 0.72 + formatScore + yearScore).coerceIn(0.0, 1.0)
    }
}
