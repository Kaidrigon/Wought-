package com.wought.plus.engine.animeheaven

import com.wought.plus.engine.core.AudioMode
import com.wought.plus.engine.core.EngineError
import com.wought.plus.engine.core.EngineErrorCode
import com.wought.plus.engine.core.EngineException
import com.wought.plus.engine.core.EngineStreamFormat
import com.wought.plus.engine.core.FailureScope
import com.wought.plus.engine.core.InternalResolvedSource
import com.wought.plus.engine.core.MediaIdentity
import com.wought.plus.engine.core.MediaKind
import com.wought.plus.engine.core.NativeStreamProvider
import com.wought.plus.engine.core.ProviderCapabilities
import com.wought.plus.engine.core.ProviderEpisodeItem
import com.wought.plus.engine.core.ProviderMediaDetails
import com.wought.plus.engine.core.ProviderSearchItem
import com.wought.plus.engine.core.ProviderSearchResult
import com.wought.plus.engine.core.TitleMatcher
import com.wought.plus.engine.net.SharedHttpClient
import java.net.URLEncoder

/**
 * Native Kotlin AnimeHeaven (`animeheaven.me`) provider grounded in
 * `Anivexa-API/providers/animeheaven.js`.
 * Direct MP4 backup provider; sub-only, zero crypto, zero wreq.
 */
class AnimeHeavenProvider(
    private val httpClient: SharedHttpClient,
    private val config: AnimeHeavenConfig = AnimeHeavenConfig(),
) : NativeStreamProvider {

    override val providerId: String = AnimeHeavenConfig.PROVIDER_ID
    override val displayName: String = AnimeHeavenConfig.DISPLAY_NAME
    override val capabilities: ProviderCapabilities = CAPABILITIES

    private val headerProfile = config.toHeaderProfile()
    private val idCache = LinkedHashMap<Int, String>(64, 0.75f, true)

    private fun pageUrl(path: String): String =
        "${config.baseUrl.trimEnd('/')}/${path.trimStart('/')}"

    private fun validateId(raw: String): String {
        val cleaned = raw.trim()
        if (!Regex("""^[a-zA-Z0-9_-]+$""").matches(cleaned)) {
            throw EngineException(
                EngineError.create(
                    scope = FailureScope.PROVIDER_REQUEST,
                    code = EngineErrorCode.INVALID_URL,
                    message = "Invalid AnimeHeaven anime ID.",
                    providerId = providerId,
                )
            )
        }
        return cleaned
    }

    override suspend fun search(query: String, page: Int): ProviderSearchResult {
        val encoded = URLEncoder.encode(query.trim(), Charsets.UTF_8.name())
        val resp = httpClient.getText(
            pageUrl("fastsearch.php?xhr=1&s=$encoded"),
            headerProfile,
            extraHeaders = mapOf("Accept" to "text/html,*/*"),
        )!!
        return AnimeHeavenParser.parseSearchResults(resp.body, query, page)
    }

    override suspend fun getDetails(externalId: String): ProviderMediaDetails? {
        val safeId = validateId(externalId)
        val resp = httpClient.getText(pageUrl("anime.php?$safeId"), headerProfile, allow404 = true)
            ?: return null
        val eps = AnimeHeavenParser.parseEpisodesRaw(resp.body)
        return ProviderMediaDetails(
            providerId = providerId,
            externalId = safeId,
            title = safeId,
            mediaType = MediaKind.TV,
            totalSeasons = 1,
            totalEpisodes = eps.size.takeIf { it > 0 },
            availableLanguages = listOf("sub"),
        )
    }

    private suspend fun fetchRawEpisodes(animeId: String): List<AnimeHeavenEpisode> {
        val safeId = validateId(animeId)
        val resp = httpClient.getText(pageUrl("anime.php?$safeId"), headerProfile)!!
        return AnimeHeavenParser.parseEpisodesRaw(resp.body)
    }

    override suspend fun getEpisodes(externalId: String, season: Int): List<ProviderEpisodeItem> =
        AnimeHeavenParser.toProviderEpisodes(fetchRawEpisodes(externalId))

    private suspend fun resolveAnimeId(identity: MediaIdentity, explicitExternalId: String?): String {
        if (!explicitExternalId.isNullOrBlank()) {
            return validateId(explicitExternalId)
        }
        val anilistId = identity.anilistId
        if (anilistId != null) {
            synchronized(idCache) { idCache[anilistId] }?.let { return it }
        }
        val titles = identity.titles.map { it.trim() }.filter { it.isNotEmpty() }.distinct()
        if (titles.isEmpty()) {
            throw EngineException(
                EngineError.create(
                    scope = FailureScope.SOURCE,
                    code = EngineErrorCode.NO_SOURCE,
                    message = "No title provided to match on AnimeHeaven.",
                    providerId = providerId,
                )
            )
        }

        val candidates = LinkedHashMap<String, ProviderSearchItem>()
        var lastError: EngineException? = null
        val queries = TitleMatcher.buildTitleSearchQueries(titles, 10)
        for (query in queries) {
            try {
                for (item in search(query, 1).items) {
                    if (!AnimeHeavenParser.isDubEntry(item.title)) {
                        candidates.putIfAbsent(item.externalId, item)
                    }
                }
                if (candidates.values.any { AnimeHeavenParser.scoreCandidate(it, titles) >= 0.92 }) {
                    break
                }
            } catch (ee: EngineException) {
                lastError = ee
                if (ee.error.code == EngineErrorCode.ACCESS_DENIED ||
                    ee.error.code == EngineErrorCode.RATE_LIMITED ||
                    ee.error.code == EngineErrorCode.REDIRECT_BLOCKED
                ) {
                    throw ee
                }
            }
        }
        if (candidates.isEmpty() && lastError != null) throw lastError

        val best = candidates.values
            .map { it to AnimeHeavenParser.scoreCandidate(it, titles) }
            .maxByOrNull { it.second }
        if (best == null || best.second < 0.65) {
            throw EngineException(
                EngineError.create(
                    scope = FailureScope.SOURCE,
                    code = EngineErrorCode.NOT_FOUND,
                    message = "AnimeHeaven could not confidently match this title (${candidates.size} candidates checked).",
                    providerId = providerId,
                )
            )
        }
        val chosen = best.first.externalId
        if (anilistId != null) {
            synchronized(idCache) { idCache[anilistId] = chosen }
        }
        return chosen
    }

    override suspend fun resolveStreams(
        identity: MediaIdentity,
        audio: AudioMode,
        externalId: String?,
    ): List<InternalResolvedSource> {
        if (audio != AudioMode.SUB) {
            throw EngineException(
                EngineError.create(
                    scope = FailureScope.SOURCE,
                    code = EngineErrorCode.NO_SOURCE,
                    message = "AnimeHeaven only provides subtitled (SUB) MP4 streams.",
                    providerId = providerId,
                )
            )
        }

        val animeId = resolveAnimeId(identity, externalId)
        val targetEp = identity.episode?.takeIf { it > 0 } ?: 1
        val episodes = fetchRawEpisodes(animeId)
        val ep = TitleMatcher.alignEpisode(
            episodes = episodes,
            targetEpisode = targetEp,
            titles = identity.titles,
            numberOf = { it.number },
            titleOf = { it.title },
        ) ?: throw EngineException(
            EngineError.create(
                scope = FailureScope.SOURCE,
                code = EngineErrorCode.NOT_FOUND,
                message = "AnimeHeaven episode $targetEp not found (${episodes.size} available).",
                providerId = providerId,
            )
        )

        val gateResp = httpClient.getText(
            pageUrl("gate.php"),
            headerProfile,
            extraHeaders = mapOf(
                "Cookie" to "key=${ep.key}",
                "Referer" to pageUrl("anime.php?$animeId"),
                "Origin" to config.baseUrl.trimEnd('/'),
                "Cache-Control" to "no-cache",
            ),
        )!!
        val urls = AnimeHeavenParser.parseGateSources(gateResp.body)
        if (urls.isEmpty()) {
            throw EngineException(
                EngineError.create(
                    scope = FailureScope.SOURCE,
                    code = EngineErrorCode.NO_SOURCE,
                    message = "AnimeHeaven returned no playable MP4 source for episode $targetEp.",
                    providerId = providerId,
                )
            )
        }
        return AnimeHeavenParser.toResolvedSources(urls, AudioMode.SUB, config)
    }

    companion object {
        val CAPABILITIES = ProviderCapabilities(
            movies = false,
            tv = false,
            anime = true,
            search = true,
            details = true,
            episodes = true,
            streams = true,
            subtitles = false,
            dub = false,
            skipTimestamps = false,
            requiresTlsImpersonation = false,
            formats = listOf(EngineStreamFormat.MP4),
        )
    }
}
