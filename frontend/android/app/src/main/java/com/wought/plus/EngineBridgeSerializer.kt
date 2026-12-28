package com.wought.plus.engine.bridge

import com.getcapacitor.JSArray
import com.getcapacitor.JSObject
import com.wought.plus.engine.core.AudioMode
import com.wought.plus.engine.core.ENGINE_CONTRACT_VERSION
import com.wought.plus.engine.core.EngineError
import com.wought.plus.engine.core.EngineResult
import com.wought.plus.engine.core.FallbackPolicy
import com.wought.plus.engine.core.GenreItem
import com.wought.plus.engine.core.MediaIdentity
import com.wought.plus.engine.core.MediaKind
import com.wought.plus.engine.core.MediaSourceKind
import com.wought.plus.engine.core.NormalizedStreamSource
import com.wought.plus.engine.core.ProviderDescriptor
import com.wought.plus.engine.core.ProviderEpisodeItem
import com.wought.plus.engine.core.ProviderMediaDetails
import com.wought.plus.engine.core.ProviderSearchResult
import com.wought.plus.engine.core.ResolveStreamsRequest
import com.wought.plus.engine.core.ResolveStreamsResponse
import com.wought.plus.engine.player.Media3PlaybackBus

/**
 * Pure DTO <-> JSON serialization helpers shared between `WoughtEnginePlugin`
 * and JVM unit tests. Guarantees sensitive upstream headers/cookies NEVER
 * cross the Capacitor JS bridge.
 */
object EngineBridgeSerializer {

    fun parseIdentity(obj: JSObject): MediaIdentity {
        val titlesArr = obj.getJSONArray("titles")
        val titles = mutableListOf<String>()
        if (titlesArr != null) {
            for (i in 0 until titlesArr.length()) {
                val t = titlesArr.optString(i).trim()
                if (t.isNotEmpty()) titles.add(t)
            }
        }
        return MediaIdentity(
            canonicalId = obj.getString("canonicalId") ?: "unknown",
            mediaSource = if (obj.getString("mediaSource") == "cinema") MediaSourceKind.CINEMA else MediaSourceKind.ANIME,
            mediaType = if (obj.getString("mediaType") == "movie") MediaKind.MOVIE else MediaKind.TV,
            tmdbId = obj.opt("tmdbId")?.let { (it as? Number)?.toInt() },
            anilistId = obj.opt("anilistId")?.let { (it as? Number)?.toInt() },
            imdbId = obj.getString("imdbId"),
            season = obj.opt("season")?.let { (it as? Number)?.toInt() },
            episode = obj.opt("episode")?.let { (it as? Number)?.toInt() },
            titles = titles,
            year = obj.opt("year")?.let { (it as? Number)?.toInt() },
        )
    }

    fun parseResolveRequest(obj: JSObject): ResolveStreamsRequest {
        val identityObj = obj.getJSObject("identity")
            ?: throw IllegalArgumentException("Missing identity object")
        val policyObj = obj.getJSObject("policy")
        val audio = AudioMode.fromWire(obj.getString("audio")) ?: AudioMode.SUB
        return ResolveStreamsRequest(
            requestId = obj.getString("requestId") ?: "req-${System.currentTimeMillis()}",
            identity = parseIdentity(identityObj),
            audio = audio,
            preferredProviderId = obj.getString("preferredProviderId"),
            preferredSourceId = obj.getString("preferredSourceId"),
            policy = FallbackPolicy(
                maxProviderAttempts = policyObj?.getInteger("maxProviderAttempts", 2) ?: 2,
                maxSourcesPerProvider = policyObj?.getInteger("maxSourcesPerProvider", 4) ?: 4,
                allowAudioFallback = false,
            ),
            correlationId = obj.getString("correlationId"),
        )
    }

    fun errorToJson(error: EngineError): JSObject = JSObject().apply {
        put("scope", error.scope.wire)
        put("code", error.code.wire)
        put("message", error.message)
        error.providerId?.let { put("providerId", it) }
        error.sourceId?.let { put("sourceId", it) }
        put("retryable", error.retryable)
        put("canRefreshSource", error.canRefreshSource)
        put("affectsProviderHealth", error.affectsProviderHealth)
        error.httpStatus?.let { put("httpStatus", it) }
    }

    fun okEnvelope(requestId: String, data: Any, correlationId: String? = null): JSObject = JSObject().apply {
        put("ok", true)
        put("contractVersion", ENGINE_CONTRACT_VERSION)
        put("requestId", requestId)
        correlationId?.let { put("correlationId", it) }
        put("data", data)
    }

    fun errEnvelope(requestId: String, error: EngineError, correlationId: String? = null): JSObject = JSObject().apply {
        put("ok", false)
        put("contractVersion", ENGINE_CONTRACT_VERSION)
        put("requestId", requestId)
        correlationId?.let { put("correlationId", it) }
        put("error", errorToJson(error))
    }

    fun providerToJson(p: ProviderDescriptor): JSObject = JSObject().apply {
        val healthStatus = if (p.health.wire == "cooldown") "cooling_down" else p.health.wire
        val audioModes = buildList {
            add("sub")
            if (p.capabilities.dub) add("dub")
        }
        put("providerId", p.providerId)
        put("displayName", p.displayName)
        put("executionTier", p.executionTier)
        put("providerGroup", p.providerGroup)
        put("enabled", p.enabled)
        put("requiresTlsImpersonation", p.capabilities.requiresTlsImpersonation)
        put("health", JSObject().apply {
            put("status", healthStatus)
            put("consecutiveFailures", p.consecutiveFailures)
            put("coolingDown", p.health.wire == "cooldown")
            put("lastCheckedAt", p.cooldownUntilUtc)
        })
        put("capabilities", JSObject().apply {
            put("movies", p.capabilities.movies)
            put("tv", p.capabilities.tv)
            put("anime", p.capabilities.anime)
            put("search", p.capabilities.search)
            put("details", p.capabilities.details)
            put("episodes", p.capabilities.episodes)
            put("streams", p.capabilities.streams)
            put("subtitles", p.capabilities.subtitles)
            put("audioModes", JSArray(audioModes))
            put("formats", JSArray(p.capabilities.formats.map { it.wire }))
        })
    }

    fun genreToJson(g: GenreItem): JSObject = JSObject().apply {
        put("id", g.id)
        put("slug", g.slug)
        put("name", g.name)
        g.image?.let { put("image", it) }
    }

    fun searchResultToJson(res: ProviderSearchResult): JSObject = JSObject().apply {
        put("providerId", res.providerId)
        put("query", res.query)
        put("page", res.page)
        put("hasNextPage", res.hasNextPage)
        put("items", JSArray().apply {
            res.items.forEach { item ->
                put(JSObject().apply {
                    put("providerId", item.providerId)
                    put("externalId", item.externalId)
                    put("title", item.title)
                    put("mediaType", item.mediaType.wire)
                    item.posterUrl?.let { put("posterUrl", it) }
                    item.year?.let { put("year", it) }
                    put("availableLanguages", JSArray(item.availableLanguages))
                })
            }
        })
    }

    fun detailsToJson(d: ProviderMediaDetails): JSObject = JSObject().apply {
        put("providerId", d.providerId)
        put("externalId", d.externalId)
        put("title", d.title)
        put("mediaType", d.mediaType.wire)
        d.description?.let { put("description", it) }
        d.posterUrl?.let { put("posterUrl", it) }
        d.backdropUrl?.let { put("backdropUrl", it) }
        d.rating?.let { put("rating", it) }
        d.status?.let { put("status", it) }
        put("genres", JSArray(d.genres))
        d.totalSeasons?.let { put("totalSeasons", it) }
        d.totalEpisodes?.let { put("totalEpisodes", it) }
        put("availableLanguages", JSArray(d.availableLanguages))
    }

    fun episodeToJson(ep: ProviderEpisodeItem): JSObject = JSObject().apply {
        put("externalId", ep.externalId)
        put("seasonNumber", ep.seasonNumber)
        put("episodeNumber", ep.episodeNumber)
        ep.title?.let { put("title", it) }
        ep.isFiller?.let { put("isFiller", it) }
        put("availableLanguages", JSArray(ep.availableLanguages))
    }

    /** Serializes ONLY safe metadata; NEVER emits Referer, Origin, User-Agent, Cookie, or raw CDN URLs. */
    fun sourceToJson(src: NormalizedStreamSource): JSObject = JSObject().apply {
        put("sourceId", src.sourceId)
        put("providerId", src.providerId)
        put("serverName", src.serverName)
        put("format", src.format.wire)
        put("url", src.url)
        src.mimeType?.let { put("mimeType", it) }
        src.quality?.let { put("quality", it) }
        put("audio", src.audio.wire)
        put("headerInfo", JSObject().apply {
            put("hasEngineManagedHeaders", src.headerInfo.hasEngineManagedHeaders)
        })
        put("requiresProxy", src.requiresProxy)
        put("refreshable", src.refreshable)
        src.expiresAt?.let { put("expiresAt", it) }
        put("supportsSeek", src.supportsSeek)
        put("supportsExternalSubtitles", src.supportsExternalSubtitles)
        put("subtitles", JSArray().apply {
            src.subtitles.forEach { sub ->
                put(JSObject().apply {
                    put("id", sub.id)
                    put("language", sub.language)
                    put("label", sub.label)
                    put("format", sub.format.wire)
                    put("url", sub.url)
                    put("isDefault", sub.isDefault)
                    put("hasEngineManagedHeaders", sub.hasEngineManagedHeaders)
                })
            }
        })
        put("skipWindows", JSArray().apply {
            src.skipWindows.forEach { win ->
                put(JSObject().apply {
                    put("startSec", win.startSec)
                    put("endSec", win.endSec)
                    put("kind", win.kind)
                })
            }
        })
    }

    fun resolveResultToJson(res: EngineResult<ResolveStreamsResponse>): JSObject = when (res) {
        is EngineResult.Ok -> okEnvelope(
            requestId = res.requestId,
            correlationId = res.correlationId,
            data = JSObject().apply {
                put("selected", sourceToJson(res.data.selected))
                put("candidates", JSArray().apply {
                    res.data.candidates.forEach { put(sourceToJson(it)) }
                })
                put("attempts", JSArray().apply {
                    res.data.attemptedProviders.forEach { pid ->
                        put(JSObject().apply { put("providerId", pid) })
                    }
                })
            },
        )
        is EngineResult.Err -> errEnvelope(res.requestId, res.error, res.correlationId)
    }

    fun playbackEventToJson(event: Media3PlaybackBus.PlaybackEventPayload): JSObject = JSObject().apply {
        put("playbackSessionId", event.playbackSessionId)
        put("seq", event.seq)
        put("timestampUtc", event.timestampUtc)
        put("type", event.type)
        for ((k, v) in event.fields) {
            if (v is Map<*, *>) {
                val nested = JSObject()
                for ((nk, nv) in v) {
                    if (nk is String) nested.put(nk, nv)
                }
                put(k, nested)
            } else {
                put(k, v)
            }
        }
    }
}
