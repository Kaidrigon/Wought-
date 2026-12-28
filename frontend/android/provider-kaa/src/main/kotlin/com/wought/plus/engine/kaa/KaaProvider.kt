package com.wought.plus.engine.kaa

import com.google.gson.Gson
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
import com.wought.plus.engine.core.ProviderSearchResult
import com.wought.plus.engine.core.TitleMatcher
import com.wought.plus.engine.net.SharedHttpClient

/**
 * Native Kotlin Kickassanime (`kaa.al`) provider grounded in
 * `Anivexa-API/providers/kickassanime.js`.
 *
 * Uses defensive `SafeJson` parsing (fixes live `$.result[0].poster` BEGIN_ARRAY
 * crash) and shared `TitleMatcher` query generation, scoring, and episode
 * alignment over the pooled `SharedHttpClient`. Zero Render/Vercel dependency.
 */
class KaaProvider(
    private val httpClient: SharedHttpClient,
    private val config: KaaConfig = KaaConfig(),
    private val gson: Gson = Gson(),
) : NativeStreamProvider {

    override val providerId: String = KaaConfig.PROVIDER_ID
    override val displayName: String = KaaConfig.DISPLAY_NAME
    override val capabilities: ProviderCapabilities = CAPABILITIES

    private val headerProfile = config.toHeaderProfile()
    private val slugCache = LinkedHashMap<Int, String>(64, 0.75f, true)

    private fun apiUrl(path: String): String =
        "${config.baseUrl.trimEnd('/')}/${path.trimStart('/')}"

    private fun validateSlug(raw: String, label: String): String {
        val cleaned = raw.trim()
        if (cleaned.isEmpty() || cleaned.contains("..") || cleaned.contains("/") || cleaned.contains("?")) {
            throw EngineException(
                EngineError.create(
                    scope = FailureScope.PROVIDER_REQUEST,
                    code = EngineErrorCode.INVALID_URL,
                    message = "Invalid KAA $label.",
                    providerId = providerId,
                )
            )
        }
        return cleaned
    }

    private suspend fun searchWithCandidates(query: String, page: Int): Pair<ProviderSearchResult, List<KaaSearchCandidate>> {
        val safePage = page.coerceAtLeast(1)
        val body = gson.toJson(mapOf("page" to safePage, "query" to query.trim()))
        val resp = httpClient.postJson(apiUrl("api/fsearch"), body, headerProfile)
        val root = KaaParser.requireJsonObject(resp.body, "search")
        return KaaParser.parseSearchCandidates(root, query, safePage)
    }

    override suspend fun search(query: String, page: Int): ProviderSearchResult =
        searchWithCandidates(query, page).first

    private suspend fun fetchShowInfo(slug: String): KaaShowInfo? {
        val safeSlug = validateSlug(slug, "show slug")
        val resp = httpClient.getText(apiUrl("api/show/$safeSlug"), headerProfile, allow404 = true)
            ?: return null
        val root = KaaParser.requireJsonObject(resp.body, "show info")
        return KaaParser.parseShowInfo(root, fallbackSlug = safeSlug)
    }

    override suspend fun getDetails(externalId: String): ProviderMediaDetails? {
        val info = fetchShowInfo(externalId) ?: return null
        return KaaParser.parseDetails(info)
    }

    private suspend fun fetchEpisodePage(showSlug: String, startEp: Int): KaaEpisodesPage {
        val resp = httpClient.getText(
            apiUrl("api/show/$showSlug/episodes?ep=$startEp&lang=ja-JP"),
            headerProfile,
        )!!
        val root = KaaParser.requireJsonObject(resp.body, "episodes")
        return KaaParser.parseEpisodesPage(root)
    }

    private suspend fun fetchAllEpisodes(showInfo: KaaShowInfo): List<ProviderEpisodeItem> {
        if (showInfo.type.equals("movie", ignoreCase = true)) {
            return KaaParser.parseEpisodes(showInfo, emptyList())
        }
        val first = fetchEpisodePage(showInfo.slug, 1)
        val all = first.episodes.toMutableList()
        for (startEp in first.pageStartEpisodes.drop(1).take(12)) {
            val batch = runCatching { fetchEpisodePage(showInfo.slug, startEp) }.getOrNull() ?: continue
            all.addAll(batch.episodes)
        }
        return KaaParser.parseEpisodes(showInfo, all)
    }

    override suspend fun getEpisodes(externalId: String, season: Int): List<ProviderEpisodeItem> {
        val safeSlug = validateSlug(externalId, "show slug")
        val showInfo = fetchShowInfo(safeSlug) ?: return emptyList()
        return fetchAllEpisodes(showInfo)
    }

    private suspend fun resolveSlug(identity: MediaIdentity, explicitExternalId: String?): String {
        if (!explicitExternalId.isNullOrBlank()) {
            return validateSlug(explicitExternalId, "show slug")
        }
        val anilistId = identity.anilistId
        if (anilistId != null) {
            synchronized(slugCache) { slugCache[anilistId] }?.let { return it }
        }
        val titles = identity.titles.map { it.trim() }.filter { it.isNotEmpty() }.distinct()
        if (titles.isEmpty()) {
            throw EngineException(
                EngineError.create(
                    scope = FailureScope.SOURCE,
                    code = EngineErrorCode.NO_SOURCE,
                    message = "No title provided to match on KAA.",
                    providerId = providerId,
                )
            )
        }

        val candidatesBySlug = LinkedHashMap<String, KaaSearchCandidate>()
        var lastError: EngineException? = null
        val queries = KaaParser.buildSearchQueries(titles)
        for (query in queries) {
            try {
                val (_, candidates) = searchWithCandidates(query, page = 1)
                for (c in candidates) {
                    candidatesBySlug.putIfAbsent(c.item.externalId, c)
                }
                if (candidates.any { KaaParser.scoreCandidate(it, titles, identity.year, identity.mediaType) >= 0.95 }) {
                    break
                }
            } catch (ee: EngineException) {
                lastError = ee
                if (ee.error.code == EngineErrorCode.ACCESS_DENIED || ee.error.code == EngineErrorCode.RATE_LIMITED) {
                    throw ee
                }
            }
        }

        if (candidatesBySlug.isEmpty() && lastError != null) {
            throw lastError
        }

        val best = candidatesBySlug.values
            .map { it to KaaParser.scoreCandidate(it, titles, identity.year, identity.mediaType) }
            .maxByOrNull { it.second }

        if (best == null || best.second < 0.6) {
            throw EngineException(
                EngineError.create(
                    scope = FailureScope.SOURCE,
                    code = EngineErrorCode.NOT_FOUND,
                    message = "KAA could not confidently match this title (${candidatesBySlug.size} candidates checked).",
                    providerId = providerId,
                )
            )
        }
        val bestSlug = best.first.item.externalId
        if (anilistId != null) {
            synchronized(slugCache) { slugCache[anilistId] = bestSlug }
        }
        return bestSlug
    }

    override suspend fun resolveStreams(
        identity: MediaIdentity,
        audio: AudioMode,
        externalId: String?,
    ): List<InternalResolvedSource> {
        val requestedAudio = when (audio) {
            AudioMode.SUB -> AudioMode.SUB
            AudioMode.DUB -> AudioMode.DUB
            AudioMode.ORIGINAL -> return emptyList()
        }

        val showSlug = resolveSlug(identity, externalId)
        val showInfo = fetchShowInfo(showSlug) ?: return emptyList()

        // Strict sub/dub preservation: NEVER silently return sub when dub is unavailable.
        val hasDub = showInfo.locales.any { it.equals("en-US", ignoreCase = true) }
        if (requestedAudio == AudioMode.DUB && !hasDub) {
            throw EngineException(
                EngineError.create(
                    scope = FailureScope.SOURCE,
                    code = EngineErrorCode.NO_SOURCE,
                    message = "KAA does not have an English dub for this title.",
                    providerId = providerId,
                )
            )
        }

        val targetEp = if (identity.mediaType == MediaKind.MOVIE) 1 else (identity.episode?.takeIf { it > 0 } ?: 1)
        val episodes = fetchAllEpisodes(showInfo)
        val ep = TitleMatcher.alignEpisode(
            episodes = episodes,
            targetEpisode = targetEp,
            titles = identity.titles,
            numberOf = { it.episodeNumber },
            titleOf = { it.title },
        ) ?: throw EngineException(
            EngineError.create(
                scope = FailureScope.SOURCE,
                code = EngineErrorCode.NOT_FOUND,
                message = "KAA episode $targetEp not found (${episodes.size} available).",
                providerId = providerId,
            )
        )

        val epSlug = validateSlug(ep.externalId, "episode slug")
        val serversResp = httpClient.getText(
            apiUrl("api/show/$showSlug/episode/$epSlug"),
            headerProfile,
        )!!
        val root = KaaParser.requireJsonObject(serversResp.body, "episode servers")
        val servers = KaaParser.parseServers(root)

        return servers.mapIndexedNotNull { idx, server ->
            KaaParser.buildStreamSource(server, idx, requestedAudio, config)
        }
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
            dub = true,
            skipTimestamps = false,
            requiresTlsImpersonation = false,
            formats = listOf(EngineStreamFormat.HLS),
        )
    }
}
