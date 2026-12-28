package com.wought.plus.engine.core

import java.net.Inet4Address
import java.net.Inet6Address
import java.net.InetAddress
import java.net.URI

typealias DnsResolver = (String) -> List<InetAddress>

/**
 * Strict URL and redirect destination validator protecting native HTTP calls
 * against unsafe schemes, embedded credentials, loopback/LAN/metadata targets,
 * and cross-host domain escapes.
 */
object UrlSecurityPolicy {

    val defaultDnsResolver: DnsResolver = { host ->
        InetAddress.getAllByName(host).toList()
    }

    fun isPublicRoutableAddress(addr: InetAddress): Boolean {
        val target: InetAddress = when {
            addr is Inet6Address && addr.address.size == 16 &&
                addr.address.sliceArray(0..9).all { it == 0.toByte() } &&
                addr.address[10] == 0xFF.toByte() && addr.address[11] == 0xFF.toByte() -> {
                InetAddress.getByAddress(addr.address.sliceArray(12..15))
            }
            else -> addr
        }
        if (target.isAnyLocalAddress ||
            target.isLoopbackAddress ||
            target.isLinkLocalAddress ||
            target.isSiteLocalAddress ||
            target.isMulticastAddress
        ) {
            return false
        }
        if (target is Inet4Address) {
            val b = target.address.map { it.toInt() and 0xFF }
            // 0.0.0.0/8, 100.64.0.0/10 (CGNAT), 169.254.0.0/16 (link-local/metadata), 240.0.0.0/4
            if (b[0] == 0) return false
            if (b[0] == 100 && b[1] in 64..127) return false
            if (b[0] == 169 && b[1] == 254) return false
            if (b[0] >= 240) return false
        }
        return true
    }

    fun isLikelyIpLiteral(host: String): Boolean {
        val cleaned = host.trim().removePrefix("[").removeSuffix("]").lowercase()
        if (cleaned.isEmpty()) return true
        if (cleaned.contains(':')) return true
        if (Regex("""^\d+(?:\.\d+){0,3}$""").matches(cleaned)) return true
        if (Regex("""^0x[0-9a-f]+$""").matches(cleaned)) return true
        return false
    }

    fun validateUrl(
        rawUrl: String,
        allowedHosts: Set<String>? = null,
        requireHttps: Boolean = true,
        allowPrivateHosts: Boolean = false,
        checkDns: Boolean = true,
        dnsResolver: DnsResolver = defaultDnsResolver,
        providerId: String? = null,
    ): URI {
        if (rawUrl.isBlank() || rawUrl.length > 4096 ||
            rawUrl.any { it == '\r' || it == '\n' || it == '\u0000' }
        ) {
            throw EngineException(
                EngineError.create(
                    scope = FailureScope.PROVIDER_REQUEST,
                    code = EngineErrorCode.INVALID_URL,
                    message = "Malformed or unsafe URL.",
                    providerId = providerId,
                )
            )
        }

        val uri = try {
            URI(rawUrl.trim())
        } catch (ex: Exception) {
            throw EngineException(
                EngineError.create(
                    scope = FailureScope.PROVIDER_REQUEST,
                    code = EngineErrorCode.INVALID_URL,
                    message = "URL could not be parsed.",
                    providerId = providerId,
                ),
                ex,
            )
        }

        val scheme = uri.scheme?.lowercase() ?: ""
        val schemeOk = if (requireHttps) scheme == "https" else (scheme == "https" || scheme == "http")
        if (!schemeOk) {
            throw EngineException(
                EngineError.create(
                    scope = FailureScope.PROVIDER_REQUEST,
                    code = EngineErrorCode.INVALID_URL,
                    message = "Disallowed URL scheme '$scheme'.",
                    providerId = providerId,
                )
            )
        }

        if (!uri.rawUserInfo.isNullOrEmpty()) {
            throw EngineException(
                EngineError.create(
                    scope = FailureScope.PROVIDER_REQUEST,
                    code = EngineErrorCode.INVALID_URL,
                    message = "Embedded credentials in URLs are forbidden.",
                    providerId = providerId,
                )
            )
        }

        val host = uri.host?.trim()?.lowercase()?.trimEnd('.') ?: ""
        if (host.isEmpty()) {
            throw EngineException(
                EngineError.create(
                    scope = FailureScope.PROVIDER_REQUEST,
                    code = EngineErrorCode.INVALID_URL,
                    message = "URL is missing a hostname.",
                    providerId = providerId,
                )
            )
        }

        if (!allowPrivateHosts) {
            if (host == "localhost" || host.endsWith(".localhost") || host.endsWith(".local")) {
                throw EngineException(
                    EngineError.create(
                        scope = FailureScope.PROVIDER_REQUEST,
                        code = EngineErrorCode.REDIRECT_BLOCKED,
                        message = "Local hostnames are forbidden.",
                        providerId = providerId,
                    )
                )
            }
            if (isLikelyIpLiteral(host)) {
                throw EngineException(
                    EngineError.create(
                        scope = FailureScope.PROVIDER_REQUEST,
                        code = EngineErrorCode.REDIRECT_BLOCKED,
                        message = "IP-literal destinations are forbidden.",
                        providerId = providerId,
                    )
                )
            }
        }

        if (allowedHosts != null && allowedHosts.isNotEmpty()) {
            val allowed = allowedHosts.any { pattern ->
                val norm = pattern.trim().lowercase().trimEnd('.')
                host == norm || host.endsWith(".$norm")
            }
            if (!allowed) {
                throw EngineException(
                    EngineError.create(
                        scope = FailureScope.PROVIDER_REQUEST,
                        code = EngineErrorCode.REDIRECT_BLOCKED,
                        message = "Destination host '$host' is not in provider allowlist.",
                        providerId = providerId,
                    )
                )
            }
        }

        if (checkDns && !allowPrivateHosts) {
            val resolved = try {
                dnsResolver(host)
            } catch (ex: Exception) {
                throw EngineException(
                    EngineError.create(
                        scope = FailureScope.PROVIDER_REQUEST,
                        code = EngineErrorCode.NETWORK,
                        message = "Failed to resolve host '$host'.",
                        providerId = providerId,
                    ),
                    ex,
                )
            }
            if (resolved.isEmpty() || resolved.any { !isPublicRoutableAddress(it) }) {
                throw EngineException(
                    EngineError.create(
                        scope = FailureScope.PROVIDER_REQUEST,
                        code = EngineErrorCode.REDIRECT_BLOCKED,
                        message = "Host '$host' resolved to a non-public address.",
                        providerId = providerId,
                    )
                )
            }
        }

        return uri
    }

    fun isSameHost(a: URI, b: URI): Boolean =
        a.host.equals(b.host, ignoreCase = true) && a.port == b.port && a.scheme.equals(b.scheme, ignoreCase = true)

    fun sensitiveHeaderNames(): Set<String> =
        setOf("authorization", "cookie", "proxy-authorization")
}
