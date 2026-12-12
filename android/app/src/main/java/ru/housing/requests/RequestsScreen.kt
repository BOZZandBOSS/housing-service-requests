package ru.housing.requests

import androidx.compose.foundation.Image
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.material3.*
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.res.painterResource
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp

@Composable
fun RequestsScreen(screen: Screen, account: AccountViewModel) {
    val login = when (screen) {
        is Screen.Cabinet -> screen.login
        is Screen.Detail -> screen.login
        else -> return
    }
    val detail = (screen as? Screen.Detail)?.request
    Scaffold { padding ->
        Column(
            Modifier.padding(padding).fillMaxSize().wrapContentWidth()
                .widthIn(max = 600.dp).fillMaxWidth().padding(horizontal = 20.dp),
        ) {
            Row(
                Modifier.fillMaxWidth().padding(vertical = 12.dp),
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.spacedBy(12.dp),
            ) {
                Image(painterResource(R.drawable.ic_house), null, Modifier.size(40.dp))
                Column(Modifier.weight(1f)) {
                    Text(stringResource(R.string.account_login, login), fontWeight = FontWeight.Medium)
                    Caption(stringResource(R.string.account_role))
                }
                TextButton(account::logout) { Text(stringResource(R.string.logout)) }
            }
            HorizontalDivider()
            Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween) {
                if (detail == null) {
                    TextButton(account::checkConnection) { Text(stringResource(R.string.home)) }
                } else {
                    TextButton({ account.showRequests() }) { Text(stringResource(R.string.back_to_list)) }
                }
                TextButton({ account.showRequests(detail?.summary?.id) }) {
                    Text(stringResource(R.string.refresh))
                }
            }
            LazyColumn(
                modifier = Modifier.fillMaxWidth(),
                contentPadding = PaddingValues(top = 8.dp, bottom = 28.dp),
                verticalArrangement = Arrangement.spacedBy(14.dp),
            ) {
                if (screen is Screen.Cabinet) {
                    item { Title(stringResource(R.string.my_requests)) }
                    if (screen.requests.isEmpty()) {
                        item { Text(stringResource(R.string.no_requests)) }
                    }
                    items(screen.requests, key = { it.id }) { item ->
                        OutlinedCard(
                            onClick = { account.showRequests(item.id) },
                            modifier = Modifier.fillMaxWidth(),
                            shape = MaterialTheme.shapes.large,
                        ) {
                            Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
                                Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
                                    Text(number(item), Modifier.weight(1f), fontWeight = FontWeight.SemiBold)
                                    Status(item.status)
                                }
                                Text(item.location)
                            }
                        }
                    }
                } else if (detail != null) {
                    item { Details(detail) }
                    item { Text(stringResource(R.string.history), style = MaterialTheme.typography.titleLarge) }
                    if (detail.history.isEmpty()) {
                        item { Caption(stringResource(R.string.no_history)) }
                    }
                    items(detail.history) { event -> HistoryRow(event) }
                }
            }
        }
    }
}

@Composable
private fun Details(item: RequestDetail) {
    Column(verticalArrangement = Arrangement.spacedBy(16.dp)) {
        Title(number(item.summary))
        Status(item.summary.status)
        if (item.summary.status == RequestStatus.Draft) Caption(stringResource(R.string.draft_note))
        Field(R.string.location, item.summary.location)
        Field(R.string.description, item.description)
        Field(R.string.executor, item.executor ?: stringResource(R.string.unassigned))
        Field(R.string.created_at, item.created)
        item.closingComment?.let { Field(R.string.closing_comment, it) }
        Field(R.string.attachments, item.attachments.joinToString("\n").ifEmpty {
            stringResource(R.string.no_files)
        })
        HorizontalDivider()
    }
}

@Composable
private fun HistoryRow(event: HistoryEvent) {
    Column(verticalArrangement = Arrangement.spacedBy(6.dp)) {
        Caption(stringResource(R.string.event_actor, event.date, event.actor))
        val status = stringResource(event.status.label)
        val transition = if (event.previous == null) status else {
            stringResource(R.string.transition, stringResource(event.previous.label), status)
        }
        Text(transition, fontWeight = FontWeight.SemiBold)
        event.comment?.let { Text(it) }
    }
}

@Composable
private fun number(item: RequestSummary): String {
    val label = if (item.status == RequestStatus.Draft) R.string.draft_number else R.string.request_number
    return stringResource(label, item.id)
}

@Composable
private fun Status(status: RequestStatus) {
    val color = when (status) {
        RequestStatus.Draft -> Color(0xFF52657A)
        RequestStatus.New -> MaterialTheme.colorScheme.primary
        RequestStatus.InProgress -> Color(0xFF915400)
        RequestStatus.Closed -> Color(0xFF14714D)
    }
    Surface(shape = MaterialTheme.shapes.medium, color = color.copy(alpha = 0.10f)) {
        Text(stringResource(status.label), Modifier.padding(horizontal = 10.dp, vertical = 5.dp),
            color = color, style = MaterialTheme.typography.labelLarge)
    }
}

@Composable
private fun Field(label: Int, value: String) {
    Column(verticalArrangement = Arrangement.spacedBy(4.dp)) {
        Caption(stringResource(label))
        Text(value)
    }
}

@Composable
private fun Caption(value: String) {
    Text(value, style = MaterialTheme.typography.bodyMedium, color = MaterialTheme.colorScheme.onSurfaceVariant)
}

@Composable
private fun Title(value: String) {
    Text(value, style = MaterialTheme.typography.headlineMedium, fontWeight = FontWeight.Bold)
}
