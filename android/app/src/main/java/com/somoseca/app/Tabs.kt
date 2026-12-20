package com.somoseca.app

import android.content.Context
import org.json.JSONArray
import org.json.JSONObject

/** Uma aba da barra nativa. path: "/pagina#/secao"; also: outras páginas em que a aba fica marcada. */
data class Tab(val id: String, val title: String, val icon: String, val path: String, val also: List<String> = emptyList()) {
    val page: String get() = path.substringBefore("#/")
    val section: String? get() = if (path.contains("#/")) path.substringAfter("#/") else null
    val drawable: Int get() = ICONS[icon] ?: R.drawable.ic_more

    companion object {
        /** Os nomes que o site pode usar em "android" (tabs_for em homecare/nativo.py). */
        private val ICONS = mapOf(
            "today" to R.drawable.ic_today, "agenda" to R.drawable.ic_agenda, "earnings" to R.drawable.ic_earnings,
            "profile" to R.drawable.ic_profile, "home" to R.drawable.ic_home, "heart" to R.drawable.ic_heart,
            "people" to R.drawable.ic_people, "wallet" to R.drawable.ic_wallet, "key" to R.drawable.ic_key,
            "chat" to R.drawable.ic_chat, "bell" to R.drawable.ic_bell, "more" to R.drawable.ic_more,
        )
        private val PATH = Regex("^/([A-Za-z0-9_-][A-Za-z0-9/_-]*)?(#/[A-Za-z0-9/_-]+)?$")   // só caminhos do próprio site

        fun parse(list: JSONArray?): List<Tab> {
            val out = (0 until minOf(list?.length() ?: 0, 5)).mapNotNull { i ->
                val j = list?.optJSONObject(i) ?: return@mapNotNull null
                val also = j.optJSONArray("also")
                Tab(j.optString("id"), j.optString("title"), j.optString("android"), j.optString("path"),
                    (0 until (also?.length() ?: 0)).map { also!!.optString(it) })
                    .takeIf { it.id.isNotEmpty() && it.title.isNotEmpty() && PATH.matches(it.path) }
            }
            return if (out.distinctBy { it.id }.size == out.size) out else emptyList()
        }
    }
}

/** A última lista que o site mandou (GET /app/abas) e a reserva para quando ele não responde. */
class TabStore(private val context: Context) {
    private val saved = context.getSharedPreferences("abas", Context.MODE_PRIVATE)

    fun last(role: String): List<Tab> {
        val kept = saved.getString(role, null)?.let { runCatching { Tab.parse(JSONArray(it)) }.getOrNull() }.orEmpty()
        return kept.ifEmpty { builtIn(role) }
    }

    /** Pede a lista atual. Só responde se vier uma lista boa, para o mesmo papel. */
    fun fetch(role: String, done: (List<Tab>) -> Unit) = Api.call("GET", "/app/abas") { status, json: JSONObject? ->
        val list = json?.optJSONArray("tabs")
        val tabs = if (status == 200 && json?.optString("role") == role) Tab.parse(list) else emptyList()
        if (tabs.isNotEmpty()) done(tabs)
    }

    fun keep(role: String, tabs: List<Tab>) {
        val list = JSONArray()
        tabs.forEach { t ->
            list.put(JSONObject().put("id", t.id).put("title", t.title).put("android", t.icon).put("path", t.path)
                .put("also", JSONArray(t.also)))
        }
        saved.edit().clear().putString(role, list.toString()).apply()
    }

    fun forget() = saved.edit().clear().apply()   // a lista traz o nome do idoso

    private fun builtIn(role: String): List<Tab> = when (role) {
        "caregiver" -> listOf(
            Tab("hoje", context.getString(R.string.tab_today), "today", "/app#/hoje"),
            Tab("agenda", context.getString(R.string.tab_agenda), "agenda", "/app#/agenda"),
            Tab("extrato", context.getString(R.string.tab_earnings), "earnings", "/app#/extrato"),
            Tab("perfil", context.getString(R.string.tab_profile), "profile", "/app#/perfil", listOf("/conta")),
        )
        "family" -> listOf(
            Tab("hoje", context.getString(R.string.tab_today), "home", "/familia#/hoje"),
            Tab("idoso", context.getString(R.string.tab_profile), "heart", "/familia#/idoso"),
            Tab("equipe", context.getString(R.string.tab_team), "people", "/familia#/equipe"),
            Tab("pagamentos", context.getString(R.string.tab_pay), "wallet", "/familia#/pagamentos"),
        )
        else -> emptyList()
    }
}
