import 'dart:async';

import 'package:material_ui/material_ui.dart';

import 'api.dart';
import 'format.dart';
import 'native.dart';
import 'palette.dart';
import 'viewer_page.dart';
import 'widgets.dart';

const List<int> _resultChoices = [12, 24, 36, 48];
const List<String> _engineChoices = ['bing', 'baidu'];
const List<String> _suggestions = [
  'mountain sunrise',
  'cat',
  'cherry blossom',
  'starry sky',
];

class DiscoverTab extends StatefulWidget {
  const DiscoverTab({
    super.key,
    required this.api,
    required this.libraryRevision,
  });

  final PicPocketApi api;
  final ValueNotifier<int> libraryRevision;

  @override
  State<DiscoverTab> createState() => _DiscoverTabState();
}

class _DiscoverTabState extends State<DiscoverTab> {
  final TextEditingController _controller = TextEditingController();
  Timer? _pollTimer;
  SearchJob? _job;
  String _engine = 'bing';
  int _limit = 24;
  bool _starting = false;
  String? _error;
  String? _foregroundJobId;

  @override
  void dispose() {
    _pollTimer?.cancel();
    _controller.dispose();
    if (_foregroundJobId != null) {
      _foregroundJobId = null;
      unawaited(stopAppForeground());
    }
    super.dispose();
  }

  void _syncForeground(SearchJob? job) {
    if (job == null || !job.isActive) {
      if (_foregroundJobId != null) {
        _foregroundJobId = null;
        unawaited(stopAppForeground());
      }
      return;
    }
    if (_foregroundJobId == job.id) return;
    _foregroundJobId = job.id;
    unawaited(
      startAppForeground(
        jobId: job.id,
        title: 'Searching ${job.query}',
        text: 'Looking for ${job.limit} images on ${job.engine}',
      ),
    );
  }

  Future<void> _submit([String? suggestion]) async {
    if (_starting) return;
    final query = (suggestion ?? _controller.text).trim();
    if (query.isEmpty) {
      ScaffoldMessenger.of(context).showSnackBar(
        const SnackBar(content: Text('Enter something to search for.')),
      );
      return;
    }
    if (suggestion != null) {
      _controller.text = suggestion;
      _controller.selection = TextSelection.collapsed(
        offset: suggestion.length,
      );
    }
    FocusScope.of(context).unfocus();
    _pollTimer?.cancel();
    setState(() {
      _starting = true;
      _error = null;
      _job = null;
    });
    try {
      final job = await widget.api.startSearch(
        query: query,
        engine: _engine,
        limit: _limit,
      );
      if (!mounted) return;
      setState(() {
        _starting = false;
        _job = job;
      });
      _syncForeground(job);
      _schedulePoll();
    } on ApiException catch (error) {
      if (!mounted) return;
      setState(() {
        _starting = false;
        _error = error.message;
      });
    } catch (_) {
      if (!mounted) return;
      setState(() {
        _starting = false;
        _error = 'Could not start the search.';
      });
    }
  }

  void _schedulePoll([Duration delay = const Duration(milliseconds: 600)]) {
    _pollTimer?.cancel();
    _pollTimer = Timer(delay, _poll);
  }

  Future<void> _poll() async {
    final job = _job;
    if (!mounted || job == null || !job.isActive) return;
    try {
      final updated = await widget.api.search(job.id);
      if (!mounted || _job?.id != updated.id) return;
      setState(() => _job = updated);
      _syncForeground(updated);
      if (updated.isActive) _schedulePoll();
    } catch (_) {
      if (!mounted || _job?.id != job.id) return;
      if (_job!.isActive) _schedulePoll(const Duration(seconds: 1));
    }
  }

  Future<void> _cancel() async {
    final job = _job;
    if (job == null || !job.isActive) return;
    _pollTimer?.cancel();
    try {
      final updated = await widget.api.cancelSearch(job.id);
      if (!mounted) return;
      setState(() => _job = updated);
      _syncForeground(updated);
    } on ApiException catch (error) {
      if (!mounted) return;
      ScaffoldMessenger.of(context).showSnackBar(
        SnackBar(content: Text('Could not cancel: ${error.message}')),
      );
      _schedulePoll();
    } catch (_) {
      if (!mounted) return;
      _schedulePoll();
    }
  }

  void _clearResults() {
    _pollTimer?.cancel();
    _syncForeground(null);
    setState(() {
      _job = null;
      _error = null;
    });
  }

  Future<void> _openImage(SearchJob job, SearchImage image) async {
    FocusManager.instance.primaryFocus?.unfocus();
    await Navigator.of(context).push(
      MaterialPageRoute<void>(
        builder: (_) => ViewerPage(
          api: widget.api,
          job: job,
          image: image,
          libraryRevision: widget.libraryRevision,
          onSaved: _markSaved,
        ),
      ),
    );
    // Do not let a returning route restore keyboard focus to the search box.
    if (!mounted) return;
    FocusManager.instance.primaryFocus?.unfocus();
  }

  void _markSaved(SearchImage image) {
    final job = _job;
    if (!mounted || job == null) return;
    setState(() => _job = job.markSaved(image.index));
  }

  @override
  Widget build(BuildContext context) {
    final job = _job;
    final active = _starting || (job?.isActive ?? false);
    final images = job?.images ?? const <SearchImage>[];
    final showIntro = job == null && !_starting && _error == null;

    return GestureDetector(
      behavior: HitTestBehavior.translucent,
      onTap: () => FocusManager.instance.primaryFocus?.unfocus(),
      child: CustomScrollView(
        keyboardDismissBehavior: ScrollViewKeyboardDismissBehavior.onDrag,
        slivers: [
          SliverPadding(
            padding: const EdgeInsets.fromLTRB(16, 10, 16, 0),
            sliver: SliverList.list(
              children: [
                _buildSearchBar(active),
                const SizedBox(height: 10),
                _buildOptionsRow(),
                if (_error != null) _buildErrorCard(_error!, showRetry: true),
                if (_starting && job == null) _buildStartingCard(),
                if (job != null && job.isActive) _buildProgressCard(job),
                if (job != null && job.isFailed)
                  _buildErrorCard(
                    job.error ?? 'Search failed.',
                    showRetry: true,
                  ),
                if (job != null && job.isCancelled) _buildCancelledNote(job),
                if (job != null && images.isNotEmpty) _buildResultsHeader(job),
              ],
            ),
          ),
          if (images.isNotEmpty)
            SliverPadding(
              padding: const EdgeInsets.fromLTRB(16, 6, 16, 28),
              sliver: SliverGrid(
                gridDelegate: const SliverGridDelegateWithFixedCrossAxisCount(
                  crossAxisCount: 3,
                  mainAxisSpacing: 6,
                  crossAxisSpacing: 6,
                ),
                delegate: SliverChildBuilderDelegate((context, position) {
                  final image = images[position];
                  return _SearchTile(
                    api: widget.api,
                    job: job!,
                    image: image,
                    onTap: () => _openImage(job, image),
                  );
                }, childCount: images.length),
              ),
            ),
          if (showIntro) SliverToBoxAdapter(child: _buildIntro()),
        ],
      ),
    );
  }

  Widget _buildSearchBar(bool active) {
    return Row(
      children: [
        Expanded(
          child: TextField(
            controller: _controller,
            textInputAction: TextInputAction.search,
            onSubmitted: (_) => _submit(),
            decoration: const InputDecoration(
              hintText: 'Search images, e.g. cat',
              prefixIcon: Icon(Icons.search_rounded, color: Colors.white54),
            ),
          ),
        ),
        const SizedBox(width: 8),
        SizedBox(
          width: 56,
          height: 56,
          child: FilledButton(
            style: FilledButton.styleFrom(
              padding: EdgeInsets.zero,
              minimumSize: const Size(56, 56),
              shape: RoundedRectangleBorder(
                borderRadius: BorderRadius.circular(16),
              ),
            ),
            onPressed: _starting ? null : () => _submit(),
            child: _starting
                ? const SizedBox(
                    width: 20,
                    height: 20,
                    child: CircularProgressIndicator(
                      strokeWidth: 2.2,
                      color: Colors.white,
                    ),
                  )
                : const Icon(Icons.arrow_forward_rounded),
          ),
        ),
      ],
    );
  }

  Widget _buildOptionsRow() {
    return Row(
      children: [
        for (final engine in _engineChoices) ...[
          _engineChip(engine),
          const SizedBox(width: 8),
        ],
        const Spacer(),
        PopupMenuButton<int>(
          initialValue: _limit,
          color: Palette.surfaceTop,
          shape: RoundedRectangleBorder(
            borderRadius: BorderRadius.circular(14),
          ),
          onSelected: (value) => setState(() => _limit = value),
          itemBuilder: (context) => [
            for (final choice in _resultChoices)
              PopupMenuItem(
                value: choice,
                height: 40,
                child: Text(
                  '$choice images',
                  style: const TextStyle(fontSize: 13.5),
                ),
              ),
          ],
          child: Container(
            height: 36,
            padding: const EdgeInsets.symmetric(horizontal: 12),
            decoration: BoxDecoration(
              color: Palette.surfaceHigh,
              borderRadius: BorderRadius.circular(12),
              border: Border.all(color: Palette.outline),
            ),
            child: Row(
              mainAxisSize: MainAxisSize.min,
              children: [
                Text(
                  '$_limit images',
                  style: const TextStyle(
                    fontSize: 12.5,
                    fontWeight: FontWeight.w600,
                  ),
                ),
                const SizedBox(width: 2),
                const Icon(
                  Icons.expand_more_rounded,
                  size: 18,
                  color: Colors.white60,
                ),
              ],
            ),
          ),
        ),
      ],
    );
  }

  Widget _engineChip(String engine) {
    final selected = _engine == engine;
    return ChoiceChip(
      label: Text(engineLabel(engine)),
      selected: selected,
      showCheckmark: false,
      visualDensity: VisualDensity.compact,
      materialTapTargetSize: MaterialTapTargetSize.shrinkWrap,
      backgroundColor: Palette.surfaceHigh,
      selectedColor: Palette.accent.withValues(alpha: 0.16),
      side: BorderSide(
        color: selected ? Palette.accent : Palette.outline,
        width: 1,
      ),
      labelStyle: TextStyle(
        color: selected ? Palette.accent : Colors.white70,
        fontWeight: FontWeight.w600,
        fontSize: 12.5,
      ),
      onSelected: (value) {
        if (value) setState(() => _engine = engine);
      },
    );
  }

  Widget _buildStartingCard() {
    return Container(
      margin: const EdgeInsets.only(top: 12),
      padding: const EdgeInsets.all(14),
      decoration: BoxDecoration(
        color: Palette.surface,
        borderRadius: BorderRadius.circular(18),
        border: Border.all(color: Palette.outline),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Row(
            children: [
              const SizedBox(
                width: 18,
                height: 18,
                child: CircularProgressIndicator(strokeWidth: 2),
              ),
              const SizedBox(width: 10),
              Expanded(
                child: Text(
                  'Starting ${engineLabel(_engine)} search…',
                  style: const TextStyle(
                    fontSize: 14,
                    fontWeight: FontWeight.w600,
                  ),
                ),
              ),
            ],
          ),
          const SizedBox(height: 12),
          ClipRRect(
            borderRadius: BorderRadius.circular(6),
            child: const LinearProgressIndicator(
              minHeight: 6,
              backgroundColor: Palette.surfaceHigh,
              color: Palette.accent,
            ),
          ),
        ],
      ),
    );
  }

  Widget _buildProgressCard(SearchJob job) {
    final progress = job.limit > 0
        ? (job.found / job.limit).clamp(0.0, 1.0)
        : null;
    return Container(
      margin: const EdgeInsets.only(top: 12),
      padding: const EdgeInsets.fromLTRB(14, 12, 6, 14),
      decoration: BoxDecoration(
        color: Palette.surface,
        borderRadius: BorderRadius.circular(18),
        border: Border.all(color: Palette.outline),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Row(
            children: [
              const SizedBox(
                width: 18,
                height: 18,
                child: CircularProgressIndicator(strokeWidth: 2),
              ),
              const SizedBox(width: 10),
              Expanded(
                child: Text(
                  'Searching ${engineLabel(job.engine)} for "${job.query}"…',
                  maxLines: 2,
                  overflow: TextOverflow.ellipsis,
                  style: const TextStyle(
                    fontSize: 14,
                    fontWeight: FontWeight.w600,
                  ),
                ),
              ),
              TextButton(onPressed: _cancel, child: const Text('Cancel')),
            ],
          ),
          const SizedBox(height: 4),
          Padding(
            padding: const EdgeInsets.only(right: 10),
            child: ClipRRect(
              borderRadius: BorderRadius.circular(6),
              child: LinearProgressIndicator(
                value: progress,
                minHeight: 6,
                backgroundColor: Palette.surfaceHigh,
                color: Palette.accent,
              ),
            ),
          ),
          const SizedBox(height: 8),
          Text(
            '${job.found} of ${job.limit} images',
            style: const TextStyle(color: Colors.white54, fontSize: 12),
          ),
        ],
      ),
    );
  }

  Widget _buildErrorCard(String message, {required bool showRetry}) {
    return Container(
      margin: const EdgeInsets.only(top: 12),
      padding: const EdgeInsets.fromLTRB(14, 14, 8, 14),
      decoration: BoxDecoration(
        color: Palette.surface,
        borderRadius: BorderRadius.circular(18),
        border: Border.all(color: Palette.danger.withValues(alpha: 0.35)),
      ),
      child: Row(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          const Padding(
            padding: EdgeInsets.only(top: 1),
            child: Icon(
              Icons.error_outline_rounded,
              color: Palette.danger,
              size: 20,
            ),
          ),
          const SizedBox(width: 10),
          Expanded(
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                const Text(
                  'Search failed',
                  style: TextStyle(fontSize: 14, fontWeight: FontWeight.w700),
                ),
                const SizedBox(height: 3),
                Text(
                  message,
                  style: const TextStyle(color: Colors.white70, fontSize: 12.5),
                ),
              ],
            ),
          ),
          if (showRetry)
            TextButton(
              onPressed: _starting ? null : () => _submit(),
              child: const Text('Retry'),
            ),
        ],
      ),
    );
  }

  Widget _buildCancelledNote(SearchJob job) {
    final text = job.found > 0
        ? 'Search cancelled — showing ${job.found} of ${job.limit} images.'
        : 'Search cancelled.';
    return Container(
      margin: const EdgeInsets.only(top: 12),
      padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 10),
      decoration: BoxDecoration(
        color: Palette.surface,
        borderRadius: BorderRadius.circular(16),
        border: Border.all(color: Palette.outline),
      ),
      child: Row(
        children: [
          const Icon(
            Icons.pause_circle_outline_rounded,
            color: Colors.white54,
            size: 18,
          ),
          const SizedBox(width: 8),
          Expanded(
            child: Text(
              text,
              style: const TextStyle(color: Colors.white70, fontSize: 12.5),
            ),
          ),
        ],
      ),
    );
  }

  Widget _buildResultsHeader(SearchJob job) {
    final count = job.images.length;
    return Padding(
      padding: const EdgeInsets.only(top: 14, bottom: 2),
      child: Row(
        crossAxisAlignment: CrossAxisAlignment.end,
        children: [
          Expanded(
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Text(
                  '$count ${count == 1 ? 'image' : 'images'}',
                  style: const TextStyle(
                    fontSize: 17,
                    fontWeight: FontWeight.w700,
                  ),
                ),
                const SizedBox(height: 2),
                Text(
                  '${engineLabel(job.engine)} · "${job.query}"',
                  maxLines: 1,
                  overflow: TextOverflow.ellipsis,
                  style: const TextStyle(color: Colors.white54, fontSize: 12),
                ),
              ],
            ),
          ),
          TextButton.icon(
            onPressed: _clearResults,
            icon: const Icon(Icons.close_rounded, size: 16),
            label: const Text('Clear'),
          ),
        ],
      ),
    );
  }

  Widget _buildIntro() {
    return Padding(
      padding: const EdgeInsets.fromLTRB(24, 26, 24, 32),
      child: Column(
        children: [
          const LogoMark(size: 64),
          const SizedBox(height: 16),
          const Text(
            'What are you looking for?',
            textAlign: TextAlign.center,
            style: TextStyle(fontSize: 19, fontWeight: FontWeight.w800),
          ),
          const SizedBox(height: 8),
          const Text(
            'Search Bing or Baidu for images, preview them full screen, and save the ones you like to your collection.',
            textAlign: TextAlign.center,
            style: TextStyle(color: Colors.white60, fontSize: 13, height: 1.45),
          ),
          const SizedBox(height: 22),
          const Text(
            'TRY ONE OF THESE',
            style: TextStyle(
              color: Colors.white38,
              fontSize: 11,
              fontWeight: FontWeight.w700,
              letterSpacing: 1.1,
            ),
          ),
          const SizedBox(height: 10),
          Wrap(
            spacing: 8,
            runSpacing: 8,
            alignment: WrapAlignment.center,
            children: [
              for (final suggestion in _suggestions)
                ActionChip(
                  label: Text(suggestion),
                  onPressed: () => _submit(suggestion),
                  backgroundColor: Palette.surfaceHigh,
                  side: const BorderSide(color: Palette.outline),
                  labelStyle: const TextStyle(
                    fontSize: 12.5,
                    color: Colors.white70,
                    fontWeight: FontWeight.w600,
                  ),
                ),
            ],
          ),
        ],
      ),
    );
  }
}

class _SearchTile extends StatelessWidget {
  const _SearchTile({
    required this.api,
    required this.job,
    required this.image,
    required this.onTap,
  });

  final PicPocketApi api;
  final SearchJob job;
  final SearchImage image;
  final VoidCallback onTap;

  @override
  Widget build(BuildContext context) {
    return ClipRRect(
      borderRadius: BorderRadius.circular(14),
      child: Material(
        color: Palette.surfaceHigh,
        child: InkWell(
          onTap: onTap,
          child: Stack(
            fit: StackFit.expand,
            children: [
              Hero(
                tag: 'search-${job.id}-${image.index}',
                child: Image.network(
                  api.searchImageUrl(job.id, image.index),
                  headers: api.imageHeaders,
                  fit: BoxFit.cover,
                  gaplessPlayback: true,
                  loadingBuilder: (context, child, progress) =>
                      progress == null ? child : const TilePlaceholder(),
                  errorBuilder: (context, error, stackTrace) =>
                      const TileError(),
                ),
              ),
              if (image.saved)
                Positioned(
                  top: 6,
                  right: 6,
                  child: Container(
                    padding: const EdgeInsets.all(4),
                    decoration: BoxDecoration(
                      color: Colors.black.withValues(alpha: 0.62),
                      shape: BoxShape.circle,
                    ),
                    child: const Icon(
                      Icons.bookmark_rounded,
                      size: 14,
                      color: Palette.accent,
                    ),
                  ),
                ),
            ],
          ),
        ),
      ),
    );
  }
}
