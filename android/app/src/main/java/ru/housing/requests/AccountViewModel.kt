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
    data class Cabinet(val login: String, val requests: List<RequestSummary>) : Screen
    data class Detail(val login: String, val request: RequestDetail) : Screen
    data class DraftForm(
        val login: String,
        val draftId: Int? = null,
        val initialLocation: String = "",
        val initialDescription: String = "",
        val error: Int? = null,
    ) : Screen
    data class Failure(val message: Int, val requestId: Int?) : Screen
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
        if (signedIn) {
            val current = screen
            if (current is Screen.DraftForm) return
            val id = when (current) {
                is Screen.Detail -> current.request.summary.id
                is Screen.Failure -> current.requestId
                else -> null
            }
            openCabinet(id)
        } else if (screen == Screen.Loading) checkConnection()
    }

    fun checkConnection() = runRequest {
        withContext(Dispatchers.IO) { ResidentApi.checkConnection() }
        screen = Screen.Home
    }

    fun openCabinet(requestId: Int? = null) = runRequest(requestId) {
        val saved = cookie ?: session?.cookie
        val current = withContext(Dispatchers.IO) { ResidentApi.session(saved) }
        showSession(current, requestId)
    }

    fun showRequests(requestId: Int? = null) = runRequest(requestId) {
        val current = session ?: throw ApiError(R.string.expired)
        loadRequests(current, requestId)
    }

    fun openCreateDraft() {
        val login = session?.login ?: return
        screen = Screen.DraftForm(login = login)
    }

    fun openEditDraft(detail: RequestDetail) {
        val login = session?.login ?: return
        if (detail.summary.status != RequestStatus.Draft) return
        screen = Screen.DraftForm(
            login = login,
            draftId = detail.summary.id,
            initialLocation = detail.summary.location,
            initialDescription = detail.description,
        )
    }

    fun cancelDraftForm(draftId: Int?) {
        showRequests(draftId)
    }

    fun saveDraft(draftId: Int?, location: String, description: String) = runRequest(draftId) {
        val current = session ?: throw ApiError(R.string.expired)
        val login = current.login ?: throw ApiError(R.string.expired)
        val saved = withContext(Dispatchers.IO) {
            if (draftId == null) {
                ResidentApi.createDraft(current, location.trim(), description.trim())
            } else {
                ResidentApi.updateDraft(current, draftId, location.trim(), description.trim())
            }
        }
        if (session === current) screen = Screen.Detail(login, saved)
    }

    private suspend fun loadRequests(current: Session, requestId: Int?) {
        val login = current.login ?: throw ApiError(R.string.expired)
        val result = withContext(Dispatchers.IO) {
            if (requestId == null) {
                Screen.Cabinet(login, ResidentApi.requests(current.cookie))
            } else {
                Screen.Detail(login, ResidentApi.detail(current.cookie, requestId))
            }
        }
        if (session === current) screen = result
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

    private suspend fun showSession(current: Session, requestId: Int? = null) {
        expiration?.cancel()
        session = current
        if (current.login == null) {
            val expired = signedIn
            cookie = null
            screen = Screen.Login(if (expired) R.string.expired else null)
            return
        }
        cookie = current.cookie
        expiration = viewModelScope.launch {
            delay(current.seconds * 1000)
            clearSession()
            screen = Screen.Login(R.string.expired)
        }
        loadRequests(current, requestId)
    }

    private fun runRequest(requestId: Int? = null, block: suspend () -> Unit) {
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
                    else -> screen = Screen.Failure(error.messageId, requestId)
                }
            } catch (_: IOException) {
                screen = Screen.Failure(R.string.offline, requestId)
            } catch (_: JSONException) {
                screen = Screen.Failure(R.string.unexpected, requestId)
            } finally {
                busy = false
            }
        }
    }
}
