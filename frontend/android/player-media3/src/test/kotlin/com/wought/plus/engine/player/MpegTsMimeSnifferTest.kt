package com.wought.plus.engine.player

import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class MpegTsMimeSnifferTest {

    @Test
    fun detectsDisguisedMpegTsPackets() {
        val ts = ByteArray(188 * 3 + 1)
        ts[0] = 0x47
        ts[188] = 0x47
        ts[376] = 0x47
        assertTrue(MpegTsMimeSniffer.looksLikeMpegTs(ts))
        assertTrue(MpegTsMimeSniffer.shouldInspectResponse("image/jpeg", null))
        assertTrue(MpegTsMimeSniffer.shouldInspectResponse("image/jpeg", "bytes 0-1023/43616"))
    }

    @Test
    fun rejectsRealJpegAndMidSegmentRanges() {
        val jpeg = ByteArray(512) { idx -> if (idx == 0) 0xFF.toByte() else 0x00 }
        assertFalse(MpegTsMimeSniffer.looksLikeMpegTs(jpeg))
        assertFalse(MpegTsMimeSniffer.shouldInspectResponse("image/jpeg", "bytes 188-563/43616"))
        assertFalse(MpegTsMimeSniffer.shouldInspectResponse("video/mp2t", null))
    }
}
