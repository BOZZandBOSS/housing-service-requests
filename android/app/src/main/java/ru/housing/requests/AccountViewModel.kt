package ru.housing.requests

import android.app.Application
import android.content.Context
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.core.content.edit
import androidx.lifecycle.AndroidViewModel
import androidx.lifecycle.viewModelScope
import java.io.IOException
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import org.json.JSONException

sealed interface Screen {
    data object Loading : Screen
    data object Home : Screen
    data class Login(val error: Int? = null) : Screen
    data class Cabinet(val login: String) : Screen
    data class Failure(val message: Int) : Screen
}

class AccountViewModel(app: Application) : AndroidViewModel(app) {
    private val storage = app.getSharedPreferences("auth", Context.MODE_PRIVATE)
    private var cookie = storage.getString("session", null)
        set(value) {
            field = value
            storage.edit { putString("session", value) }
        }
    private var session: Session? = null
    private var expiration: Job? = null
    private var busy = false

    var screen by mutableStateOf<Screen>(Screen.Loading)
        private set
    val signedIn get() = cookie != null

    fun resume() {
        if (busy) return
        if (signedIn) openCabinet() else if (screen == Screen.Loading) checkConnection()
    }

    fun checkConnection() = runRequest {
        withContext(Dispatchers.IO) { ResidentApi.checkConnection() }
        screen = Screen.Home
    }

    fun openCabinet() = runRequest {
        val current = withContext(Dispatchers.IO) { ResidentApi.session(cookie ?: session?.cookie) }
        showSession(current)
    }

    fun login(login: String, password: String) = runRequest {
        val account = withContext(Dispatchers.IO) {
            val guest = session ?: ResidentApi.session(null)
            ResidentApi.login(guest, login, password)
        }
        showSession(account)
    }

    fun logout() {
        if (busy) return
        val saved = cookie ?: return
        val current = session
        // Даже при обрыве связи старый кабинет больше нельзя восстановить на устройстве.
        clearSession()
        runRequest {
            try {
                withContext(Dispatchers.IO) {
                    val account = current ?: ResidentApi.session(saved)
                    if (account.login != null) ResidentApi.logout(account)
                }
                screen = Screen.Login()
            } catch (_: IOException) {
                screen = Screen.Login(R.string.local_logout)
            } catch (_: JSONException) {
                screen = Screen.Login(R.string.local_logout)
            }
        }
    }

    private fun clearSession() {
        expiration?.cancel()
        session = null
        cookie = null
    }

    private fun showSession(current: Session) {
        expiration?.cancel()
        session = current
        if (current.login == null) {
            val expired = signedIn
            cookie = null
            screen = Screen.Login(if (expired) R.string.expired else null)
            return
        }
        cookie = current.cookie
        screen = Screen.Cabinet(current.login)
        expiration = viewModelScope.launch {
            delay(current.seconds * 1000)
            clearSession()
            screen = Screen.Login(R.string.expired)
        }
    }

    private fun runRequest(block: suspend () -> Unit) {
        if (busy) return
        busy = true
        screen = Screen.Loading
        viewModelScope.launch {
            try {
                block()
            } catch (error: ApiError) {
                when (error.messageId) {
                    R.string.invalid_credentials -> screen = Screen.Login(error.messageId)
                    R.string.expired, R.string.wrong_role -> {
                        clearSession()
                        screen = Screen.Login(error.messageId)
                    }
                    else -> screen = Screen.Failure(error.messageId)
                }
            } catch (_: IOException) {
                screen = Screen.Failure(R.string.offline)
            } catch (_: JSONException) {
                screen = Screen.Failure(R.string.unexpected)
            } finally {
                busy = false
            }
        }
    }
}
