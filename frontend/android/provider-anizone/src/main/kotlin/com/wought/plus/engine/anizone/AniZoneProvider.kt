package com.wought.plus.engine.anizone

import com.google.gson.Gson
import com.google.gson.JsonArray
import com.wought.plus.engine.core.AudioMode
import com.wought.plus.engine.core.EngineError
import com.wought.plus.engine.core.EngineErrorCode
import com.wought.plus.engine.core.EngineException
import com.wought.plus.engine.core.EngineStreamFormat
import com.wought.plus.engine.core.FailureScope
import com.wought.plus.engine.core.InternalResolvedSource
import com.wought.plus.engine.core.MediaIdentity
import com.wought.plus.engine.core.NativeStreamProvider
import com.wought.plus.engine.core.ProviderCapabilities
import com.wought.plus.engine.core.ProviderEpisodeItem
import com.wought.plus.engine.core.ProviderMediaDetails
import com.wought.plus.engine.core.ProviderSearchResult
import com.wought.plus.engine.core.TitleMatcher
import com.wought.plus.engine.net.SharedHttpClient
import java.net.URLEncoder

/**
 * Native Kotlin AniZone (`anizone.to`) provider grounded in
 * `Anivexa-API/providers/anizone.js`.
 *
 * Uses shared `TitleMatcher` (alternate titles, generated queries, conflict
 * detection, episode alignment via `sourceNumber`), validated redirects
 * (`anizone.to` / `www.anizone.to`), and sanitized diagnostics (never exposes
 * cookies, CSRF tokens, or raw HTML to JS). Sub-only; dub fails cleanly with
 * `NO_SOURCE`.
 */
class AniZoneProvider(
    private val httpClient: SharedHttpClient,
    private val config: AniZoneConfig = AniZoneConfig(),
    private val gson: Gson = Gson(),
) : NativeStreamProvider {

    override val providerId: String = AniZoneConfig.PROVIDER_ID
    override val displayName: String = AniZoneConfig.DISPLAY_NAME
    override val capabilities: ProviderCapabilities = CAPABILITIES

    private val headerProfile = config.toHeaderProfile()
    private val slugCache = LinkedHashMap<Int, String>(64, 0.75f, true)

    private fun pageUrl(path: String): String =
        "${config.baseUrl.trimEnd('/')}/${path.trimStart('/')}"

    private fun validateSlug(raw: String): String {
        val cleaned = raw.trim()
        if (!Regex("""^[a-z0-9-]+$""", RegexOption.IGNORE_CASE).matches(cleaned)) {
            throw EngineException(
                EngineError.create(
                    scope = FailureScope.PROVIDER_REQUEST,
                    code = EngineErrorCode.INVALID_URL,
                    message = "Invalid AniZone slug.",
                    providerId = providerId,
                )
            )
        }
        return cleaned
    }

    private suspend fun searchWithCandidates(query: String, page: Int): Pair<ProviderSearchResult, List<AniZoneSearchCandidate>> {
        val encoded = URLEncoder.encode(query.trim(), Charsets.UTF_8.name())
        val resp = httpClient.getText(pageUrl("anime?search=$encoded"), headerProfile)!!
        val parsed = AniZoneParser.parseSearchCandidates(resp.body, query, page)
        if (parsed.second.isEmpty() && !resp.body.contains("items", ignoreCase = true)) {
            val diag = AniZoneParser.describePageDiagnostics(
                resp.body, resp.statusCode, resp.finalHost, resp.contentType
            )
            throw EngineException(
                EngineError.create(
                    scope = FailureScope.PROVIDER_REQUEST,
                    code = EngineErrorCode.MALFORMED,
                    message = "AniZone search payload missing ($diag).",
                    providerId = providerId,
                    httpStatus = resp.statusCode,
                )
            )
        }
        return parsed
    }

    override suspend fun search(query: String, page: Int): ProviderSearchResult =
        searchWithCandidates(query, page).first

    override suspend fun getDetails(externalId: String): ProviderMediaDetails? {
        val slug = validateSlug(externalId)
        val resp = httpClient.getText(pageUrl("anime/$slug"), headerProfile, allow404 = true)
            ?: return null
        return AniZoneParser.parseDetailsFromHtml(slug, resp.body)
    }

    override suspend fun getEpisodes(externalId: String, season: Int): List<ProviderEpisodeItem> {
        val slug = validateSlug(externalId)
        val resp = httpClient.getText(pageUrl("anime/$slug"), headerProfile)!!
        var state = AniZoneParser.parseInitialLivewireState(resp.body)
        if (state.items.size() == 0) {
            val diag = AniZoneParser.describePageDiagnostics(
                resp.body, resp.statusCode, resp.finalHost, resp.contentType
            )
            throw EngineException(
                EngineError.create(
                    scope = FailureScope.SOURCE,
                    code = EngineErrorCode.MALFORMED,
                    message = "AniZone episode list payload missing ($diag).",
                    providerId = providerId,
                    httpStatus = resp.statusCode,
                )
            )
        }

        val allItems = JsonArray().apply { addAll(state.items) }
        var pageCount = 1
        while (state.hasMore && !state.cursor.isNullOrBlank() &&
            !state.snapshot.isNullOrBlank() && !state.csrfToken.isNullOrBlank() &&
            pageCount < config.maxEpisodePages
        ) {
            val livewireBody = gson.toJson(
                mapOf(
                    "components" to listOf(
                        mapOf(
                            "snapshot" to state.snapshot,
                            "updates" to emptyMap<String, Any>(),
                            "calls" to listOf(
                                mapOf(
                                    "path" to "",
                                    "method" to "loadPage",
                                    "params" to listOf(state.cursor),
                                )
                            ),
                        )
                    )
                )
            )
            val nextResp = runCatching {
                httpClient.postJson(
                    url = pageUrl("livewire/update"),
                    jsonBody = livewireBody,
                    profile = headerProfile,
                    extraHeaders = mapOf(
                        "Accept" to "application/json, text/plain, */*",
                        "X-Livewire" to "",
                        "X-CSRF-TOKEN" to state.csrfToken.orEmpty(),
                        "X-Requested-With" to "XMLHttpRequest",
                        "Origin" to config.baseUrl.trimEnd('/'),
                        "Referer" to pageUrl("anime/$slug"),
                    ),
                )
            }.getOrNull() ?: break
            val nextState = AniZoneParser.parseLivewireContinuation(nextResp.body, state.csrfToken) ?: break
            allItems.addAll(nextState.items)
            state = nextState
            pageCount++
        }

        return AniZoneParser.parseEpisodes(allItems)
    }

    private suspend fun resolveSlug(identity: MediaIdentity, explicitExternalId: String?): String {
        if (!explicitExternalId.isNullOrBlank()) {
            return validateSlug(explicitExternalId)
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
                    message = "No title provided to match on AniZone.",
                    providerId = providerId,
                )
            )
        }

        val discovered = LinkedHashMap<String, AniZoneSearchCandidate>()
        var lastError: EngineException? = null
        val queries = TitleMatcher.buildTitleSearchQueries(titles, 12)
        for (query in queries) {
            try {
                val (_, candidates) = searchWithCandidates(query, page = 1)
                for (c in candidates) {
                    discovered.putIfAbsent(c.item.externalId, c)
                }
                if (candidates.any { AniZoneParser.scoreCandidate(it, titles, identity.year, identity.mediaType) >= 0.92 }) {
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

        if (discovered.isEmpty() && lastError != null) {
            throw lastError
        }

        val best = discovered.values
            .map { it to AniZoneParser.scoreCandidate(it, titles, identity.year, identity.mediaType) }
            .maxByOrNull { it.second }

        if (best == null || best.second < 0.65) {
            throw EngineException(
                EngineError.create(
                    scope = FailureScope.SOURCE,
                    code = EngineErrorCode.NOT_FOUND,
                    message = "AniZone could not confidently match this title (${discovered.size} candidates checked).",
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
        // Strict sub/dub preservation: AniZone is sub-only.
        if (audio != AudioMode.SUB) {
            throw EngineException(
                EngineError.create(
                    scope = FailureScope.SOURCE,
                    code = EngineErrorCode.NO_SOURCE,
                    message = "AniZone only provides subtitled (SUB) streams.",
                    providerId = providerId,
                )
            )
        }

        val slug = resolveSlug(identity, externalId)
        val requestedEp = identity.episode?.takeIf { it > 0 } ?: 1

        // Align against the real series episode list so `sourceNumber` is used
        // rather than blindly requesting `/anime/$slug/$requestedEp`.
        val episodes = getEpisodes(slug)
        val aligned = TitleMatcher.alignEpisode(
            episodes = episodes,
            targetEpisode = requestedEp,
            titles = identity.titles,
            numberOf = { it.episodeNumber },
            titleOf = { it.title },
        ) ?: throw EngineException(
            EngineError.create(
                scope = FailureScope.SOURCE,
                code = EngineErrorCode.NOT_FOUND,
                message = "AniZone episode $requestedEp not found (${episodes.size} available).",
                providerId = providerId,
            )
        )

        val sourceNumber = aligned.externalId
        val resp = httpClient.getText(
            pageUrl("anime/$slug/$sourceNumber"),
            headerProfile,
            extraHeaders = mapOf("Referer" to pageUrl("anime/$slug")),
            allow404 = true,
        ) ?: throw EngineException(
            EngineError.create(
                scope = FailureScope.SOURCE,
                code = EngineErrorCode.NOT_FOUND,
                message = "AniZone watch page missing (HTTP 404, episode=$sourceNumber).",
                providerId = providerId,
                httpStatus = 404,
            )
        )

        val payload = AniZoneParser.parseWatchPayload(resp.body)
            ?: run {
                val diag = AniZoneParser.describePageDiagnostics(
                    resp.body, resp.statusCode, resp.finalHost, resp.contentType
                )
                throw EngineException(
                    EngineError.create(
                        scope = FailureScope.SOURCE,
                        code = EngineErrorCode.MALFORMED,
                        message = "AniZone player payload not found ($diag).",
                        providerId = providerId,
                        httpStatus = resp.statusCode,
                    )
                )
            }

        return listOf(AniZoneParser.toResolvedSource(payload, AudioMode.SUB, config))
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
            subtitles = true,
            dub = false,
            skipTimestamps = false,
            requiresTlsImpersonation = false,
            formats = listOf(EngineStreamFormat.HLS),
        )
    }
}
