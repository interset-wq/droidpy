package io.github.intersetwq.pymobile.readlater

import android.app.Application
import android.os.Bundle
import android.util.Log
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.KeyboardActions
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.text.selection.SelectionContainer
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.Button
import androidx.compose.material3.CardDefaults
import androidx.compose.material3.CenterAlignedTopAppBar
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.ElevatedCard
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Scaffold
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.TopAppBarDefaults
import androidx.compose.material3.darkColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.font.FontStyle
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.lifecycle.AndroidViewModel
import androidx.lifecycle.viewModelScope
import androidx.lifecycle.viewmodel.compose.viewModel
import io.github.intersetwq.pymobile.trafilaturacore.Article
import io.github.intersetwq.pymobile.trafilaturacore.PymobileException
import io.github.intersetwq.pymobile.trafilaturacore.ReadClient
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import java.util.concurrent.ExecutionException
import java.util.concurrent.TimeUnit

private const val TAG = "ReadLater"
private const val EXTRACT_TIMEOUT_SECONDS = 300L

data class ReaderUiState(
    val initializing: Boolean = true,
    val ready: Boolean = false,
    val initError: String? = null,
    val url: String = "",
    val loading: Boolean = false,
    val error: String? = null,
    val article: Article? = null,
    val fromSample: Boolean = false,
)

class ReaderViewModel(application: Application) : AndroidViewModel(application) {
    var state by mutableStateOf(ReaderUiState())
        private set

    init {
        initialize()
    }

    private fun initialize() {
        viewModelScope.launch {
            val result = runCatching {
                withContext(Dispatchers.IO) {
                    ReadClient.initialize(getApplication())
                }
            }
            result.onSuccess {
                Log.i(TAG, "Python runtime started, core=${ReadClient.isInitialized()}")
                state = state.copy(initializing = false, ready = true, initError = null)
            }.onFailure { error ->
                Log.e(TAG, "Python runtime failed to start", error)
                state = state.copy(
                    initializing = false,
                    ready = false,
                    initError = describeError(error),
                )
            }
        }
    }

    fun onUrlChange(value: String) {
        state = state.copy(url = value, error = null)
    }

    fun clear() {
        state = state.copy(url = "", error = null, article = null, fromSample = false)
    }

    fun extract() {
        if (!state.ready || state.loading) {
            return
        }
        val url = state.url.trim()
        if (url.isEmpty()) {
            state = state.copy(error = "Enter an article URL.")
            return
        }
        state = state.copy(loading = true, error = null)
        viewModelScope.launch {
            val result = runCatching {
                withContext(Dispatchers.IO) {
                    ReadClient.extractAsync(url).get(EXTRACT_TIMEOUT_SECONDS, TimeUnit.SECONDS)
                }
            }
            result.onSuccess { article ->
                Log.i(
                    TAG,
                    "READLATER_RESULT: PASS url=${article.url} title=${article.title} chars=${article.text.length}",
                )
                state = state.copy(
                    loading = false,
                    article = article,
                    error = null,
                    fromSample = false,
                )
            }.onFailure { error ->
                val message = describeError(error)
                Log.i(TAG, "READLATER_RESULT: FAIL $message")
                state = state.copy(loading = false, article = null, error = message)
            }
        }
    }

    fun loadSample() {
        if (!state.ready || state.loading) {
            return
        }
        state = state.copy(loading = true, error = null)
        viewModelScope.launch {
            val result = runCatching {
                withContext(Dispatchers.IO) {
                    val html = getApplication<Application>()
                        .assets
                        .open("sample_article.html")
                        .bufferedReader(Charsets.UTF_8)
                        .use { it.readText() }
                    ReadClient.extractHtmlAsync(html, "https://example.com/sample-article")
                        .get(EXTRACT_TIMEOUT_SECONDS, TimeUnit.SECONDS)
                }
            }
            result.onSuccess { article ->
                Log.i(
                    TAG,
                    "READLATER_SAMPLE_RESULT: PASS title=${article.title} chars=${article.text.length}",
                )
                state = state.copy(
                    loading = false,
                    article = article,
                    error = null,
                    fromSample = true,
                )
            }.onFailure { error ->
                val message = describeError(error)
                Log.i(TAG, "READLATER_SAMPLE_RESULT: FAIL $message")
                state = state.copy(loading = false, article = null, error = message)
            }
        }
    }

    private fun describeError(error: Throwable): String {
        val cause = if (error is ExecutionException && error.cause != null) error.cause!! else error
        return when (cause) {
            is PymobileException -> {
                val type = cause.pythonType?.takeIf { it.isNotBlank() }
                val message = cause.pythonMessage?.takeIf { it.isNotBlank() }
                listOfNotNull(type, message).joinToString(": ").ifBlank { "Python error" }
            }
            else -> cause.message?.takeIf { it.isNotBlank() } ?: cause.javaClass.simpleName
        }
    }
}

class MainActivity : ComponentActivity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        enableEdgeToEdge()
        setContent {
            val colors = darkColorScheme(
                primary = androidx.compose.ui.graphics.Color(0xFF8FD3FE),
                onPrimary = androidx.compose.ui.graphics.Color(0xFF00344C),
                primaryContainer = androidx.compose.ui.graphics.Color(0xFF004C6B),
                onPrimaryContainer = androidx.compose.ui.graphics.Color(0xFFC7E7FF),
                secondary = androidx.compose.ui.graphics.Color(0xFFB2CAD9),
                background = androidx.compose.ui.graphics.Color(0xFF101418),
                onBackground = androidx.compose.ui.graphics.Color(0xFFE0E3E7),
                surface = androidx.compose.ui.graphics.Color(0xFF181C20),
                onSurface = androidx.compose.ui.graphics.Color(0xFFE0E3E7),
                surfaceVariant = androidx.compose.ui.graphics.Color(0xFF40484C),
                onSurfaceVariant = androidx.compose.ui.graphics.Color(0xFFC0C8CC),
                errorContainer = androidx.compose.ui.graphics.Color(0xFF93000A),
                onErrorContainer = androidx.compose.ui.graphics.Color(0xFFFFDAD6),
            )
            MaterialTheme(colorScheme = colors) {
                val viewModel: ReaderViewModel = viewModel()
                ReaderScreen(viewModel)
            }
        }
    }
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
private fun ReaderScreen(viewModel: ReaderViewModel) {
    val state = viewModel.state
    val scrollState = rememberScrollState()
    Scaffold(
        containerColor = MaterialTheme.colorScheme.background,
        topBar = {
            CenterAlignedTopAppBar(
                title = {
                    Column(horizontalAlignment = Alignment.CenterHorizontally) {
                        Text(
                            "ReadLater",
                            style = MaterialTheme.typography.titleLarge,
                            fontWeight = FontWeight.SemiBold,
                        )
                        Text(
                            "trafilatura article extraction on-device",
                            style = MaterialTheme.typography.labelSmall,
                            color = MaterialTheme.colorScheme.onSurfaceVariant,
                        )
                    }
                },
                colors = TopAppBarDefaults.centerAlignedTopAppBarColors(
                    containerColor = MaterialTheme.colorScheme.background,
                ),
            )
        },
    ) { padding ->
        Column(
            modifier = Modifier
                .fillMaxSize()
                .padding(padding)
                .imePadding()
                .verticalScroll(scrollState)
                .padding(horizontal = 20.dp, vertical = 12.dp),
            verticalArrangement = Arrangement.spacedBy(14.dp),
        ) {
            if (state.initializing) {
                Row(
                    verticalAlignment = Alignment.CenterVertically,
                    horizontalArrangement = Arrangement.spacedBy(12.dp),
                ) {
                    CircularProgressIndicator(modifier = Modifier.size(22.dp), strokeWidth = 2.dp)
                    Text("Starting Python runtime...", style = MaterialTheme.typography.bodyMedium)
                }
            } else if (!state.ready) {
                ErrorCard("Python runtime unavailable", state.initError ?: "Unknown error")
            } else {
                OutlinedTextField(
                    value = state.url,
                    onValueChange = viewModel::onUrlChange,
                    modifier = Modifier.fillMaxWidth(),
                    label = { Text("Article URL") },
                    placeholder = { Text("https://example.com/article") },
                    singleLine = true,
                    enabled = !state.loading,
                    keyboardOptions = KeyboardOptions(
                        keyboardType = KeyboardType.Uri,
                        imeAction = ImeAction.Go,
                    ),
                    keyboardActions = KeyboardActions(onGo = { viewModel.extract() }),
                )
                Button(
                    onClick = viewModel::extract,
                    enabled = !state.loading && state.url.isNotBlank(),
                    modifier = Modifier.fillMaxWidth(),
                ) {
                    if (state.loading) {
                        CircularProgressIndicator(
                            modifier = Modifier.size(18.dp),
                            strokeWidth = 2.dp,
                            color = MaterialTheme.colorScheme.onPrimary,
                        )
                        Spacer(Modifier.width(10.dp))
                    }
                    Text(if (state.loading) "Extracting..." else "Extract")
                }
                Row(horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                    OutlinedButton(
                        onClick = viewModel::loadSample,
                        enabled = !state.loading,
                        modifier = Modifier.weight(1f),
                    ) {
                        Text("Offline sample")
                    }
                    TextButton(
                        onClick = viewModel::clear,
                        enabled = !state.loading &&
                            (state.url.isNotEmpty() || state.article != null || state.error != null),
                        modifier = Modifier.weight(1f),
                    ) {
                        Text("Clear")
                    }
                }

                state.error?.let { message ->
                    ErrorCard("Extraction failed", message)
                }

                state.article?.let { article ->
                    ArticleCard(article, state.fromSample)
                }

                if (!state.loading && state.article == null && state.error == null) {
                    Text(
                        "Paste a public article URL and extract its main text with Python's " +
                            "trafilatura library. The offline sample runs the same pipeline on a " +
                            "bundled HTML page without using the network.",
                        style = MaterialTheme.typography.bodyMedium,
                        color = MaterialTheme.colorScheme.onSurfaceVariant,
                    )
                }
            }

            Spacer(Modifier.height(4.dp))
            Text(
                "Python 3.14 · trafilatura 2.4.0 · lxml 6.2.1 · regex 2026.12.32",
                style = MaterialTheme.typography.labelSmall,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
            )
        }
    }
}

@Composable
private fun ErrorCard(title: String, message: String) {
    Surface(
        color = MaterialTheme.colorScheme.errorContainer,
        contentColor = MaterialTheme.colorScheme.onErrorContainer,
        shape = RoundedCornerShape(12.dp),
        modifier = Modifier.fillMaxWidth(),
    ) {
        Column(
            modifier = Modifier.padding(16.dp),
            verticalArrangement = Arrangement.spacedBy(4.dp),
        ) {
            Text(title, style = MaterialTheme.typography.titleSmall, fontWeight = FontWeight.SemiBold)
            SelectionContainer {
                Text(message, style = MaterialTheme.typography.bodySmall)
            }
        }
    }
}

@Composable
private fun ArticleCard(article: Article, fromSample: Boolean) {
    ElevatedCard(
        modifier = Modifier.fillMaxWidth(),
        colors = CardDefaults.elevatedCardColors(
            containerColor = MaterialTheme.colorScheme.surface,
        ),
    ) {
        Column(
            modifier = Modifier.padding(18.dp),
            verticalArrangement = Arrangement.spacedBy(10.dp),
        ) {
            if (fromSample) {
                Text(
                    "OFFLINE SAMPLE",
                    style = MaterialTheme.typography.labelSmall,
                    color = MaterialTheme.colorScheme.primary,
                    letterSpacing = 1.sp,
                )
            }
            Text(
                article.title.ifBlank { "Untitled article" },
                style = MaterialTheme.typography.headlineSmall,
                fontWeight = FontWeight.SemiBold,
            )
            val meta = listOfNotNull(
                article.author?.takeIf { it.isNotBlank() },
                article.sitename?.takeIf { it.isNotBlank() },
                article.date?.takeIf { it.isNotBlank() },
            ).joinToString(" · ")
            if (meta.isNotEmpty()) {
                Text(
                    meta,
                    style = MaterialTheme.typography.bodySmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                )
            }
            article.excerpt?.takeIf { it.isNotBlank() }?.let { excerpt ->
                Text(
                    excerpt,
                    style = MaterialTheme.typography.bodyMedium,
                    fontStyle = FontStyle.Italic,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                )
            }
            if (article.tags.isNotEmpty()) {
                Text(
                    article.tags.take(4).joinToString("  ") { "#$it" },
                    style = MaterialTheme.typography.labelMedium,
                    color = MaterialTheme.colorScheme.primary,
                )
            }
            HorizontalDivider(color = MaterialTheme.colorScheme.surfaceVariant.copy(alpha = 0.6f))
            SelectionContainer {
                Text(
                    article.text,
                    style = MaterialTheme.typography.bodyMedium,
                    lineHeight = 24.sp,
                )
            }
            val footer = listOfNotNull(
                article.language?.takeIf { it.isNotBlank() },
                "${article.text.length} chars",
            ).joinToString(" · ")
            Text(
                footer,
                style = MaterialTheme.typography.labelSmall,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
            )
        }
    }
}
