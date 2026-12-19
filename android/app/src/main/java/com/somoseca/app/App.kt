package com.somoseca.app

import android.net.Uri

/** Para onde o app aponta e como se apresenta ao site (homecare/nativo.py procura EcaApp-Android). */
object App {
    val base: Uri = Uri.parse(BuildConfig.BASE_URL)
    val agent: String get() = "EcaApp-Android/${BuildConfig.VERSION_NAME}"

    fun url(path: String): String = base.buildUpon().build().toString().trimEnd('/') + path

    private fun bare(host: String?) = host?.removePrefix("www.")

    /** O site é o mesmo com ou sem "www.". */
    fun isOurs(uri: Uri): Boolean = (uri.scheme == "https" || uri.scheme == "http") && bare(uri.host) == bare(base.host)
}
