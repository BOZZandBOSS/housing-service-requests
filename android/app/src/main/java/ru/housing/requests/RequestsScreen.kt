package ru.housing.requests

import androidx.compose.foundation.Image
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.*
import androidx.compose.runtime.*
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
        is Screen.DraftForm -> screen.login
        else -> return
    }
    val detail = (screen as? Screen.Detail)?.request
    Scaffold { padding ->
        Column(
            Modifier.padding(padding).fillMaxSize().imePadding().wrapContentWidth()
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
                when (screen) {
                    is Screen.Cabinet -> {
                        TextButton(account::checkConnection) { Text(stringResource(R.string.home)) }
                        TextButton({ account.showRequests() }) { Text(stringResource(R.string.refresh)) }
                    }
                    is Screen.Detail -> {
                        TextButton({ account.showRequests() }) { Text(stringResource(R.string.back_to_list)) }
                        TextButton({ account.showRequests(detail?.summary?.id) }) {
                            Text(stringResource(R.string.refresh))
                        }
                    }
                    is Screen.DraftForm -> {
                        TextButton({ account.cancelDraftForm(screen.draftId) }) {
                            Text(stringResource(R.string.cancel))
                        }
                    }
                    else -> Unit
                }
            }
            if (screen is Screen.DraftForm) {
                DraftFormContent(
                    form = screen,
                    onSave = { location, description ->
                        account.saveDraft(screen.draftId, location, description)
                    },
                    onCancel = { account.cancelDraftForm(screen.draftId) },
                )
                return@Column
            }
            LazyColumn(
                modifier = Modifier.fillMaxWidth(),
                contentPadding = PaddingValues(top = 8.dp, bottom = 28.dp),
                verticalArrangement = Arrangement.spacedBy(14.dp),
            ) {
                if (screen is Screen.Cabinet) {
                    item {
                        Column(verticalArrangement = Arrangement.spacedBy(12.dp)) {
                            Title(stringResource(R.string.my_requests))
                            Button(
                                onClick = account::openCreateDraft,
                                modifier = Modifier.fillMaxWidth().heightIn(min = 52.dp),
                                shape = MaterialTheme.shapes.medium,
                            ) {
                                Text(stringResource(R.string.create_request))
                            }
                        }
                    }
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
                    item { Details(detail, onEdit = { account.openEditDraft(detail) }) }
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
private fun DraftFormContent(
    form: Screen.DraftForm,
    onSave: (String, String) -> Unit,
    onCancel: () -> Unit,
) {
    var location by remember(form.draftId, form.initialLocation) { mutableStateOf(form.initialLocation) }
    var description by remember(form.draftId, form.initialDescription) { mutableStateOf(form.initialDescription) }
    var submitted by remember { mutableStateOf(false) }

    val cleanLocation = location.trim()
    val cleanDescription = description.trim()

    val locationError = when {
        cleanLocation.isEmpty() -> R.string.error_location_empty
        cleanLocation.length < 5 -> R.string.error_location_short
        else -> null
    }
    val descriptionError = when {
        cleanDescription.isEmpty() -> R.string.error_description_empty
        cleanDescription.length < 10 -> R.string.error_description_short
        else -> null
    }

    Column(
        modifier = Modifier
            .fillMaxWidth()
            .verticalScroll(rememberScrollState())
            .padding(top = 8.dp, bottom = 28.dp),
        verticalArrangement = Arrangement.spacedBy(16.dp),
    ) {
        val heading = if (form.draftId == null) {
            stringResource(R.string.new_draft)
        } else {
            stringResource(R.string.edit_draft, form.draftId)
        }
        Title(heading)
        Caption(stringResource(R.string.draft_note))

        OutlinedTextField(
            value = location,
            onValueChange = { location = it },
            label = { Text(stringResource(R.string.location)) },
            placeholder = { Text(stringResource(R.string.location_hint)) },
            isError = submitted && locationError != null,
            supportingText = if (submitted && locationError != null) {
                { Text(stringResource(locationError)) }
            } else null,
            modifier = Modifier.fillMaxWidth(),
            minLines = 2,
        )

        OutlinedTextField(
            value = description,
            onValueChange = { description = it },
            label = { Text(stringResource(R.string.description)) },
            placeholder = { Text(stringResource(R.string.description_hint)) },
            isError = submitted && descriptionError != null,
            supportingText = if (submitted && descriptionError != null) {
                { Text(stringResource(descriptionError)) }
            } else null,
            modifier = Modifier.fillMaxWidth(),
            minLines = 4,
        )

        Button(
            onClick = {
                submitted = true
                if (locationError == null && descriptionError == null) {
                    onSave(cleanLocation, cleanDescription)
                }
            },
            modifier = Modifier.fillMaxWidth().heightIn(min = 52.dp),
            shape = MaterialTheme.shapes.medium,
        ) {
            Text(stringResource(R.string.save_draft))
        }

        OutlinedButton(
            onClick = onCancel,
            modifier = Modifier.fillMaxWidth().heightIn(min = 52.dp),
            shape = MaterialTheme.shapes.medium,
        ) {
            Text(stringResource(R.string.cancel))
        }
    }
}

@Composable
private fun Details(item: RequestDetail, onEdit: () -> Unit) {
    Column(verticalArrangement = Arrangement.spacedBy(16.dp)) {
        Title(number(item.summary))
        Status(item.summary.status)
        if (item.summary.status == RequestStatus.Draft) {
            Caption(stringResource(R.string.draft_note))
            Button(
                onClick = onEdit,
                modifier = Modifier.fillMaxWidth().heightIn(min = 52.dp),
                shape = MaterialTheme.shapes.medium,
            ) {
                Text(stringResource(R.string.edit))
            }
        }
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
