package com.wought.plus.engine.anifam

import com.google.gson.Gson
import com.google.gson.reflect.TypeToken
import com.wought.plus.engine.core.AudioMode
import com.wought.plus.engine.core.EngineError
import com.wought.plus.engine.core.EngineErrorCode
import com.wought.plus.engine.core.EngineException
import com.wought.plus.engine.core.EngineStreamFormat
import com.wought.plus.engine.core.FailureScope
import com.wought.plus.engine.core.GenreItem
import com.wought.plus.engine.core.InternalResolvedSource
import com.wought.plus.engine.core.MediaIdentity
import com.wought.plus.engine.core.NativeStreamProvider
import com.wought.plus.engine.core.ProviderCapabilities
import com.wought.plus.engine.core.ProviderEpisodeItem
import com.wought.plus.engine.core.ProviderMediaDetails
import com.wought.plus.engine.core.ProviderSearchItem
import com.wought.plus.engine.core.ProviderSearchResult
import com.wought.plus.engine.core.SubtitleAsset
import com.wought.plus.engine.net.SharedHttpClient
import java.net.URLEncoder

/**
 * First native device-side provider implementing `NativeStreamProvider`.
 * Talks directly to `https://anifam.net/api/v1/app/` over the shared pooled OkHttpClient.
 * Zero Render or Vercel involvement.
 */
class AniFamProvider(
    private val httpClient: SharedHttpClient,
    private val config: AniFamConfig = AniFamConfig(),
    private val gson: Gson = Gson(),
) : NativeStreamProvider {

    override val providerId: String = AniFamConfig.PROVIDER_ID
    override val displayName: String = AniFamConfig.DISPLAY_NAME
    override val capabilities: ProviderCapabilities = CAPABILITIES

    private val headerProfile = config.toHeaderProfile()
    private val episodeIdCache = LinkedHashMap<Pair<Int, Int>, Int>(64, 0.75f, true)
    private val titleMatchCache = LinkedHashMap<Int, String>(64, 0.75f, true)

    private fun apiUrl(path: String): String =
        "${config.baseUrl.trimEnd('/')}${AniFamConfig.API_PREFIX}/${path.trimStart('/')}"

    private fun parsePositiveId(raw: String, label: String): Int {
        val cleaned = raw.trim().removePrefix("anifam_")
        return cleaned.toIntOrNull()?.takeIf { it > 0 }
            ?: throw EngineException(
                EngineError.create(
                    scope = FailureScope.PROVIDER_REQUEST,
                    code = EngineErrorCode.INVALID_URL,
                    message = "Invalid AniFam $label.",
                    providerId = providerId,
                )
            )
    }

    override suspend fun getGenres(): List<GenreItem> {
        val resp = httpClient.getText(apiUrl("genres"), headerProfile)
            ?: return emptyList()
        val json = AniFamParser.requireJsonArray(resp.body, "genres")
        val type = object : TypeToken<List<AniFamGenreDto>>() {}.type
        val list: List<AniFamGenreDto> = gson.fromJson(json, type) ?: emptyList()
        return list.map { AniFamParser.parseGenre(it, config.baseUrl) }
    }

    override suspend fun search(query: String, page: Int): ProviderSearchResult {
        val encoded = URLEncoder.encode(query.trim(), Charsets.UTF_8.name())
        val safePage = page.coerceAtLeast(1)
        val resp = httpClient.getText(
            apiUrl("search?q=$encoded&page=$safePage"),
            headerProfile,
        )!!
        val json = AniFamParser.requireJsonObject(resp.body, "search")
        val dto = gson.fromJson(json, AniFamBrowseResponseDto::class.java)
        return AniFamParser.parseSearchResponse(dto, query, safePage, config.baseUrl)
    }

    override suspend fun getDetails(externalId: String): ProviderMediaDetails? {
        val animeId = parsePositiveId(externalId, "anime ID")
        val resp = httpClient.getText(
            apiUrl("anime/$animeId"),
            headerProfile,
            allow404 = true,
        ) ?: return null
        val json = AniFamParser.requireJsonObject(resp.body, "details")
        val dto = gson.fromJson(json, AniFamAnimeDetailDto::class.java)
        return AniFamParser.parseDetails(dto, config.baseUrl)
    }

    override suspend fun getEpisodes(externalId: String, season: Int): List<ProviderEpisodeItem> {
        val animeId = parsePositiveId(externalId, "anime ID")
        val resp = httpClient.getText(apiUrl("anime/$animeId/episodes"), headerProfile)!!
        val json = AniFamParser.requireJsonObject(resp.body, "episodes")
        val dto = gson.fromJson(json, AniFamEpisodesResponseDto::class.java)
        val episodes = dto.data.map(AniFamParser::parseEpisode)
        synchronized(episodeIdCache) {
            for (ep in episodes) {
                ep.externalId.toIntOrNull()?.let { epId ->
                    episodeIdCache[animeId to ep.episodeNumber] = epId
                }
            }
            while (episodeIdCache.size > config.maxEpisodeCacheEntries) {
                val eldest = episodeIdCache.entries.iterator().next().key
                episodeIdCache.remove(eldest)
            }
        }
        return episodes
    }

    private suspend fun playEpisode(episodeId: Int, track: AudioMode): AniFamPlayResponseDto {
        val body = gson.toJson(mapOf("track" to track.wire))
        val resp = httpClient.postJson(apiUrl("episodes/$episodeId/play"), body, headerProfile)
        val json = AniFamParser.requireJsonObject(resp.body, "play")
        return gson.fromJson(json, AniFamPlayResponseDto::class.java)
    }

    private suspend fun resolveServer(episodeId: Int, serverId: Int, track: AudioMode): AniFamPlaySourceDto {
        val body = gson.toJson(mapOf("server_id" to serverId, "track" to track.wire))
        val resp = httpClient.postJson(apiUrl("episodes/$episodeId/resolve"), body, headerProfile)
        val json = AniFamParser.requireJsonObject(resp.body, "resolve")
        return gson.fromJson(json, AniFamPlaySourceDto::class.java)
    }

    private suspend fun resolveAnimeIdForIdentity(identity: MediaIdentity, explicitExternalId: String?): Int {
        if (!explicitExternalId.isNullOrBlank()) {
            return parsePositiveId(explicitExternalId, "anime ID")
        }
        val anilistId = identity.anilistId
        if (anilistId != null) {
            val cached = synchronized(titleMatchCache) { titleMatchCache[anilistId] }
            if (cached != null) return cached.toInt()
        }

        val queries = identity.titles.map { it.trim() }.filter { it.isNotEmpty() }.distinct()
        if (queries.isEmpty()) {
            throw EngineException(
                EngineError.create(
                    scope = FailureScope.SOURCE,
                    code = EngineErrorCode.NO_SOURCE,
                    message = "No title provided to match on AniFam.",
                    providerId = providerId,
                )
            )
        }

        for (query in queries) {
            val result = search(query, page = 1)
            val best = pickBestTitleMatch(result.items, queries)
            if (best != null) {
                val id = best.externalId.toIntOrNull()
                if (id != null && id > 0) {
                    if (anilistId != null) {
                        synchronized(titleMatchCache) { titleMatchCache[anilistId] = best.externalId }
                    }
                    return id
                }
            }
        }

        throw EngineException(
            EngineError.create(
                scope = FailureScope.SOURCE,
                code = EngineErrorCode.NOT_FOUND,
                message = "AniFam could not match this title.",
                providerId = providerId,
            )
        )
    }

    private fun pickBestTitleMatch(items: List<ProviderSearchItem>, queries: List<String>): ProviderSearchItem? {
        if (items.isEmpty()) return null
        val normQueries = queries.map(::normalizeTitle).toSet()
        return items.maxByOrNull { item ->
            val normTitle = normalizeTitle(item.title)
            when {
                normTitle in normQueries -> 100
                normQueries.any { normTitle.startsWith(it) || it.startsWith(normTitle) } -> 75
                normQueries.any { normTitle.contains(it) || it.contains(normTitle) } -> 50
                else -> 0
            }
        }?.takeIf { candidate ->
            val normTitle = normalizeTitle(candidate.title)
            normQueries.any { normTitle == it || normTitle.startsWith(it) || it.startsWith(normTitle) || normTitle.contains(it) }
        }
    }

    private fun normalizeTitle(value: String): String =
        value.lowercase().replace(Regex("[^a-z0-9]+"), " ").trim()

    private suspend fun resolveEpisodeId(animeId: Int, episodeNumber: Int): Int? {
        synchronized(episodeIdCache) {
            episodeIdCache[animeId to episodeNumber]?.let { return it }
        }
        val episodes = getEpisodes(animeId.toString())
        return episodes.firstOrNull { it.episodeNumber == episodeNumber }?.externalId?.toIntOrNull()
    }

    override suspend fun resolveStreams(
        identity: MediaIdentity,
        audio: AudioMode,
        externalId: String?,
    ): List<InternalResolvedSource> {
        // Strict sub/dub preservation: only accept sub or dub for AniFam.
        val track = when (audio) {
            AudioMode.SUB -> AudioMode.SUB
            AudioMode.DUB -> AudioMode.DUB
            AudioMode.ORIGINAL -> return emptyList()
        }

        val animeId = resolveAnimeIdForIdentity(identity, externalId)
        val epNumber = identity.episode?.takeIf { it > 0 } ?: 1
        val epId = resolveEpisodeId(animeId, epNumber) ?: return emptyList()

        val playResp = playEpisode(epId, track)
        val availableTracks = playResp.tracks.map { it.trim().lowercase() }.filter { it.isNotEmpty() }

        val resolvedList = mutableListOf<InternalResolvedSource>()
        val seenIds = HashSet<String>()
        val allSubtitles = mutableListOf<SubtitleAsset>()
        val resolvable = mutableListOf<Pair<Int, AniFamPlaySourceDto>>()

        fun register(dto: AniFamPlaySourceDto, index: Int) {
            val parsed = AniFamParser.parseStreamSource(dto, index, track) ?: return
            if (seenIds.add(parsed.publicSource.sourceId)) {
                resolvedList.add(parsed)
                allSubtitles.addAll(parsed.publicSource.subtitles)
            }
        }

        playResp.sources.forEachIndexed { idx, src ->
            val format = AniFamParser.inferStreamFormat(src.kind, src.url.orEmpty())
            val isDirect = format in listOf(EngineStreamFormat.HLS, EngineStreamFormat.DASH, EngineStreamFormat.MP4) &&
                !src.url.isNullOrBlank()
            if (isDirect) {
                register(src, idx)
            } else if (src.serverId != null) {
                resolvable.add(idx to src)
            }
        }

        // Bounded /resolve fan-out; never hammer remaining servers after HTTP 401/403 denial.
        for ((idx, candidate) in resolvable.take(config.maxResolveServers.coerceAtLeast(0))) {
            val serverId = candidate.serverId ?: continue
            try {
                val resolved = resolveServer(epId, serverId, track)
                val merged = resolved.copy(
                    serverId = resolved.serverId ?: serverId,
                    server = resolved.server ?: candidate.server,
                )
                if (!merged.url.isNullOrBlank()) {
                    register(merged, playResp.sources.size + idx)
                } else {
                    register(candidate, playResp.sources.size + idx)
                }
            } catch (ee: EngineException) {
                if (ee.error.code == EngineErrorCode.ACCESS_DENIED) {
                    break
                }
                if (!candidate.url.isNullOrBlank()) {
                    register(candidate, playResp.sources.size + idx)
                }
            }
        }

        // Best-effort subtitle enrichment from alternate track WITHOUT changing requested audio language.
        val altTrack = if (track == AudioMode.SUB) AudioMode.DUB else AudioMode.SUB
        if (availableTracks.isEmpty() || altTrack.wire in availableTracks) {
            runCatching {
                val altResp = playEpisode(epId, altTrack)
                altResp.sources.forEach { src ->
                    src.subtitles.forEachIndexed { subIdx, sub ->
                        AniFamParser.parseSubtitle(sub, allSubtitles.size + subIdx)?.let(allSubtitles::add)
                    }
                }
            }
        }

        val mergedSubtitles = AniFamParser.deduplicateSubtitles(allSubtitles)
        return resolvedList.map { item ->
            item.copy(
                publicSource = item.publicSource.copy(subtitles = mergedSubtitles)
            )
        }.sortedByDescending { src ->
            val name = src.publicSource.serverName.lowercase()
            when {
                src.publicSource.format == EngineStreamFormat.HLS && name == "anifam" -> 100
                src.publicSource.format == EngineStreamFormat.HLS -> 80
                src.publicSource.format == EngineStreamFormat.MP4 -> 60
                src.publicSource.format == EngineStreamFormat.IFRAME -> 20
                else -> 10
            }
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
            subtitles = true,
            dub = true,
            skipTimestamps = true,
            requiresTlsImpersonation = false,
            formats = listOf(EngineStreamFormat.HLS, EngineStreamFormat.IFRAME),
        )
    }
}
