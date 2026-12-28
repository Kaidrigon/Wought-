package com.wought.plus.engine.core

import com.google.gson.JsonArray
import com.google.gson.JsonElement
import com.google.gson.JsonObject
import com.google.gson.JsonParser

/**
 * Defensive Gson JSON readers that coerce/skip unexpected types instead of
 * failing an entire response (e.g. when an upstream API emits `"poster": []`
 * instead of `{}` or `null`).
 */
object SafeJson {

    fun parseObjectOrNull(raw: String?): JsonObject? {
        if (raw.isNullOrBlank()) return null
        return runCatching {
            val el = JsonParser.parseString(raw.trim())
            if (el.isJsonObject) el.asJsonObject else null
        }.getOrNull()
    }

    fun parseArrayOrNull(raw: String?): JsonArray? {
        if (raw.isNullOrBlank()) return null
        return runCatching {
            val el = JsonParser.parseString(raw.trim())
            if (el.isJsonArray) el.asJsonArray else null
        }.getOrNull()
    }

    fun requireObject(raw: String?, providerId: String, label: String): JsonObject =
        parseObjectOrNull(raw)
            ?: throw EngineException(
                EngineError.create(
                    scope = FailureScope.PROVIDER_REQUEST,
                    code = EngineErrorCode.MALFORMED,
                    message = "$providerId returned malformed JSON object for $label.",
                    providerId = providerId,
                )
            )

    fun asString(el: JsonElement?): String? {
        if (el == null || el.isJsonNull) return null
        if (!el.isJsonPrimitive) return null
        val prim = el.asJsonPrimitive
        return when {
            prim.isString -> prim.asString.trim().takeIf { it.isNotEmpty() }
            prim.isNumber -> prim.asNumber.toString()
            prim.isBoolean -> prim.asBoolean.toString()
            else -> null
        }
    }

    fun asInt(el: JsonElement?): Int? {
        if (el == null || el.isJsonNull || !el.isJsonPrimitive) return null
        val prim = el.asJsonPrimitive
        return when {
            prim.isNumber -> runCatching { prim.asDouble.toInt() }.getOrNull()
            prim.isString -> prim.asString.trim().toDoubleOrNull()?.toInt()
            else -> null
        }
    }

    fun asLong(el: JsonElement?): Long? {
        if (el == null || el.isJsonNull || !el.isJsonPrimitive) return null
        val prim = el.asJsonPrimitive
        return when {
            prim.isNumber -> runCatching { prim.asDouble.toLong() }.getOrNull()
            prim.isString -> prim.asString.trim().toDoubleOrNull()?.toLong()
            else -> null
        }
    }

    fun asDouble(el: JsonElement?): Double? {
        if (el == null || el.isJsonNull || !el.isJsonPrimitive) return null
        val prim = el.asJsonPrimitive
        return when {
            prim.isNumber -> runCatching { prim.asDouble }.getOrNull()?.takeIf { it.isFinite() }
            prim.isString -> prim.asString.trim().toDoubleOrNull()?.takeIf { it.isFinite() }
            else -> null
        }
    }

    fun asBoolean(el: JsonElement?): Boolean? {
        if (el == null || el.isJsonNull || !el.isJsonPrimitive) return null
        val prim = el.asJsonPrimitive
        return when {
            prim.isBoolean -> prim.asBoolean
            prim.isNumber -> prim.asInt != 0
            prim.isString -> when (prim.asString.trim().lowercase()) {
                "true", "1", "yes" -> true
                "false", "0", "no" -> false
                else -> null
            }
            else -> null
        }
    }

    fun asObject(el: JsonElement?): JsonObject? =
        if (el != null && el.isJsonObject) el.asJsonObject else null

    fun asArray(el: JsonElement?): JsonArray? =
        if (el != null && el.isJsonArray) el.asJsonArray else null

    fun asStringList(el: JsonElement?): List<String> {
        val arr = asArray(el) ?: return emptyList()
        return arr.mapNotNull { asString(it) }
    }

    fun asDoubleList(el: JsonElement?): List<Double> {
        val arr = asArray(el) ?: return emptyList()
        return arr.mapNotNull { asDouble(it) }
    }

    fun asObjectList(el: JsonElement?): List<JsonObject> {
        val arr = asArray(el) ?: return emptyList()
        return arr.mapNotNull { asObject(it) }
    }

    fun JsonObject.str(key: String): String? = asString(get(key))
    fun JsonObject.int(key: String): Int? = asInt(get(key))
    fun JsonObject.long(key: String): Long? = asLong(get(key))
    fun JsonObject.dbl(key: String): Double? = asDouble(get(key))
    fun JsonObject.bool(key: String): Boolean? = asBoolean(get(key))
    fun JsonObject.obj(key: String): JsonObject? = asObject(get(key))
    fun JsonObject.arr(key: String): JsonArray? = asArray(get(key))
    fun JsonObject.strList(key: String): List<String> = asStringList(get(key))
    fun JsonObject.dblList(key: String): List<Double> = asDoubleList(get(key))
    fun JsonObject.objList(key: String): List<JsonObject> = asObjectList(get(key))
}
