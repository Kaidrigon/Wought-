package com.wought.plus.engine.player

import okhttp3.Interceptor
import okhttp3.Response

/**
 * Detects disguised MPEG-TS segments served with misleading MIME types
 * (e.g. AniFam returning `Content-Type: image/jpeg` for TS video packets).
 * Verifies MPEG-TS `0x47` sync bytes at 188-byte packet boundaries before
 * rewriting the MIME type to `video/mp2t`.
 */
object MpegTsMimeSniffer {
    const val PACKET_SIZE = 188
    const val SYNC_BYTE: Byte = 0x47

    fun looksLikeMpegTs(bytes: ByteArray, offset: Int = 0, length: Int = bytes.size - offset): Boolean {
        if (length < PACKET_SIZE * 2 + 1) return false
        return bytes[offset] == SYNC_BYTE &&
            bytes[offset + PACKET_SIZE] == SYNC_BYTE &&
            bytes[offset + PACKET_SIZE * 2] == SYNC_BYTE
    }

    fun shouldInspectResponse(contentType: String?, contentRange: String?): Boolean {
        val ct = contentType?.substringBefore(';')?.trim()?.lowercase().orEmpty()
        val misleading = ct.startsWith("image/") || ct == "application/octet-stream" || ct.isEmpty()
        if (!misleading) return false
        // Only inspect full responses or byte-0 Range responses so we never misclassify mid-segment slices.
        if (contentRange.isNullOrBlank()) return true
        return contentRange.trim().lowercase().startsWith("bytes 0-")
    }

    fun createInterceptor(): Interceptor = Interceptor { chain ->
        val response: Response = chain.proceed(chain.request())
        val contentType = response.header("Content-Type")
        val contentRange = response.header("Content-Range")
        if ((response.code == 200 || response.code == 206) && shouldInspectResponse(contentType, contentRange)) {
            val head = runCatching { response.peekBody(1024L).bytes() }.getOrNull()
            if (head != null && looksLikeMpegTs(head)) {
                return@Interceptor response.newBuilder()
                    .header("Content-Type", "video/mp2t")
                    .build()
            }
        }
        response
    }
}
