package com.wought.plus.engine.kaa

import com.google.gson.JsonObject
import com.wought.plus.engine.core.AudioMode
import com.wought.plus.engine.core.EngineStreamFormat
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
import com.wought.plus.engine.core.SafeJson.dbl
import com.wought.plus.engine.core.SafeJson.dblList
import com.wought.plus.engine.core.SafeJson.int
import com.wought.plus.engine.core.SafeJson.objList
import com.wought.plus.engine.core.SafeJson.str
import com.wought.plus.engine.core.SafeJson.strList
import com.wought.plus.engine.core.TitleMatcher
import java.net.URI

data class KaaShowInfo(
    val slug: String,
    val title: String?,
    val titleEn: String?,
    val synopsis: String?,
    val type: String?,
    val status: String?,
    val year: Int?,
    val genres: List<String>,
    val locales: List<String>,
    val watchUri: String?,
)

data class KaaSearchCandidate(
    val item: ProviderSearchItem,
    val titles: List<String>,
    val rawType: String,
)

data class KaaEpisodeRecord(
    val slug: String,
    val episodeNumber: Int,
    val title: String?,
)

data class KaaEpisodesPage(
    val episodes: List<KaaEpisodeRecord>,
    val pageStartEpisodes: List<Int>,
)

data class KaaServerEntry(
    val name: String?,
    val src: String?,
)

/**
 * Defensive `SafeJson`-based parser for Kickassanime (`kaa.al`), grounded in
 * `Anivexa-API/providers/kickassanime.js`.
 *
 * Intentionally ignores unused fields like `poster` (which live upstream may
 * emit as `[]` instead of `{}` or `null`, previously causing Gson
 * `BEGIN_ARRAY` crashes at `$.result[0].poster`).
 */
object KaaParser {
    private val ID_PARAM_RE = Regex("""[?&]id=([^&]+)""")
    private val MOVIE_WATCH_RE = Regex("""/(ep-(\d+)-([a-f0-9]+))$""", RegexOption.IGNORE_CASE)
    private val SLUG_RE = Regex("""[^a-z0-9]+""")

    fun requireJsonObject(raw: String, label: String): JsonObject =
        SafeJson.requireObject(raw, KaaConfig.PROVIDER_ID, label)

    private fun availableLanguages(locales: List<String>): List<String> = buildList {
        add("sub")
        if (locales.any { it.equals("en-US", ignoreCase = true) }) {
            add("dub")
        }
    }

    private fun mapMediaType(type: String?): MediaKind =
        if (type?.trim().equals("movie", ignoreCase = true)) MediaKind.MOVIE else MediaKind.TV

    fun parseSearchCandidates(root: JsonObject, query: String, page: Int): Pair<ProviderSearchResult, List<KaaSearchCandidate>> {
        val candidates = mutableListOf<KaaSearchCandidate>()
        for (obj in root.objList("result")) {
            val slug = obj.str("slug") ?: continue
            val titleEn = obj.str("title_en")
            val titleJp = obj.str("title")
            val displayTitle = titleEn ?: titleJp ?: slug
            val rawType = obj.str("type").orEmpty().lowercase()
            val year = obj.int("year")?.takeIf { it > 1900 }
            val locales = obj.strList("locales")
            val item = ProviderSearchItem(
                providerId = KaaConfig.PROVIDER_ID,
                externalId = slug,
                title = displayTitle,
                mediaType = mapMediaType(rawType),
                year = year,
                availableLanguages = availableLanguages(locales),
            )
            val titles = listOfNotNull(titleEn, titleJp, slug.replace('-', ' ')).distinct()
            candidates.add(KaaSearchCandidate(item, titles, rawType))
        }
        val result = ProviderSearchResult(
            providerId = KaaConfig.PROVIDER_ID,
            query = query.trim(),
            page = page.coerceAtLeast(1),
            hasNextPage = false,
            items = candidates.map { it.item },
        )
        return result to candidates
    }

    fun parseShowInfo(obj: JsonObject, fallbackSlug: String = ""): KaaShowInfo {
        val slug = obj.str("slug") ?: fallbackSlug
        val genres = buildList {
            obj.arr("genres")?.forEach { el ->
                val s = SafeJson.asString(el)
                if (s != null) {
                    add(s)
                } else {
                    SafeJson.asObject(el)?.str("name")?.let(::add)
                }
            }
        }
        return KaaShowInfo(
            slug = slug,
            title = obj.str("title"),
            titleEn = obj.str("title_en"),
            synopsis = obj.str("synopsis"),
            type = obj.str("type"),
            status = obj.str("status"),
            year = obj.int("year")?.takeIf { it > 1900 },
            genres = genres,
            locales = obj.strList("locales"),
            watchUri = obj.str("watch_uri"),
        )
    }

    fun parseDetails(info: KaaShowInfo): ProviderMediaDetails =
        ProviderMediaDetails(
            providerId = KaaConfig.PROVIDER_ID,
            externalId = info.slug,
            title = info.titleEn ?: info.title ?: info.slug,
            mediaType = mapMediaType(info.type),
            description = info.synopsis,
            status = info.status,
            genres = info.genres,
            availableLanguages = availableLanguages(info.locales),
        )

    fun parseEpisodesPage(root: JsonObject): KaaEpisodesPage {
        val episodes = root.objList("result").mapNotNull { obj ->
            val slug = obj.str("slug") ?: return@mapNotNull null
            val num = obj.dbl("episode_number")?.toInt()?.takeIf { it >= 1 } ?: return@mapNotNull null
            KaaEpisodeRecord(
                slug = slug,
                episodeNumber = num,
                title = obj.str("title"),
            )
        }
        val pageStarts = root.objList("pages").mapNotNull { pg ->
            pg.dblList("eps").firstOrNull()?.toInt()?.takeIf { it >= 1 }
        }
        return KaaEpisodesPage(episodes, pageStarts)
    }

    fun parseEpisodes(
        showInfo: KaaShowInfo,
        rawEpisodes: List<KaaEpisodeRecord>,
    ): List<ProviderEpisodeItem> {
        val langs = availableLanguages(showInfo.locales)
        if (showInfo.type.equals("movie", ignoreCase = true)) {
            val match = MOVIE_WATCH_RE.find(showInfo.watchUri.orEmpty())
            if (match != null) {
                return listOf(
                    ProviderEpisodeItem(
                        externalId = match.groupValues[1],
                        seasonNumber = 1,
                        episodeNumber = 1,
                        title = showInfo.titleEn ?: showInfo.title ?: "Movie",
                        availableLanguages = langs,
                    )
                )
            }
        }
        return rawEpisodes
            .filter { it.episodeNumber >= 1 && it.slug.isNotBlank() }
            .distinctBy { it.episodeNumber }
            .sortedBy { it.episodeNumber }
            .map { ep ->
                ProviderEpisodeItem(
                    externalId = "ep-${ep.episodeNumber}-${ep.slug}",
                    seasonNumber = 1,
                    episodeNumber = ep.episodeNumber,
                    title = ep.title?.takeIf(String::isNotBlank) ?: "Episode ${ep.episodeNumber}",
                    availableLanguages = langs,
                )
            }
    }

    fun parseServers(root: JsonObject): List<KaaServerEntry> =
        root.objList("servers").map { obj ->
            KaaServerEntry(name = obj.str("name"), src = obj.str("src"))
        }

    fun extractStreamId(src: String?): String? {
        if (src.isNullOrBlank()) return null
        val match = ID_PARAM_RE.find(src) ?: return null
        val value = match.groupValues[1].trim()
        return value.takeIf { it.isNotEmpty() && !it.contains("..") && !it.contains("/") }
    }

    fun buildStreamSource(
        server: KaaServerEntry,
        index: Int,
        audio: AudioMode,
        config: KaaConfig,
    ): InternalResolvedSource? {
        val streamId = extractStreamId(server.src) ?: return null
        val hlsUrl = "${config.hlsBaseUrl.trimEnd('/')}/$streamId/master.m3u8"
        val validScheme = runCatching { URI(hlsUrl).scheme?.equals("https", ignoreCase = true) == true }
            .getOrDefault(false)
        if (!validScheme) return null

        val serverName = server.name?.trim()?.ifEmpty { null } ?: "KAA ${index + 1}"
        val slug = SLUG_RE.replace(serverName.lowercase(), "_").trim('_').ifEmpty { "srv_${index + 1}" }
        val sourceId = "kaa_$slug"
        val internalHeaders = config.mediaHeaders.toMap()

        val publicSource = NormalizedStreamSource(
            sourceId = sourceId,
            providerId = KaaConfig.PROVIDER_ID,
            serverName = serverName,
            format = EngineStreamFormat.HLS,
            url = "native://$sourceId",
            mimeType = "application/vnd.apple.mpegurl",
            quality = null,
            audio = audio,
            headerInfo = PlaybackHeaderDescriptor(hasEngineManagedHeaders = internalHeaders.isNotEmpty()),
            requiresProxy = false,
            refreshable = true,
            subtitles = emptyList(),
            skipWindows = emptyList(),
            supportsSeek = true,
            supportsExternalSubtitles = false,
        )

        return InternalResolvedSource(
            publicSource = publicSource,
            realStreamUrl = hlsUrl,
            upstreamHeaders = internalHeaders,
            subtitleHeaders = emptyMap(),
        )
    }

    /** Mirrors `buildKaaQueries` + shared `TitleMatcher.buildTitleSearchQueries`. */
    fun buildSearchQueries(titles: List<String>): List<String> {
        val out = LinkedHashSet<String>()
        for (title in titles.take(4)) {
            if (Regex("[\u3000-\u9fff\u4e00-\u9faf]").containsMatchIn(title)) continue
            val clean = title.replace(Regex("[^\\w\\s]"), " ").replace(Regex("\\s+"), " ").trim()
            if (clean.length < 3) continue
            val words = clean.split(' ').filter { it.isNotEmpty() }
            if (words.size <= 3) {
                out.add(clean)
            } else {
                out.add(words.take(2).joinToString(" "))
                out.add(words.take(3).joinToString(" "))
            }
        }
        out.addAll(TitleMatcher.buildTitleSearchQueries(titles, 12))
        return out.take(16)
    }

    fun scoreCandidate(
        candidate: KaaSearchCandidate,
        targetTitles: List<String>,
        expectedYear: Int?,
        expectedType: MediaKind,
    ): Double {
        val expectedFormat = if (expectedType == MediaKind.MOVIE) "MOVIE" else "TV"
        if (TitleMatcher.titleMarkersConflict(targetTitles, candidate.titles, expectedFormat, allowMissing = true)) {
            return 0.0
        }
        val base = TitleMatcher.titleIdentityScore(targetTitles, candidate.titles)
        if (base <= 0.0) return 0.0

        val itemYear = candidate.item.year
        val yearMult = when {
            expectedYear == null || itemYear == null -> 1.0
            kotlin.math.abs(expectedYear - itemYear) == 0 -> 1.2
            kotlin.math.abs(expectedYear - itemYear) == 1 -> 0.8
            else -> 0.5
        }
        val typeMult = when {
            expectedType == MediaKind.MOVIE && candidate.rawType != "movie" -> 0.25
            expectedType != MediaKind.MOVIE && candidate.rawType == "movie" -> 0.25
            expectedType == MediaKind.TV && (candidate.rawType == "ova" || candidate.rawType == "special") -> 0.5
            else -> 1.0
        }
        return (base * yearMult).coerceAtMost(1.0) * typeMult
    }
}
