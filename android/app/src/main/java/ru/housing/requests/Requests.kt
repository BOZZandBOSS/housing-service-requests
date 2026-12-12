package ru.housing.requests

import java.time.Instant
import java.time.ZoneOffset
import java.time.format.DateTimeFormatter
import java.time.format.DateTimeParseException
import java.util.Locale
import org.json.JSONObject

enum class RequestStatus(val label: Int) {
    Draft(R.string.draft), New(R.string.new_request),
    InProgress(R.string.request_in_progress), Closed(R.string.closed)
}

data class RequestSummary(val id: Int, val status: RequestStatus, val location: String)

data class HistoryEvent(
    val date: String,
    val actor: String,
    val previous: RequestStatus?,
    val status: RequestStatus,
    val comment: String?,
)

data class RequestDetail(
    val summary: RequestSummary,
    val description: String,
    val created: String,
    val executor: String?,
    val attachments: List<String>,
    val closingComment: String?,
    val history: List<HistoryEvent>,
)

private val dateFormat = DateTimeFormatter.ofPattern("dd.MM.yyyy HH:mm 'UTC'", Locale.ROOT)
    .withZone(ZoneOffset.UTC)

private fun JSONObject.createdDate(): String = try {
    dateFormat.format(Instant.parse(getString("created_at")))
} catch (_: DateTimeParseException) {
    throw ApiError(R.string.unexpected)
}

private fun JSONObject.status(key: String) = when (getString(key)) {
    "draft" -> RequestStatus.Draft
    "new" -> RequestStatus.New
    "in_progress" -> RequestStatus.InProgress
    "closed" -> RequestStatus.Closed
    else -> throw ApiError(R.string.unexpected)
}

private fun JSONObject.optional(key: String) = if (isNull(key)) null else getString(key)

private fun JSONObject.summary() = RequestSummary(
    getInt("id"), status("status"), getString("display_location"),
)

fun JSONObject.requestList(): List<RequestSummary> {
    val items = getJSONArray("requests")
    return List(items.length()) { items.getJSONObject(it).summary() }
}

fun JSONObject.requestDetail(): RequestDetail {
    val files = getJSONArray("attachments")
    val events = getJSONArray("history")
    val executor = optJSONObject("executor")?.let {
        listOfNotNull(it.getString("name"), it.optional("specialization")?.ifBlank { null })
            .joinToString(" · ")
    }
    return RequestDetail(
        summary = summary(),
        description = getString("description"),
        created = createdDate(),
        executor = executor,
        attachments = List(files.length()) { files.getJSONObject(it).getString("filename") },
        closingComment = optional("closing_comment"),
        history = List(events.length()) { index ->
            val event = events.getJSONObject(index)
            HistoryEvent(
                date = event.createdDate(),
                actor = event.getString("actor"),
                previous = if (event.isNull("previous_status")) null else event.status("previous_status"),
                status = event.status("new_status"),
                comment = event.optional("comment"),
            )
        },
    )
}
