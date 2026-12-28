package com.wought.plus.engine.animeheaven

import com.wought.plus.engine.core.AudioMode
import com.wought.plus.engine.core.EngineStreamFormat
import com.wought.plus.engine.core.InternalResolvedSource
import com.wought.plus.engine.core.MediaKind
import com.wought.plus.engine.core.NormalizedStreamSource
import com.wought.plus.engine.core.PlaybackHeaderDescriptor
import com.wought.plus.engine.core.ProviderEpisodeItem
import com.wought.plus.engine.core.ProviderSearchItem
import com.wought.plus.engine.core.ProviderSearchResult
import com.wought.plus.engine.core.TitleMatcher
import java.net.URI
import java.net.URLDecoder

data class AnimeHeavenEpisode(
    val number: Int,
    val key: String,
    val title: String,
)

/**
 * Pure regex HTML parsers grounded in `Anivexa-API/providers/animeheaven.js`.
 * Zero script execution.
 */
object AnimeHeavenParser {
    private val ANCHOR_RE = Regex("""<a\b((?:[^>"']|"[^"]*"|'[^']*')*)>([\s\S]*?)</a>""", RegexOption.IGNORE_CASE)
    private val FASTNAME_RE = Regex("""<([a-z][a-z0-9]*)\b[^>]*class=["'][^"']*\bfastname\b[^"']*["'][^>]*>([\s\S]*?)</\1>""", RegexOption.IGNORE_CASE)
    private val IMG_RE = Regex("""<img\b((?:[^>"']|"[^"]*"|'[^']*')*)>""", RegexOption.IGNORE_CASE)
    private val WATCH2_RE = Regex("""<[^>]*class=["'][^"']*\bwatch2\b[^"']*["'][^>]*>([\s\S]*?)</[^>]+>""", RegexOption.IGNORE_CASE)
    private val VIDEO_RE = Regex("""<video\b[\s\S]*?</video>""", RegexOption.IGNORE_CASE)
    private val SOURCE_RE = Regex("""<source\b((?:[^>"']|"[^"]*"|'[^']*')*)>""", RegexOption.IGNORE_CASE)
    private val DUB_RE = Regex("""(?:^|[-\s(])dub(?:bed)?(?:$|[-\s)])""", RegexOption.IGNORE_CASE)
    private val TAGS_RE = Regex("""<[^>]*>""")
    private val WS_RE = Regex("""\s+""")

    fun decodeEntities(raw: String): String =
        raw
            .replace("&quot;", "\"")
            .replace("&#039;", "'")
            .replace("&#39;", "'")
            .replace("&apos;", "'")
            .replace("&lt;", "<")
            .replace("&gt;", ">")
            .replace("&amp;", "&")
            .let { s ->
                Regex("""&#(\d+);""").replace(s) { m ->
                    m.groupValues[1].toIntOrNull()?.toChar()?.toString() ?: m.value
                }
            }

    fun stripTags(html: String): String =
        decodeEntities(TAGS_RE.replace(html, " ").replace(WS_RE, " ")).trim()

    fun attribute(attributes: String, name: String): String {
        val re = Regex("""(?:^|\s)${Regex.escape(name)}\s*=\s*(?:"([^"]*)"|'([^']*)')""", RegexOption.IGNORE_CASE)
        val m = re.find(attributes) ?: return ""
        return decodeEntities(m.groupValues[1].ifEmpty { m.groupValues[2] })
    }

    fun isDubEntry(title: String): Boolean = DUB_RE.containsMatchIn(title)

    fun parseSearchResults(html: String, query: String, page: Int): ProviderSearchResult {
        val seen = LinkedHashSet<String>()
        val items = mutableListOf<ProviderSearchItem>()
        for (match in ANCHOR_RE.findAll(html)) {
            val href = attribute(match.groupValues[1], "href")
            if (!Regex("""anime\.php\?""", RegexOption.IGNORE_CASE).containsMatchIn(href)) continue
            val id = href.substringAfter("?", "").trim()
            if (id.isEmpty() || !seen.add(id)) continue
            val inner = match.groupValues[2]
            val fastName = FASTNAME_RE.find(inner)?.groupValues?.get(2)?.let(::stripTags).orEmpty()
            val imgAttrs = IMG_RE.find(inner)?.groupValues?.get(1).orEmpty()
            val title = fastName.ifEmpty { attribute(imgAttrs, "alt").trim() }
            if (title.isEmpty()) continue
            items.add(
                ProviderSearchItem(
                    providerId = AnimeHeavenConfig.PROVIDER_ID,
                    externalId = id,
                    title = title,
                    mediaType = MediaKind.TV,
                    availableLanguages = listOf("sub"),
                )
            )
        }
        return ProviderSearchResult(
            providerId = AnimeHeavenConfig.PROVIDER_ID,
            query = query.trim(),
            page = page.coerceAtLeast(1),
            hasNextPage = false,
            items = items,
        )
    }

    fun parseEpisodesRaw(html: String): List<AnimeHeavenEpisode> {
        val byKey = LinkedHashMap<String, AnimeHeavenEpisode>()
        for (match in ANCHOR_RE.findAll(html)) {
            val attrsRaw = match.groupValues[1]
            val inner = match.groupValues[2]
            val text = stripTags(inner)
            val attrsJoined = listOf(
                attribute(attrsRaw, "onmouseover"),
                attribute(attrsRaw, "onclick"),
                attribute(attrsRaw, "href"),
            ).joinToString(" ")
            if (!Regex("""(?:gate[ha]\s*\(|gate\.php|episode)""", RegexOption.IGNORE_CASE).containsMatchIn("$attrsJoined $text")) {
                continue
            }
            val keyRaw = Regex("""gate[ha]\s*\(\s*["']([^"']+)["']""", RegexOption.IGNORE_CASE).find(attrsJoined)?.groupValues?.get(1)
                ?: Regex("""gate[ha]\s*\(\s*([^,)\s]+)""", RegexOption.IGNORE_CASE).find(attrsJoined)?.groupValues?.get(1)
                ?: Regex("""[?&](?:key|id)=([^&#]+)""", RegexOption.IGNORE_CASE).find(attribute(attrsRaw, "href"))?.groupValues?.get(1)
                ?: continue
            val watch2 = WATCH2_RE.find(inner)?.groupValues?.get(1)?.let(::stripTags).orEmpty()
            val rawNum = watch2.ifEmpty {
                Regex("""episode\s*([0-9]+(?:\.[0-9]+)?)""", RegexOption.IGNORE_CASE).find(text)?.groupValues?.get(1)
                    ?: Regex("""^([0-9]+(?:\.[0-9]+)?)$""").find(text)?.groupValues?.get(1)
                    ?: ""
            }
            val number = rawNum.trimStart('0').toIntOrNull() ?: continue
            if (number < 1) continue
            val decodedKey = runCatching { URLDecoder.decode(keyRaw, Charsets.UTF_8.name()) }.getOrDefault(keyRaw)
            byKey[decodedKey] = AnimeHeavenEpisode(number, decodedKey, "Episode $number")
        }
        val seenNums = HashSet<Int>()
        return byKey.values
            .sortedBy { it.number }
            .filter { seenNums.add(it.number) }
    }

    fun toProviderEpisodes(raw: List<AnimeHeavenEpisode>): List<ProviderEpisodeItem> =
        raw.map { ep ->
            ProviderEpisodeItem(
                externalId = ep.key,
                seasonNumber = 1,
                episodeNumber = ep.number,
                title = ep.title,
                availableLanguages = listOf("sub"),
            )
        }

    fun parseGateSources(html: String): List<String> {
        if (Regex("""watch\s+episode\s+on\s+animeheaven\.me""", RegexOption.IGNORE_CASE).containsMatchIn(stripTags(html))) {
            return emptyList()
        }
        val urls = LinkedHashSet<String>()
        for (video in VIDEO_RE.findAll(html)) {
            for (source in SOURCE_RE.findAll(video.value)) {
                var src = attribute(source.groupValues[1], "src").trim()
                if (src.startsWith("//")) src = "https:$src"
                if (src.startsWith("https://", ignoreCase = true) || src.startsWith("http://", ignoreCase = true)) {
                    urls.add(src)
                }
            }
        }
        return urls.sortedByDescending { Regex("""\.mp4(?:$|\?)""", RegexOption.IGNORE_CASE).containsMatchIn(it) }
    }

    fun toResolvedSources(urls: List<String>, audio: AudioMode, config: AnimeHeavenConfig): List<InternalResolvedSource> {
        val headers = config.mediaHeaders.toMap()
        return urls.mapIndexedNotNull { idx, rawUrl ->
            val isValid = runCatching {
                val scheme = URI(rawUrl).scheme
                scheme.equals("https", ignoreCase = true) || scheme.equals("http", ignoreCase = true)
            }.getOrDefault(false)
            if (!isValid) return@mapIndexedNotNull null
            val sourceId = "animeheaven_mp4_${idx + 1}"
            val publicSource = NormalizedStreamSource(
                sourceId = sourceId,
                providerId = AnimeHeavenConfig.PROVIDER_ID,
                serverName = "AnimeHeaven${if (idx > 0) " ${idx + 1}" else ""}",
                format = EngineStreamFormat.MP4,
                url = "native://$sourceId",
                mimeType = "video/mp4",
                quality = null,
                audio = audio,
                headerInfo = PlaybackHeaderDescriptor(hasEngineManagedHeaders = headers.isNotEmpty()),
                requiresProxy = false,
                refreshable = true,
                subtitles = emptyList(),
                skipWindows = emptyList(),
                supportsSeek = true,
                supportsExternalSubtitles = false,
            )
            InternalResolvedSource(
                publicSource = publicSource,
                realStreamUrl = rawUrl,
                upstreamHeaders = headers,
                subtitleHeaders = emptyMap(),
            )
        }
    }

    fun scoreCandidate(item: ProviderSearchItem, targetTitles: List<String>): Double {
        if (isDubEntry(item.title)) return 0.0
        if (TitleMatcher.titleMarkersConflict(targetTitles, listOf(item.title), allowMissing = true)) {
            return 0.0
        }
        return TitleMatcher.titleIdentityScore(targetTitles, listOf(item.title))
    }
}
