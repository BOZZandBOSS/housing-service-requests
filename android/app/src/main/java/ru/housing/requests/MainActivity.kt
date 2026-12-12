package ru.housing.requests

import android.os.Build
import android.os.Bundle
import androidx.activity.compose.BackHandler
import androidx.activity.viewModels
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.compose.foundation.Image
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.text.KeyboardActions
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.res.painterResource
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.semantics.LiveRegionMode
import androidx.compose.ui.semantics.liveRegion
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.unit.dp

private val colors = lightColorScheme(
    primary = Color(0xFF2458D3),
    background = Color.White,
    onBackground = Color(0xFF182E45),
    onSurfaceVariant = Color(0xFF52657A),
    error = Color(0xFF9D2934),
)

class MainActivity : ComponentActivity() {
    private val account by viewModels<AccountViewModel>()

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        enableEdgeToEdge()
        if (Build.VERSION.SDK_INT >= 33) setRecentsScreenshotEnabled(false)
        setContent {
            MaterialTheme(colorScheme = colors) { HousingApp(account) }
        }
    }

    override fun onResume() {
        super.onResume()
        account.resume()
    }
}

@Composable
private fun HousingApp(account: AccountViewModel) {
    val screen = account.screen
    val fromDetail = screen is Screen.Detail || (screen is Screen.Failure && screen.requestId != null)
    BackHandler(fromDetail || screen is Screen.Login || screen is Screen.Cabinet || screen is Screen.DraftForm) {
        when (screen) {
            is Screen.DraftForm -> account.cancelDraftForm(screen.draftId)
            else -> if (fromDetail) account.showRequests() else account.checkConnection()
        }
    }
    if (screen is Screen.Cabinet || screen is Screen.Detail || screen is Screen.DraftForm) {
        RequestsScreen(screen, account)
        return
    }
    Scaffold { padding ->
        Column(
            modifier = Modifier.padding(padding).fillMaxSize().imePadding()
                .verticalScroll(rememberScrollState()).padding(24.dp),
            horizontalAlignment = Alignment.CenterHorizontally,
        ) {
            Row(
                modifier = Modifier.widthIn(max = 440.dp).fillMaxWidth(),
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.spacedBy(12.dp),
            ) {
                Image(painterResource(R.drawable.ic_house), contentDescription = null)
                Text(stringResource(R.string.app_name), style = MaterialTheme.typography.titleLarge)
            }
            Spacer(Modifier.weight(1f))
            Column(
                modifier = Modifier.widthIn(max = 440.dp).fillMaxWidth().padding(vertical = 32.dp),
                verticalArrangement = Arrangement.spacedBy(16.dp),
            ) {
                when (screen) {
                    Screen.Loading -> {
                        Text(stringResource(R.string.checking), style = MaterialTheme.typography.headlineSmall)
                        LinearProgressIndicator(Modifier.fillMaxWidth())
                    }
                    Screen.Home -> {
                        Heading(R.string.connected)
                        Text(stringResource(R.string.connected_details), color = colors.onSurfaceVariant)
                        PrimaryButton(R.string.open_cabinet, { account.openCabinet() })
                        TextButton(account::checkConnection, Modifier.fillMaxWidth()) {
                            Text(stringResource(R.string.check_again))
                        }
                    }
                    is Screen.Login -> LoginForm(screen.error, account::login)
                    is Screen.Failure -> {
                        Heading(screen.message, error = true)
                        val details = when (screen.message) {
                            R.string.request_missing -> R.string.missing_details
                            R.string.offline -> R.string.offline_details
                            R.string.server_error -> R.string.server_details
                            else -> R.string.unexpected_details
                        }
                        Text(stringResource(details), color = colors.onSurfaceVariant)
                        if (screen.message != R.string.request_missing) {
                            PrimaryButton(R.string.retry, {
                                if (account.signedIn) account.openCabinet(screen.requestId)
                                else account.checkConnection()
                            })
                        }
                        if (fromDetail) {
                            TextButton({ account.showRequests() }, Modifier.fillMaxWidth()) {
                                Text(stringResource(R.string.back_to_list))
                            }
                        }
                    }
                    else -> Unit
                }
                if (screen != Screen.Loading && account.signedIn) {
                    OutlinedButton(account::logout, Modifier.fillMaxWidth().heightIn(min = 52.dp),
                        shape = MaterialTheme.shapes.medium) {
                        Text(stringResource(R.string.logout))
                    }
                }
                if (screen is Screen.Login) {
                    TextButton(account::checkConnection, Modifier.fillMaxWidth()) {
                        Text(stringResource(R.string.home))
                    }
                }
            }
            Spacer(Modifier.weight(1f))
        }
    }
}

@Composable
private fun LoginForm(error: Int?, submit: (String, String) -> Unit) {
    var login by remember { mutableStateOf("") }
    var password by remember { mutableStateOf("") }
    val ready = login.isNotBlank() && password.isNotEmpty()
    Heading(R.string.sign_in)
    if (error != null) {
        Text(
            stringResource(error), color = colors.error,
            modifier = Modifier.semantics { liveRegion = LiveRegionMode.Polite },
        )
    }
    OutlinedTextField(
        value = login, onValueChange = { login = it },
        label = { Text(stringResource(R.string.login)) },
        modifier = Modifier.fillMaxWidth(), singleLine = true,
        keyboardOptions = KeyboardOptions(autoCorrectEnabled = false, imeAction = ImeAction.Next),
    )
    OutlinedTextField(
        value = password, onValueChange = { password = it },
        label = { Text(stringResource(R.string.password)) },
        modifier = Modifier.fillMaxWidth(), singleLine = true,
        visualTransformation = PasswordVisualTransformation(),
        keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Password, imeAction = ImeAction.Done),
        keyboardActions = KeyboardActions(onDone = { if (ready) submit(login, password) }),
    )
    PrimaryButton(R.string.login_action, { submit(login, password) }, ready)
}

@Composable
private fun Heading(title: Int, error: Boolean = false) {
    Text(
        text = stringResource(title),
        style = MaterialTheme.typography.headlineMedium,
        fontWeight = FontWeight.Bold,
        color = if (error) colors.error else colors.onBackground,
    )
}

@Composable
private fun PrimaryButton(label: Int, onClick: () -> Unit, enabled: Boolean = true) {
    Button(
        onClick = onClick, enabled = enabled,
        modifier = Modifier.fillMaxWidth().heightIn(min = 52.dp),
        shape = MaterialTheme.shapes.medium,
    ) {
        Text(stringResource(label))
    }
}
