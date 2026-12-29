import 'package:material_ui/material_ui.dart';

import 'api.dart';
import 'format.dart';
import 'palette.dart';
import 'viewer_page.dart';
import 'widgets.dart';

class CollectionTab extends StatefulWidget {
  const CollectionTab({
    super.key,
    required this.api,
    required this.libraryRevision,
    this.onBrowse,
  });

  final PicPocketApi api;
  final ValueNotifier<int> libraryRevision;
  final VoidCallback? onBrowse;

  @override
  State<CollectionTab> createState() => _CollectionTabState();
}

class _CollectionTabState extends State<CollectionTab> {
  List<LibraryItem>? _items;
  bool _loading = true;
  String? _error;
  int _loadToken = 0;

  @override
  void initState() {
    super.initState();
    widget.libraryRevision.addListener(_onRevision);
    _load();
  }

  @override
  void dispose() {
    widget.libraryRevision.removeListener(_onRevision);
    super.dispose();
  }

  void _onRevision() {
    _load(silent: true);
  }

  Future<void> _load({bool silent = false}) async {
    final token = ++_loadToken;
    if (!silent) {
      setState(() {
        _loading = true;
        _error = null;
      });
    }
    try {
      final items = await widget.api.library();
      if (!mounted || token != _loadToken) return;
      setState(() {
        _items = items;
        _loading = false;
        _error = null;
      });
    } on ApiException catch (error) {
      if (!mounted || token != _loadToken) return;
      setState(() {
        _loading = false;
        _error = error.message;
      });
    } catch (_) {
      if (!mounted || token != _loadToken) return;
      setState(() {
        _loading = false;
        _error = 'Could not load your collection.';
      });
    }
  }

  Future<void> _openItem(LibraryItem item) async {
    final removed = await Navigator.of(context).push<bool>(
      MaterialPageRoute<bool>(
        builder: (_) => ViewerPage(
          api: widget.api,
          item: item,
          libraryRevision: widget.libraryRevision,
        ),
      ),
    );
    if (removed == true && mounted) {
      ScaffoldMessenger.of(
        context,
      ).showSnackBar(const SnackBar(content: Text('Removed from collection')));
    }
  }

  @override
  Widget build(BuildContext context) {
    final items = _items;
    if (items == null) {
      if (_loading) {
        return const Center(child: CircularProgressIndicator());
      }
      return _MessagePanel(
        icon: Icons.cloud_off_rounded,
        title: "Couldn't load your collection",
        message: _error ?? 'Something went wrong.',
        actionLabel: 'Retry',
        onAction: _load,
      );
    }
    if (items.isEmpty) {
      if (_error != null) {
        return _MessagePanel(
          icon: Icons.cloud_off_rounded,
          title: "Couldn't refresh your collection",
          message: _error!,
          actionLabel: 'Retry',
          onAction: _load,
        );
      }
      return _MessagePanel(
        icon: Icons.bookmarks_outlined,
        title: 'Nothing saved yet',
        message: 'Find something you like on the Discover tab and tap the bookmark to keep it here.',
        actionLabel: widget.onBrowse == null ? null : 'Discover images',
        onAction: widget.onBrowse,
      );
    }
    final count = items.length;
    return CustomScrollView(
      slivers: [
        SliverPadding(
          padding: const EdgeInsets.fromLTRB(16, 14, 16, 4),
          sliver: SliverToBoxAdapter(
            child: Row(
              crossAxisAlignment: CrossAxisAlignment.end,
              children: [
                Expanded(
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      Text(
                        '$count saved ${count == 1 ? 'image' : 'images'}',
                        style: const TextStyle(
                          fontSize: 17,
                          fontWeight: FontWeight.w700,
                        ),
                      ),
                      const SizedBox(height: 3),
                      Text(
                        _error == null
                            ? 'Stored privately on this device'
                            : 'Showing cached list · ${_error!}',
                        maxLines: 2,
                        overflow: TextOverflow.ellipsis,
                        style: const TextStyle(
                          color: Colors.white54,
                          fontSize: 12,
                        ),
                      ),
                    ],
                  ),
                ),
                if (_error != null)
                  TextButton(
                    onPressed: () => _load(silent: true),
                    child: const Text('Retry'),
                  ),
              ],
            ),
          ),
        ),
        SliverPadding(
          padding: const EdgeInsets.fromLTRB(16, 10, 16, 28),
          sliver: SliverGrid(
            gridDelegate: const SliverGridDelegateWithFixedCrossAxisCount(
              crossAxisCount: 3,
              mainAxisSpacing: 6,
              crossAxisSpacing: 6,
            ),
            delegate: SliverChildBuilderDelegate((context, position) {
              final item = items[position];
              return _LibraryTile(
                api: widget.api,
                item: item,
                onTap: () => _openItem(item),
              );
            }, childCount: items.length),
          ),
        ),
      ],
    );
  }
}

class _LibraryTile extends StatelessWidget {
  const _LibraryTile({
    required this.api,
    required this.item,
    required this.onTap,
  });

  final PicPocketApi api;
  final LibraryItem item;
  final VoidCallback onTap;

  @override
  Widget build(BuildContext context) {
    final dims = formatDims(item.width, item.height);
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
                tag: 'library-${item.id}',
                child: Image.network(
                  api.libraryImageUrl(item.id),
                  headers: api.imageHeaders,
                  fit: BoxFit.cover,
                  gaplessPlayback: true,
                  loadingBuilder: (context, child, progress) =>
                      progress == null ? child : const TilePlaceholder(),
                  errorBuilder: (context, error, stackTrace) =>
                      const TileError(),
                ),
              ),
              if (dims.isNotEmpty)
                Positioned(
                  left: 6,
                  bottom: 6,
                  child: Container(
                    padding: const EdgeInsets.symmetric(
                      horizontal: 6,
                      vertical: 3,
                    ),
                    decoration: BoxDecoration(
                      color: Colors.black.withValues(alpha: 0.58),
                      borderRadius: BorderRadius.circular(8),
                    ),
                    child: Text(
                      dims,
                      style: const TextStyle(
                        color: Colors.white,
                        fontSize: 10,
                        fontWeight: FontWeight.w600,
                      ),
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

class _MessagePanel extends StatelessWidget {
  const _MessagePanel({
    required this.icon,
    required this.title,
    required this.message,
    this.actionLabel,
    this.onAction,
  });

  final IconData icon;
  final String title;
  final String message;
  final String? actionLabel;
  final VoidCallback? onAction;

  @override
  Widget build(BuildContext context) {
    return ListView(
      padding: const EdgeInsets.fromLTRB(28, 70, 28, 32),
      children: [
        Center(
          child: Container(
            width: 76,
            height: 76,
            decoration: BoxDecoration(
              color: Palette.surfaceHigh,
              shape: BoxShape.circle,
              border: Border.all(color: Palette.outline),
            ),
            alignment: Alignment.center,
            child: Icon(icon, size: 34, color: Palette.accent),
          ),
        ),
        const SizedBox(height: 18),
        Text(
          title,
          textAlign: TextAlign.center,
          style: const TextStyle(fontSize: 19, fontWeight: FontWeight.w800),
        ),
        const SizedBox(height: 8),
        Text(
          message,
          textAlign: TextAlign.center,
          style: const TextStyle(
            color: Colors.white60,
            fontSize: 13,
            height: 1.45,
          ),
        ),
        if (actionLabel != null && onAction != null) ...[
          const SizedBox(height: 22),
          Center(
            child: FilledButton(
              style: FilledButton.styleFrom(
                minimumSize: const Size(180, 48),
                padding: const EdgeInsets.symmetric(horizontal: 22),
              ),
              onPressed: onAction,
              child: Text(actionLabel!),
            ),
          ),
        ],
      ],
    );
  }
}
