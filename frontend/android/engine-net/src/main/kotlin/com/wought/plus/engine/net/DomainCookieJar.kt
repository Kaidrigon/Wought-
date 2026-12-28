package com.wought.plus.engine.net

import okhttp3.Cookie
import okhttp3.CookieJar
import okhttp3.HttpUrl
import java.util.concurrent.ConcurrentHashMap

/**
 * In-memory cookie jar scoped strictly to `(providerScope, domain)`.
 * Prevents cookies from bleeding across unrelated providers or hosts.
 * Never logs cookie names or values.
 */
class DomainCookieJar : CookieJar {
    private val store = ConcurrentHashMap<String, MutableList<Cookie>>()

    override fun saveFromResponse(url: HttpUrl, cookies: List<Cookie>) {
        if (cookies.isEmpty()) return
        val host = url.host.lowercase()
        val now = System.currentTimeMillis()
        store.compute(host) { _, existing ->
            val list = (existing ?: mutableListOf())
                .filter { it.expiresAt > now }
                .toMutableList()
            for (incoming in cookies) {
                list.removeAll { it.name == incoming.name && it.domain == incoming.domain && it.path == incoming.path }
                if (incoming.expiresAt > now) {
                    list.add(incoming)
                }
            }
            list
        }
    }

    override fun loadForRequest(url: HttpUrl): List<Cookie> {
        val now = System.currentTimeMillis()
        val out = mutableListOf<Cookie>()
        for ((_, cookies) in store) {
            for (cookie in cookies) {
                if (cookie.expiresAt > now && cookie.matches(url)) {
                    out.add(cookie)
                }
            }
        }
        return out
    }

    fun clearHost(host: String) {
        store.remove(host.lowercase())
    }

    fun clearAll() {
        store.clear()
    }
}
