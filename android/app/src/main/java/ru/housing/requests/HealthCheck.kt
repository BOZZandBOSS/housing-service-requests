package ru.housing.requests

import java.io.IOException
import java.net.HttpURLConnection
import java.net.URL
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import org.json.JSONException
import org.json.JSONObject

enum class ConnectionState {
    Checking, Connected, Offline, UnexpectedResponse
}

suspend fun checkConnection(): ConnectionState = withContext(Dispatchers.IO) {
    val connection = URL("http://localhost:8000/api/health").openConnection() as HttpURLConnection
    try {
        connection.connectTimeout = 3000
        connection.readTimeout = 3000
        connection.instanceFollowRedirects = false
        connection.useCaches = false
        if (connection.responseCode != HttpURLConnection.HTTP_OK) {
            return@withContext ConnectionState.UnexpectedResponse
        }

        val response = JSONObject(connection.inputStream.bufferedReader().use { it.readText() })
        if (response.optString("service") == "housing-service-requests" &&
            response.optString("status") == "ok"
        ) {
            ConnectionState.Connected
        } else {
            ConnectionState.UnexpectedResponse
        }
    } catch (_: IOException) {
        ConnectionState.Offline
    } catch (_: JSONException) {
        ConnectionState.UnexpectedResponse
    } finally {
        connection.disconnect()
    }
}
