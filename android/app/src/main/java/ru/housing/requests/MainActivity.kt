package ru.housing.requests

import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.compose.foundation.Image
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.rememberScrollState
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
import androidx.compose.ui.unit.dp

private val colors = lightColorScheme(
    primary = Color(0xFF2458D3),
    background = Color.White,
    onBackground = Color(0xFF182E45),
    onSurfaceVariant = Color(0xFF52657A),
    error = Color(0xFF9D2934),
)

class MainActivity : ComponentActivity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        enableEdgeToEdge()
        setContent {
            MaterialTheme(colorScheme = colors) {
                ConnectionScreen()
            }
        }
    }
}

@Composable
private fun ConnectionScreen() {
    var state by remember { mutableStateOf(ConnectionState.Checking) }
    LaunchedEffect(state) {
        if (state == ConnectionState.Checking) state = checkConnection()
    }

    Scaffold { padding ->
        Column(
            modifier = Modifier.padding(padding).fillMaxSize()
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
                modifier = Modifier.widthIn(max = 440.dp).fillMaxWidth().padding(vertical = 40.dp)
                    .semantics { liveRegion = LiveRegionMode.Polite },
                verticalArrangement = Arrangement.spacedBy(16.dp),
            ) {
                if (state == ConnectionState.Checking) {
                    Text(stringResource(R.string.checking), style = MaterialTheme.typography.headlineSmall)
                    LinearProgressIndicator(Modifier.fillMaxWidth())
                } else {
                    ConnectionResult(state) { state = ConnectionState.Checking }
                }
            }
            Spacer(Modifier.weight(1f))
        }
    }
}

@Composable
private fun ConnectionResult(state: ConnectionState, retry: () -> Unit) {
    val (title, details) = when (state) {
        ConnectionState.Connected -> R.string.connected to R.string.connected_details
        ConnectionState.Offline -> R.string.offline to R.string.offline_details
        ConnectionState.UnexpectedResponse -> R.string.unexpected to R.string.unexpected_details
        ConnectionState.Checking -> return
    }
    val connected = state == ConnectionState.Connected
    Text(
        text = stringResource(title),
        style = MaterialTheme.typography.headlineMedium,
        fontWeight = FontWeight.Bold,
        color = if (connected) colors.onBackground else colors.error,
    )
    Text(stringResource(details), style = MaterialTheme.typography.bodyLarge, color = colors.onSurfaceVariant)
    Button(
        onClick = retry,
        modifier = Modifier.fillMaxWidth().heightIn(min = 52.dp),
        shape = MaterialTheme.shapes.medium,
    ) {
        Text(stringResource(if (connected) R.string.check_again else R.string.retry))
    }
}
