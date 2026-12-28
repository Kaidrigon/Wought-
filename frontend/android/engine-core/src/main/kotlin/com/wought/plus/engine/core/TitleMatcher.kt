package com.wought.plus.engine.core

import java.text.Normalizer

/**
 * Shared title matching, query generation, conflict detection, and episode
 * alignment helpers ported cleanly from `Anivexa-API/core/new-provider-utils.js`.
 */
object TitleMatcher {

    private val STOP_WORDS = setOf(
        "a", "an", "and", "of", "the", "to", "in", "on", "for", "no", "wa",
        "season", "part", "stage", "cour", "chapter", "chapters", "episode",
        "episodes", "movie", "film", "tv", "ova", "ona", "special", "specials",
        "final", "finale", "arc",
    )

    private val ORDINAL_VALUES = mapOf(
        "one" to "1", "first" to "1",
        "two" to "2", "second" to "2",
        "three" to "3", "third" to "3",
        "four" to "4", "fourth" to "4",
        "five" to "5", "fifth" to "5",
        "six" to "6", "sixth" to "6",
        "seven" to "7", "seventh" to "7",
        "eight" to "8", "eighth" to "8",
        "nine" to "9", "ninth" to "9",
        "ten" to "10", "tenth" to "10",
    )

    private val ROMAN_NUMERALS = mapOf(
        "1" to "I", "2" to "II", "3" to "III", "4" to "IV", "5" to "V",
        "6" to "VI", "7" to "VII", "8" to "VIII", "9" to "IX", "10" to "X",
    )

    private val NUMBER_WORDS = mapOf(
        "1" to "First", "2" to "Second", "3" to "Third", "4" to "Fourth", "5" to "Fifth",
        "6" to "Sixth", "7" to "Seventh", "8" to "Eighth", "9" to "Ninth", "10" to "Tenth",
    )

    private val EXPLICIT_MARKERS = listOf("season", "part", "stage", "cour")
    private val ROMAN_RE = Regex("^(?=.)M{0,3}(CM|CD|D?C{0,3})(XC|XL|L?X{0,3})(IX|IV|V?I{0,3})$")
    private val DIACRITICS_RE = Regex("\\p{InCombiningDiacriticalMarks}+")
    private val NON_ALNUM_UNICODE_RE = Regex("[^\\p{L}\\p{N}]+")
    private val NON_ALNUM_ASCII_RE = Regex("[^a-z0-9]+")
    private val AUDIO_SUFFIX_RE = Regex("\\s+(?:english\\s+)?(?:subbed|dubbed|sub|dub)$", RegexOption.IGNORE_CASE)
    private val ORDINAL_NUM_RE = Regex("^\\d+(?:st|nd|rd|th)?$")
    private val JP_MARKER_RE = Regex("第(\\d+|[一二三四五六七八九十]+)(期|部|クール)")
    private val JP_DIGITS = mapOf(
        "一" to 1, "二" to 2, "三" to 3, "四" to 4, "五" to 5,
        "六" to 6, "七" to 7, "八" to 8, "九" to 9, "十" to 10,
    )
    private val TOKEN_PATTERN =
        "(\\d+(?:st|nd|rd|th)?|one|first|two|second|three|third|four|fourth|five|fifth|six|sixth|seven|seventh|eight|eighth|nine|ninth|ten|tenth|[ivxlcdm]+)"

    fun titleText(value: String?): String {
        val normalized = Normalizer.normalize(value.orEmpty().lowercase(), Normalizer.Form.NFKD)
        return DIACRITICS_RE.replace(normalized, "")
            .replace(NON_ALNUM_UNICODE_RE, " ")
            .trim()
    }

    fun compactNorm(value: String?): String =
        NON_ALNUM_ASCII_RE.replace(value.orEmpty().lowercase(), "")

    fun stripAudioVariant(value: String?): String =
        AUDIO_SUFFIX_RE.replace(value.orEmpty(), "").trim()

    private fun romanValue(raw: String): Int {
        val roman = raw.uppercase()
        if (!ROMAN_RE.matches(roman)) return 0
        val values = mapOf('I' to 1, 'V' to 5, 'X' to 10, 'L' to 50, 'C' to 100, 'D' to 500, 'M' to 1000)
        var total = 0
        for (i in roman.indices) {
            val cur = values[roman[i]] ?: 0
            val next = if (i + 1 < roman.length) (values[roman[i + 1]] ?: 0) else 0
            total += if (cur < next) -cur else cur
        }
        return total
    }

    fun markerNumber(raw: String?): String? {
        val lower = raw.orEmpty().lowercase()
        ORDINAL_VALUES[lower]?.let { return it }
        val token = lower.replace(Regex("(?:st|nd|rd|th)$"), "")
        if (token.matches(Regex("^\\d+$"))) return token.toIntOrNull()?.toString()
        ORDINAL_VALUES[token]?.let { return it }
        val roman = romanValue(token)
        return if (roman in 1..20) roman.toString() else null
    }

    fun markerValues(value: String?): Map<String, Set<String>> {
        val normalized = titleText(value)
        val compact = normalized.replace(" ", "")
        val markers = LinkedHashMap<String, MutableSet<String>>()

        fun add(key: String, v: String) {
            markers.getOrPut(key) { LinkedHashSet() }.add(v)
        }

        for (marker in EXPLICIT_MARKERS) {
            Regex("$marker(\\d+)").findAll(compact).forEach { add(marker, it.groupValues[1]) }
            Regex("(\\d+)(?:st|nd|rd|th)$marker").findAll(compact).forEach { add(marker, it.groupValues[1]) }
            for ((word, num) in listOf(
                "one" to "1", "two" to "2", "three" to "3", "four" to "4", "five" to "5",
                "first" to "1", "second" to "2", "third" to "3", "fourth" to "4", "fifth" to "5",
            )) {
                if (compact.contains("$marker$word") || compact.contains("$word$marker")) {
                    add(marker, num)
                }
            }
            Regex("\\b$marker\\s*$TOKEN_PATTERN\\b", RegexOption.IGNORE_CASE)
                .findAll(normalized).forEach { m -> markerNumber(m.groupValues[1])?.let { add(marker, it) } }
            Regex("\\b$TOKEN_PATTERN\\s*$marker\\b", RegexOption.IGNORE_CASE)
                .findAll(normalized).forEach { m -> markerNumber(m.groupValues[1])?.let { add(marker, it) } }
        }

        JP_MARKER_RE.findAll(compact).forEach { m ->
            val num = JP_DIGITS[m.groupValues[1]] ?: m.groupValues[1].toIntOrNull() ?: return@forEach
            if (num >= 1) {
                val key = when (m.groupValues[2]) {
                    "期" -> "season"
                    "部" -> "part"
                    else -> "cour"
                }
                add(key, num.toString())
            }
        }

        Regex("final(season|chapters?|part|arc)").findAll(compact).forEach { m ->
            val v = m.groupValues[1]
            add("final", if (v.startsWith("chapter")) "chapters" else v)
        }

        if (Regex("movie|film|gekijouban").containsMatchIn(compact)) add("format", "movie")
        Regex("\\b(ova|ona|special)\\b").find(normalized)?.let { add("format", it.groupValues[1]) }

        val ending = normalized.split(Regex("\\s+")).lastOrNull().orEmpty()
        val endDigits = Regex("^(\\d{1,2})(?:st|nd|rd|th)?$").find(ending)?.groupValues?.get(1)
            ?: Regex("(?:^|\\s)s(\\d{1,2})$", RegexOption.IGNORE_CASE).find(normalized)?.groupValues?.get(1)
        val endingVal = if (endDigits != null) {
            endDigits.toIntOrNull()?.toString()
        } else if (ending.matches(Regex("^[ivxlcdm]+$"))) {
            markerNumber(ending)
        } else {
            null
        }
        if (endingVal != null && EXPLICIT_MARKERS.none { markers[it]?.contains(endingVal) == true }) {
            add("numbered", endingVal)
        }

        Regex("(?:movie|film)(\\d+)").findAll(compact).forEach { add("numbered", it.groupValues[1]) }
        return markers
    }

    private fun titleWords(value: String?): Set<String> {
        val words = titleText(stripAudioVariant(value)).split(Regex("\\s+")).filter { it.isNotEmpty() }
        val markerSet = EXPLICIT_MARKERS.toSet()
        return words.filterIndexed { i, w ->
            val prev = words.getOrNull(i - 1)
            val next = words.getOrNull(i + 1)
            w.length > 1 &&
                w !in STOP_WORDS &&
                !ORDINAL_NUM_RE.matches(w) &&
                !(markerNumber(w) != null && (prev in markerSet || next in markerSet))
        }.toSet()
    }

    fun unicodeDice(a: String, b: String): Double {
        val left = titleText(a).replace(" ", "")
        val right = titleText(b).replace(" ", "")
        if (left == right) return 1.0
        if (left.length < 2 || right.length < 2) return 0.0
        val bigrams = HashMap<String, Int>()
        for (i in 0 until left.length - 1) {
            val bg = left.substring(i, i + 2)
            bigrams[bg] = (bigrams[bg] ?: 0) + 1
        }
        var hits = 0
        for (i in 0 until right.length - 1) {
            val bg = right.substring(i, i + 2)
            val count = bigrams[bg] ?: 0
            if (count > 0) {
                hits++
                bigrams[bg] = count - 1
            }
        }
        return (2.0 * hits) / (left.length + right.length - 2)
    }

    fun titleMarkersConflict(
        targetTitles: List<String>,
        candidateTitles: List<String>,
        format: String? = null,
        allowMissing: Boolean = true,
    ): Boolean {
        fun collect(items: List<String>): MutableMap<String, MutableSet<String>> {
            val out = LinkedHashMap<String, MutableSet<String>>()
            for (t in items) {
                if (t.isBlank()) continue
                for ((k, vs) in markerValues(t)) {
                    out.getOrPut(k) { LinkedHashSet() }.addAll(vs)
                }
            }
            return out
        }

        val targets = targetTitles.filter { it.isNotBlank() }
        if (targets.isEmpty()) return false
        val found = collect(candidateTitles)
        val formatMarker = when (format?.lowercase()) {
            "movie" -> "movie"
            "ova" -> "ova"
            "ona" -> "ona"
            "special" -> "special"
            else -> null
        }

        fun conflictsFor(target: String): Boolean {
            val expected = collect(listOf(target))
            if (formatMarker != null) expected["format"] = mutableSetOf(formatMarker)

            val expectedExplicit = EXPLICIT_MARKERS.flatMap { expected[it].orEmpty() }.toSet()
            val candidateExplicit = EXPLICIT_MARKERS.flatMap { found[it].orEmpty() }.toSet()
            val expectedPartCour = (expected["part"].orEmpty() + expected["cour"].orEmpty()).toSet()
            val candidatePartCour = (found["part"].orEmpty() + found["cour"].orEmpty()).toSet()
            val partCourMatch = expectedPartCour.any { it in candidatePartCour }
            val expectedNum = expected["numbered"]
            val candidateNum = found["numbered"]
            val candNumMatchesExpected = candidateNum?.any { it in expectedExplicit } == true
            val expNumMatchesCandidate = expectedNum?.any { it in candidateExplicit } == true

            for (marker in listOf("season", "part", "stage", "cour", "numbered", "final", "format")) {
                val expVals = expected[marker]
                val candVals = found[marker] ?: when (marker) {
                    "part" -> found["cour"]
                    "cour" -> found["part"]
                    else -> null
                }
                if ((marker == "part" || marker == "cour") && partCourMatch) continue
                if (marker in EXPLICIT_MARKERS && candVals == null && expVals != null &&
                    candidateNum != null && expVals.any { it in candidateNum }
                ) continue
                if (marker in EXPLICIT_MARKERS && expVals == null && candVals != null &&
                    expectedNum != null && candVals.any { it in expectedNum }
                ) continue
                if (marker == "numbered" && expVals == null && candVals != null && candNumMatchesExpected) continue
                if (marker == "numbered" && expVals != null && candVals == null && expNumMatchesCandidate) continue
                if (expVals != null && candVals == null && marker == "format") continue
                if (expVals != null && candVals != null && expVals.none { it in candVals }) return true
                if (expVals != null && candVals == null && !allowMissing && marker != "format") return true
                if (expVals == null && candVals != null) return true
            }
            return false
        }

        return targets.all(::conflictsFor)
    }

    fun titleIdentityScore(titles: List<String>, candidates: List<String>): Double {
        val targetTitles = titles.filter { it.isNotBlank() }
        val candidateTitles = candidates.filter { it.isNotBlank() }
        var best = 0.0

        for (title in targetTitles) {
            val targetMarkers = markerValues(title)
            val queryWords = titleWords(title)
            for (candidate in candidateTitles) {
                val candidateWords = titleWords(candidate)
                val coreTitle = queryWords.joinToString(" ").ifEmpty { title }
                val coreCandidate = candidateWords.joinToString(" ").ifEmpty { candidate }
                val lexical = unicodeDice(coreTitle, coreCandidate)
                if ((queryWords.isEmpty() || candidateWords.isEmpty()) && lexical < 0.86) continue

                val candidateMarkers = markerValues(candidate)
                val targetNum = targetMarkers["numbered"]
                val candidateNum = candidateMarkers["numbered"]
                val targetExplicit = EXPLICIT_MARKERS.flatMap { targetMarkers[it].orEmpty() }.toSet()
                val candidateExplicit = EXPLICIT_MARKERS.flatMap { candidateMarkers[it].orEmpty() }.toSet()
                val numMatchesCand = targetNum?.any { it in candidateExplicit } == true
                val numMatchesTarget = candidateNum?.any { it in targetExplicit } == true

                var conflict = false
                var penalty = 0.0
                for ((marker, qVals) in targetMarkers) {
                    val cVals = candidateMarkers[marker] ?: when (marker) {
                        "part" -> candidateMarkers["cour"]
                        "cour" -> candidateMarkers["part"]
                        else -> null
                    }
                    if (marker in EXPLICIT_MARKERS && cVals == null && candidateNum != null &&
                        qVals.any { it in candidateNum }
                    ) continue
                    if (marker == "numbered" && cVals == null && numMatchesCand) continue
                    if (cVals != null && qVals.none { it in cVals }) {
                        conflict = true
                        break
                    }
                    if (cVals == null && !(marker == "season" && candidateMarkers.containsKey("final"))) {
                        penalty += if (marker in EXPLICIT_MARKERS) 0.22 else 0.16
                    }
                }
                if (conflict) continue

                for (marker in candidateMarkers.keys) {
                    if (marker in EXPLICIT_MARKERS && !targetMarkers.containsKey(marker) &&
                        targetNum != null && candidateMarkers[marker].orEmpty().any { it in targetNum }
                    ) continue
                    if (marker == "numbered" && !targetMarkers.containsKey(marker) && numMatchesTarget) continue
                    if (!targetMarkers.containsKey(marker)) {
                        penalty += if (marker in EXPLICIT_MARKERS) 0.18 else 0.12
                    }
                }
                penalty = penalty.coerceAtMost(0.48)

                val shared = queryWords.count { it in candidateWords }
                val coverage = if (queryWords.isNotEmpty() && candidateWords.isNotEmpty()) {
                    minOf(shared.toDouble() / queryWords.size, shared.toDouble() / candidateWords.size)
                } else {
                    lexical
                }
                if (minOf(queryWords.size, candidateWords.size) < 3) {
                    if (lexical < 0.76) continue
                } else if (coverage < 0.5) {
                    continue
                }

                val score = (lexical * 0.7 + coverage * 0.3 - penalty).coerceAtLeast(0.0)
                if (score > best) best = score
            }
        }
        return best
    }

    fun buildTitleSearchQueries(titles: List<String>, limit: Int = 18): List<String> {
        val queries = LinkedHashMap<String, String>()
        fun add(raw: String?) {
            val q = raw.orEmpty().replace(Regex("\\s+"), " ").trim()
            if (q.length >= 3) queries.putIfAbsent(q.lowercase(), q)
        }
        fun ordinal(n: String): String = when (n) {
            "1" -> "1st"
            "2" -> "2nd"
            "3" -> "3rd"
            else -> "${n}th"
        }

        val unique = titles.map { it.trim() }.filter { it.isNotEmpty() }.distinct().take(12)
        unique.forEach(::add)

        for (title in unique.take(8)) {
            for (re in listOf(
                Regex("\\bseason\\s*$TOKEN_PATTERN\\b", RegexOption.IGNORE_CASE),
                Regex("\\b$TOKEN_PATTERN\\s+season\\b", RegexOption.IGNORE_CASE),
            )) {
                re.findAll(title).forEach { m ->
                    val num = markerNumber(m.groupValues[1]) ?: return@forEach
                    val base = title.replace(m.value, " ").replace(Regex("\\s+"), " ").trim()
                    if (base.isEmpty()) return@forEach
                    add("$base Season $num")
                    add("$base ${ordinal(num)} Season")
                    NUMBER_WORDS[num]?.let {
                        add("$base $it Season")
                        add("$base Season $it")
                    }
                    ROMAN_NUMERALS[num]?.let { add("$base Season $it") }
                }
            }

            Regex("\\bpart\\s*$TOKEN_PATTERN\\b", RegexOption.IGNORE_CASE).findAll(title).forEach { m ->
                val num = markerNumber(m.groupValues[1]) ?: return@forEach
                val base = title.replace(m.value, " ").replace(Regex("\\s+"), " ").trim()
                if (base.isEmpty()) return@forEach
                add("$base Part $num")
                add("$base ${ordinal(num)} Part")
                NUMBER_WORDS[num]?.let {
                    add("$base $it Part")
                    add("$base $it Cour")
                }
                add("$base ${ordinal(num)} Cour")
                add("$base Cour $num")
                ROMAN_NUMERALS[num]?.let { add("$base Part $it") }
            }
        }

        for (title in unique.take(4)) {
            add(title.replace(NON_ALNUM_UNICODE_RE, " "))
            val words = title.split(Regex("\\s+")).filter { it.isNotEmpty() }
            if (words.size > 4) add(words.take(4).joinToString(" "))
            if (words.size > 3) add(words.take(3).joinToString(" "))
            title.split(Regex("[:\u2013\u2014|]")).map { it.trim() }.filter { it.length >= 4 }.forEach(::add)
            val broad = title
                .replace(Regex("\\b(?:season|part|cour|stage|chapter|episode)\\s*(?:\\d+|one|two|three|four|five|final)?\\b", RegexOption.IGNORE_CASE), " ")
                .replace(Regex("\\b\\d+(?:st|nd|rd|th)\\b", RegexOption.IGNORE_CASE), " ")
                .replace(Regex("\\bthe\\s+final\\s+chapters?\\b", RegexOption.IGNORE_CASE), " ")
                .replace(Regex("\\s+"), " ")
                .trim()
            add(broad)
        }

        return queries.values.take(limit)
    }

    fun titleOrdinal(value: String?): Int {
        val m = Regex(
            "\\b(?:part|special|chapter)\\s*(\\d+|one|two|three|four|five|six|seven|eight|nine|ten)\\b",
            RegexOption.IGNORE_CASE,
        ).find(value.orEmpty()) ?: return 0
        val token = m.groupValues[1].lowercase()
        return token.toIntOrNull() ?: ORDINAL_VALUES[token]?.toIntOrNull() ?: 0
    }

    /**
     * Aligns multi-part / sequel episode numbering against [expectedCount] and
     * an optional [prequelOffset] (e.g. AniList Season 2 ep 1 -> upstream ep 13).
     * Returns the matched episode paired with its target logical episode number.
     */
    fun <T> alignEpisode(
        episodes: List<T>,
        targetEpisode: Int,
        titles: List<String>,
        expectedCount: Int? = null,
        prequelOffset: Int = 0,
        numberOf: (T) -> Int,
        titleOf: (T) -> String?,
    ): T? {
        if (episodes.isEmpty()) return null
        val sorted = episodes.sortedBy(numberOf)

        // 1. Check multi-part ordinal alignment ("Part 2", "Chapter 3", etc.)
        if (expectedCount != null && expectedCount > 0 && sorted.size > expectedCount) {
            val targetOrd = titles.maxOfOrNull { titleOrdinal(it) } ?: 0
            if (targetOrd >= 2) {
                val startIdx = sorted.indexOfFirst { titleOrdinal(titleOf(it)) == targetOrd }
                if (startIdx >= 0 && sorted.size - startIdx >= expectedCount) {
                    val sliced = sorted.subList(startIdx, startIdx + expectedCount)
                    val idx = targetEpisode - 1
                    if (idx in sliced.indices) return sliced[idx]
                }
            }
        }

        // 2. Choose local vs prequel-offset numbering when offset is known.
        if (expectedCount != null && expectedCount > 0 && prequelOffset > 0) {
            val localHits = sorted.count { numberOf(it) in 1..expectedCount }
            val shiftedHits = sorted.count { numberOf(it) in (prequelOffset + 1)..(prequelOffset + expectedCount) }
            if (shiftedHits > localHits) {
                val wanted = targetEpisode + prequelOffset
                sorted.firstOrNull { numberOf(it) == wanted }?.let { return it }
            }
        }

        // 3. Direct match, then offset fallback if direct match is absent.
        sorted.firstOrNull { numberOf(it) == targetEpisode }?.let { return it }
        if (prequelOffset > 0) {
            sorted.firstOrNull { numberOf(it) == targetEpisode + prequelOffset }?.let { return it }
        }
        return null
    }
}
