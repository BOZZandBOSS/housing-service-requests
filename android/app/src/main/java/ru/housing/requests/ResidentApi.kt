package ru.housing.requests

import java.io.IOException
import java.net.HttpCookie
import java.net.HttpURLConnection
import java.net.URL
import org.json.JSONObject

class Session(val cookie: String, val csrf: String, val login: String?, val seconds: Long)

class ApiError(val messageId: Int) : IOException()

object ResidentApi {
    private const val SERVER = "http://localhost:8000/api"
    private val token = Regex("[A-Za-z0-9_-]{43}")

    fun checkConnection() {
        val data = request("health").first
        if (data.optString("service") != "housing-service-requests" ||
            data.optString("status") != "ok"
        ) throw ApiError(R.string.unexpected)
    }

    fun session(cookie: String?): Session {
        val (data, current) = request("session", cookie)
        return readSession(data, current ?: cookie)
    }

    fun login(guest: Session, login: String, password: String): Session {
        val body = JSONObject().put("login", login).put("password", password)
        val (data, cookie) = request("login", guest.cookie, guest.csrf, body)
        val account = readSession(data, cookie)
        if (account.login == null || account.cookie == guest.cookie) {
            throw ApiError(R.string.unexpected)
        }
        return account
    }

    fun logout(account: Session) {
        request("logout", account.cookie, account.csrf)
    }

    fun requests(cookie: String): List<RequestSummary> =
        request("resident/requests", cookie).first.requestList()

    fun detail(cookie: String, id: Int): RequestDetail {
        val detail = request("resident/requests/$id", cookie).first.requestDetail()
        if (detail.summary.id != id) throw ApiError(R.string.unexpected)
        return detail
    }

    fun createDraft(account: Session, location: String, description: String): RequestDetail {
        val body = JSONObject().put("location", location).put("description", description)
        return request("resident/requests", account.cookie, account.csrf, body, "POST")
            .first.requestDetail()
    }

    fun updateDraft(account: Session, id: Int, location: String, description: String): RequestDetail {
        val body = JSONObject().put("location", location).put("description", description)
        val detail = request("resident/requests/$id", account.cookie, account.csrf, body, "PUT")
            .first.requestDetail()
        if (detail.summary.id != id) throw ApiError(R.string.unexpected)
        return detail
    }

    private fun readSession(data: JSONObject, cookie: String?): Session {
        val csrf = data.getString("csrf_token")
        if (cookie == null || !token.matches(cookie) || !token.matches(csrf) || !data.has("user")) {
            throw ApiError(R.string.unexpected)
        }
        val user = if (data.isNull("user")) null else data.getJSONObject("user")
        if (user != null && user.getString("role") != "resident") {
            throw ApiError(R.string.wrong_role)
        }
        val seconds = data.getLong("expires_in")
        if (seconds <= 0) throw ApiError(R.string.expired)
        return Session(cookie, csrf, user?.getString("login"), seconds)
    }

    private fun request(
        path: String,
        cookie: String? = null,
        csrf: String? = null,
        body: JSONObject? = null,
        method: String? = null,
    ): Pair<JSONObject, String?> {
        val connection = URL("$SERVER/$path").openConnection() as HttpURLConnection
        try {
            connection.connectTimeout = 3000
            connection.readTimeout = 5000
            connection.instanceFollowRedirects = false
            connection.useCaches = false
            connection.setRequestProperty("Accept", "application/json")
            if (cookie != null) connection.setRequestProperty("Cookie", "session=$cookie")
            if (csrf != null) {
                connection.requestMethod = method ?: "POST"
                connection.setRequestProperty("X-CSRF-Token", csrf)
                connection.setRequestProperty("Origin", "http://localhost:8000")
            }

            if (body != null) {
                val bytes = body.toString().toByteArray()
                connection.doOutput = true
                connection.setRequestProperty("Content-Type", "application/json")
                connection.setFixedLengthStreamingMode(bytes.size)
                connection.outputStream.use { it.write(bytes) }
            }
            val status = connection.responseCode
            if (path == "logout" && (status == 204 || status == 401)) {
                return JSONObject() to null
            }
            if (status == 401 && path == "login") throw ApiError(R.string.invalid_credentials)
            if (status == 401) throw ApiError(R.string.expired)
            if (status == 422) throw ApiError(R.string.validation_failed)
            if (status == 404 && path.startsWith("resident/requests/")) {
                throw ApiError(R.string.request_missing)
            }
            if (status == 403) {
                if (path.startsWith("resident/")) throw ApiError(R.string.wrong_role)
                val code = connection.errorStream?.bufferedReader()?.use {
                    JSONObject(it.readText()).optJSONObject("detail")?.optString("code")
                }
                if (path == "session" || code == "resident_required") {
                    throw ApiError(R.string.wrong_role)
                }
                throw ApiError(R.string.expired)
            }
            if (status >= 500) throw ApiError(R.string.server_error)
            if (status != 200 || path == "logout") throw ApiError(R.string.unexpected)
            val data = JSONObject(connection.inputStream.bufferedReader().use { it.readText() })
            val updated = connection.getHeaderField("Set-Cookie")?.let { header ->
                val session = try {
                    HttpCookie.parse(header).singleOrNull()
                } catch (_: IllegalArgumentException) {
                    null
                }
                if (session == null || session.name != "session" || session.secure) {
                    throw ApiError(R.string.unexpected)
                }
                session.value
            }
            return data to updated
        } finally {
            connection.disconnect()
        }
    }
}
