package com.somoseca.app

import android.Manifest
import android.annotation.SuppressLint
import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.content.pm.ServiceInfo
import android.location.Location
import android.location.LocationListener
import android.location.LocationManager
import android.os.Build
import android.os.Handler
import android.os.IBinder
import android.os.Looper
import android.webkit.CookieManager
import androidx.core.app.NotificationCompat
import androidx.core.app.ServiceCompat
import androidx.core.content.ContextCompat
import org.json.JSONObject
import java.net.HttpURLConnection
import java.net.URL
import kotlin.concurrent.thread

/**
 * Plantão em andamento: liga ou desliga o envio da localização conforme /api/v1/my/today.
 * Chamado quando o app abre, a cada página do cuidador e depois de cada check-in ou check-out.
 */
object Shift {
    fun refresh(context: Context) {
        val app = context.applicationContext
        Api.call("GET", "/api/v1/my/today") { status, json ->
            when {
                status == 401 -> stop(app)
                status != 200 -> Unit                         // sem conexão: deixa como está
                json?.optJSONObject("current")?.optString("status") == "in_progress" -> start(app)
                else -> stop(app)
            }
        }
    }

    fun start(context: Context) {
        val fine = ContextCompat.checkSelfPermission(context, Manifest.permission.ACCESS_FINE_LOCATION)
        val coarse = ContextCompat.checkSelfPermission(context, Manifest.permission.ACCESS_COARSE_LOCATION)
        if (fine != PackageManager.PERMISSION_GRANTED && coarse != PackageManager.PERMISSION_GRANTED) return
        try {
            ContextCompat.startForegroundService(context, Intent(context, ShiftService::class.java))
        } catch (_: Exception) {
            // Android 12+ recusa iniciar com o app em segundo plano; na próxima abertura do app tenta de novo.
        }
    }

    fun stop(context: Context) {
        context.stopService(Intent(context, ShiftService::class.java))
    }
}

/** Chamadas à API com o cookie da WebView (a sessão de quem está logado). JSON e sem Origin, como o site aceita. */
object Api {
    private val main = Handler(Looper.getMainLooper())

    fun call(method: String, path: String, body: JSONObject? = null, done: (Int, JSONObject?) -> Unit) {
        val url = App.url(path)
        val cookie = CookieManager.getInstance().getCookie(url)
        thread {
            var status = 0
            var json: JSONObject? = null
            try {
                val c = URL(url).openConnection() as HttpURLConnection
                c.requestMethod = method
                c.connectTimeout = 15000; c.readTimeout = 20000
                c.instanceFollowRedirects = false
                c.setRequestProperty("User-Agent", App.agent)
                c.setRequestProperty("Accept", "application/json")
                if (cookie != null) c.setRequestProperty("Cookie", cookie)
                if (body != null) {
                    c.doOutput = true
                    c.setRequestProperty("Content-Type", "application/json")
                    c.outputStream.use { it.write(body.toString().toByteArray()) }
                }
                status = c.responseCode
                val stream = if (status < 400) c.inputStream else c.errorStream
                json = stream?.bufferedReader()?.use { it.readText() }?.let { runCatching { JSONObject(it) }.getOrNull() }
                c.disconnect()
            } catch (_: Exception) { }
            main.post { done(status, json) }
        }
    }
}

/**
 * Serviço em primeiro plano do tipo "location": enquanto o plantão está em andamento, manda a posição a cada
 * 5 minutos ou 300 m, com a notificação "Plantão em andamento" visível. Não pede localização em segundo plano
 * (ACCESS_BACKGROUND_LOCATION): o serviço começa com o app aberto, no check-in.
 */
class ShiftService : Service(), LocationListener {
    private lateinit var locations: LocationManager
    private var lastSent: Location? = null
    private var lastSentAt = 0L
    private var lastChecked = 0L

    override fun onBind(intent: Intent?): IBinder? = null

    @SuppressLint("MissingPermission")
    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        val notification = buildNotification()
        val type = if (Build.VERSION.SDK_INT >= 29) ServiceInfo.FOREGROUND_SERVICE_TYPE_LOCATION else 0
        try {
            ServiceCompat.startForeground(this, 1, notification, type)
        } catch (_: Exception) {
            stopSelf(); return START_NOT_STICKY
        }
        locations = getSystemService(LOCATION_SERVICE) as LocationManager
        lastChecked = System.currentTimeMillis()
        for (provider in listOf(LocationManager.GPS_PROVIDER, LocationManager.NETWORK_PROVIDER)) {
            if (locations.isProviderEnabled(provider)) {
                try { locations.requestLocationUpdates(provider, 60_000L, 100f, this, Looper.getMainLooper()) } catch (_: Exception) { }
            }
        }
        return START_NOT_STICKY
    }

    override fun onLocationChanged(here: Location) {
        if (!here.hasAccuracy() || here.accuracy > 1000) return
        val now = System.currentTimeMillis()
        if (now - lastChecked > 20 * 60_000) { lastChecked = now; Shift.refresh(this) }   // check-out pelo WhatsApp
        val moved = lastSent?.let { here.distanceTo(it) > 300 } ?: true
        if (!moved && now - lastSentAt < 5 * 60_000) return
        lastSent = here; lastSentAt = now
        val body = JSONObject().put("lat", here.latitude).put("lng", here.longitude).put("accuracy", here.accuracy.toInt())
            .put("shift", true)   // só vale com plantão em andamento e não liga o compartilhamento do Perfil
        Api.call("POST", "/api/v1/my/location", body) { status, _ -> if (status == 401 || status == 403) stopSelf() }
    }

    override fun onDestroy() {
        if (::locations.isInitialized) locations.removeUpdates(this)
        super.onDestroy()
    }

    private fun buildNotification(): Notification {
        val manager = getSystemService(NotificationManager::class.java)
        if (Build.VERSION.SDK_INT >= 26) {
            manager.createNotificationChannel(
                NotificationChannel("plantao", getString(R.string.channel_shift), NotificationManager.IMPORTANCE_LOW))
        }
        val open = PendingIntent.getActivity(this, 0, Intent(this, MainActivity::class.java)
            .addFlags(Intent.FLAG_ACTIVITY_SINGLE_TOP), PendingIntent.FLAG_IMMUTABLE)
        return NotificationCompat.Builder(this, "plantao")
            .setSmallIcon(R.drawable.ic_notification)
            .setContentTitle(getString(R.string.shift_title))
            .setContentText(getString(R.string.shift_text))
            .setOngoing(true)
            .setForegroundServiceBehavior(NotificationCompat.FOREGROUND_SERVICE_IMMEDIATE)   // sem os 10 s de espera do Android 12+
            .setContentIntent(open)
            .build()
    }
}
