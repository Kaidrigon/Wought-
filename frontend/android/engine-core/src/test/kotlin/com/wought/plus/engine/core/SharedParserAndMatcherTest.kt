package com.wought.plus.engine.core

import com.wought.plus.engine.core.SafeJson.arr
import com.wought.plus.engine.core.SafeJson.bool
import com.wought.plus.engine.core.SafeJson.dbl
import com.wought.plus.engine.core.SafeJson.int
import com.wought.plus.engine.core.SafeJson.obj
import com.wought.plus.engine.core.SafeJson.str
import com.wought.plus.engine.core.SafeJson.strList
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class SharedParserAndMatcherTest {

    @Test
    fun safeJsonHandlesPosterArrayNullMissingAndUnexpectedTypes() {
        val raw = """
            {
              "slug": "frieren",
              "poster": [],
              "altPoster": {"sm": "ok.jpg"},
              "year": "2023",
              "badYear": {"nested": true},
              "rating": "8.9",
              "flagStr": "true",
              "flagNum": 1,
              "locales": ["ja-JP", 42, null, {"x": 1}, "en-US"],
              "nullField": null
            }
        """.trimIndent()
        val obj = SafeJson.parseObjectOrNull(raw)
        assertNotNull(obj)
        obj!!

        assertEquals("frieren", obj.str("slug"))
        assertNull(obj.obj("poster"))
        assertNotNull(obj.arr("poster"))
        assertEquals("ok.jpg", obj.obj("altPoster")?.str("sm"))
        assertEquals(2023, obj.int("year"))
        assertNull(obj.int("badYear"))
        assertEquals(8.9, obj.dbl("rating")!!, 0.001)
        assertEquals(true, obj.bool("flagStr"))
        assertEquals(true, obj.bool("flagNum"))
        assertEquals(listOf("ja-JP", "42", "en-US"), obj.strList("locales"))
        assertNull(obj.str("missing"))
        assertNull(obj.str("nullField"))
    }

    @Test
    fun titleMatcherGeneratesQueriesAndDetectsSequelConflicts() {
        val queries = TitleMatcher.buildTitleSearchQueries(
            listOf("Attack on Titan Season 2", "Shingeki no Kyojin Season 2"),
            limit = 16,
        )
        assertTrue(queries.any { it.equals("Attack on Titan Season 2", ignoreCase = true) })
        assertTrue(queries.any { it.contains("2nd Season", ignoreCase = true) })
        assertTrue(queries.any { it.contains("Second Season", ignoreCase = true) })
        assertTrue(queries.any { it.equals("Attack on Titan", ignoreCase = true) })

        // Multiple title aliases: matches English alias cleanly
        val score = TitleMatcher.titleIdentityScore(
            listOf("Frieren: Beyond Journey's End"),
            listOf("Sousou no Frieren", "Frieren Beyond Journeys End"),
        )
        assertTrue("Expected high alias match score, got $score", score >= 0.85)

        // Sequel conflict detection: Season 2 must NOT match Season 1 or Season 3
        assertTrue(
            TitleMatcher.titleMarkersConflict(
                listOf("Jujutsu Kaisen Season 2"),
                listOf("Jujutsu Kaisen Season 3"),
                format = "TV",
            )
        )
        assertFalse(
            TitleMatcher.titleMarkersConflict(
                listOf("Jujutsu Kaisen Part 2"),
                listOf("Jujutsu Kaisen Cour 2"),
                format = "TV",
            )
        )
    }

    @Test
    fun titleMatcherAlignsMultiPartAndPrequelOffsets() {
        data class Ep(val num: Int, val title: String)

        // Prequel offset: Season 2 (12 eps) numbered 13..24 on upstream
        val shifted = (13..24).map { Ep(it, "Episode $it") }
        val matchShifted = TitleMatcher.alignEpisode(
            episodes = shifted,
            targetEpisode = 1,
            titles = listOf("Example Season 2"),
            expectedCount = 12,
            prequelOffset = 12,
            numberOf = { it.num },
            titleOf = { it.title },
        )
        assertEquals(13, matchShifted?.num)

        // Multi-part ordinal alignment: "Part 2" starts at index 2
        val parts = listOf(
            Ep(1, "Part 1"),
            Ep(2, "Part 1 Cont"),
            Ep(3, "Part 2"),
            Ep(4, "Part 2 Finale"),
        )
        val matchPart2 = TitleMatcher.alignEpisode(
            episodes = parts,
            targetEpisode = 1,
            titles = listOf("Example Part 2"),
            expectedCount = 2,
            numberOf = { it.num },
            titleOf = { it.title },
        )
        assertEquals(3, matchPart2?.num)
    }
}
