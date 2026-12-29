import 'dart:async';

import 'package:flutter/services.dart';
import 'package:material_ui/material_ui.dart';

import 'api.dart';
import 'format.dart';
import 'native.dart';
import 'palette.dart';

/// Full-screen image preview with pinch-to-zoom.
///
/// Search results can be saved to the collection; saved images can be shared
/// or removed.
class ViewerPage extends StatefulWidget {
  const ViewerPage({
    super.key,
    required this.api,
    required this.libraryRevision,
    this.job,
    this.image,
    this.item,
    this.onSaved,
    this.onRemoved,
  });

  final PicPocketApi api;
  final SearchJob? job;
  final SearchImage? image;
  final LibraryItem? item;
  final ValueNotifier<int> libraryRevision;
  final ValueChanged<SearchImage>? onSaved;
  final VoidCallback? onRemoved;

  bool get fromLibrary => item != null;

  @override
  State<ViewerPage> createState() => _ViewerPageState();
}

class _ViewerPageState extends State<ViewerPage> {
  late bool _saved;
  bool _saving = false;
  bool _removing = false;

  @override
  void initState() {
    super.initState();
    _saved = widget.fromLibrary || (widget.image?.saved ?? false);
  }

  String get _imageUrl => widget.fromLibrary
      ? widget.api.libraryImageUrl(widget.item!.id)
      : widget.api.searchImageUrl(widget.job!.id, widget.image!.index);

  String get _heroTag => widget.fromLibrary
      ? 'library-${widget.item!.id}'
      : 'search-${widget.job!.id}-${widget.image!.index}';

  String get _title {
    if (widget.fromLibrary) {
      final item = widget.item!;
      return item.title.isEmpty ? item.query : item.title;
    }
    return widget.job!.query;
  }

  String get _subtitle {
    if (widget.fromLibrary) {
      final item = widget.item!;
      final parts = <String>[
        if (item.engine.isNotEmpty) engineLabel(item.engine),
        if (formatDims(item.width, item.height).isNotEmpty)
          formatDims(item.width, item.height),
        if (formatBytes(item.bytes).isNotEmpty) formatBytes(item.bytes),
        if (relativeTime(item.createdAt).isNotEmpty)
          'saved ${relativeTime(item.createdAt)}',
      ];
      return parts.join(' · ');
    }
    final image = widget.image!;
    final parts = <String>[
      engineLabel(widget.job!.engine),
      if (formatDims(image.width, image.height).isNotEmpty)
        formatDims(image.width, image.height),
      if (formatBytes(image.bytes).isNotEmpty) formatBytes(image.bytes),
    ];
    return parts.join(' · ');
  }

  void _showMessage(String message) {
    if (!mounted) return;
    ScaffoldMessenger.of(context)
        .showSnackBar(SnackBar(content: Text(message)));
  }

  Future<void> _save() async {
    if (_saving || _saved) return;
    final job = widget.job;
    final image = widget.image;
    if (job == null || image == null) return;
    setState(() => _saving = true);
    try {
      await widget.api.saveToLibrary(jobId: job.id, index: image.index);
      if (!mounted) return;
      setState(() {
        _saving = false;
        _saved = true;
      });
      widget.libraryRevision.value++;
      widget.onSaved?.call(image);
      _showMessage('Saved to collection');
    } on ApiException catch (error) {
      if (!mounted) return;
      setState(() => _saving = false);
      _showMessage('Could not save: ${error.message}');
    } catch (_) {
      if (!mounted) return;
      setState(() => _saving = false);
      _showMessage('Could not save this image.');
    }
  }

  Future<void> _share() async {
    final item = widget.item;
    if (item == null) return;
    try {
      await shareImageFile(name: item.name, mime: item.mime, title: _title);
    } on PlatformException catch (error) {
      _showMessage(error.message ?? 'Could not share this image.');
    } catch (_) {
      _showMessage('Could not share this image.');
    }
  }

  Future<void> _remove() async {
    final item = widget.item;
    if (item == null || _removing) return;
    final confirmed = await showDialog<bool>(
      context: context,
      builder: (context) => AlertDialog(
        title: const Text('Remove saved image?'),
        content: const Text(
          "This deletes the copy stored in PicPocket's collection.",
        ),
        actions: [
          TextButton(
            onPressed: () => Navigator.of(context).pop(false),
            child: const Text('Cancel'),
          ),
          FilledButton(
            style: FilledButton.styleFrom(
              backgroundColor: Palette.danger,
              foregroundColor: Colors.white,
              minimumSize: const Size(88, 44),
            ),
            onPressed: () => Navigator.of(context).pop(true),
            child: const Text('Remove'),
          ),
        ],
      ),
    );
    if (confirmed != true || !mounted) return;
    setState(() => _removing = true);
    try {
      await widget.api.deleteItem(item.id);
      if (!mounted) return;
      widget.libraryRevision.value++;
      widget.onRemoved?.call();
      Navigator.of(context).pop(true);
    } on ApiException catch (error) {
      if (!mounted) return;
      setState(() => _removing = false);
      _showMessage('Could not remove: ${error.message}');
    } catch (_) {
      if (!mounted) return;
      setState(() => _removing = false);
      _showMessage('Could not remove this image.');
    }
  }

  List<Widget> _actions() {
    final buttonStyle = IconButton.styleFrom(
      backgroundColor: Colors.black.withValues(alpha: 0.34),
    );
    if (widget.fromLibrary) {
      return [
        IconButton(
          tooltip: 'Share',
          onPressed: _removing ? null : _share,
          icon: const Icon(Icons.ios_share_rounded, color: Colors.white),
          style: buttonStyle,
        ),
        const SizedBox(width: 6),
        IconButton(
          tooltip: 'Remove from collection',
          onPressed: _removing ? null : _remove,
          icon: _removing
              ? const SizedBox(
                  width: 20,
                  height: 20,
                  child: CircularProgressIndicator(
                    strokeWidth: 2,
                    color: Colors.white,
                  ),
                )
              : const Icon(Icons.delete_outline_rounded, color: Colors.white),
          style: buttonStyle,
        ),
      ];
    }
    return [
      IconButton(
        tooltip: _saved ? 'Saved to collection' : 'Save to collection',
        onPressed: (_saved || _saving) ? null : _save,
        icon: _saving
            ? const SizedBox(
                width: 20,
                height: 20,
                child: CircularProgressIndicator(
                  strokeWidth: 2,
                  color: Colors.white,
                ),
              )
            : Icon(
                _saved ? Icons.bookmark_rounded : Icons.bookmark_add_outlined,
                color: _saved ? Palette.accent : Colors.white,
              ),
        style: buttonStyle,
      ),
    ];
  }

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      backgroundColor: Colors.black,
      body: Stack(
        fit: StackFit.expand,
        children: [
          Hero(
            tag: _heroTag,
            child: InteractiveViewer(
              minScale: 1,
              maxScale: 6,
              child: SizedBox.expand(
                child: Image.network(
                  _imageUrl,
                  headers: widget.api.imageHeaders,
                  fit: BoxFit.contain,
                  gaplessPlayback: true,
                  loadingBuilder: (context, child, progress) {
                    if (progress == null) return child;
                    return const Center(
                      child: SizedBox(
                        width: 30,
                        height: 30,
                        child: CircularProgressIndicator(strokeWidth: 2.4),
                      ),
                    );
                  },
                  errorBuilder: (context, error, stackTrace) => const Center(
                    child: Column(
                      mainAxisSize: MainAxisSize.min,
                      children: [
                        Icon(
                          Icons.broken_image_outlined,
                          size: 56,
                          color: Colors.white24,
                        ),
                        SizedBox(height: 12),
                        Text(
                          'Could not load this image.',
                          style: TextStyle(color: Colors.white60),
                        ),
                      ],
                    ),
                  ),
                ),
              ),
            ),
          ),
          Positioned(
            top: 0,
            left: 0,
            right: 0,
            child: Container(
              decoration: BoxDecoration(
                gradient: LinearGradient(
                  begin: Alignment.topCenter,
                  end: Alignment.bottomCenter,
                  colors: [
                    Colors.black.withValues(alpha: 0.62),
                    Colors.transparent,
                  ],
                ),
              ),
              child: SafeArea(
                bottom: false,
                child: Padding(
                  padding: const EdgeInsets.symmetric(
                    horizontal: 8,
                    vertical: 4,
                  ),
                  child: Row(
                    children: [
                      IconButton(
                        tooltip: 'Back',
                        onPressed: () => Navigator.of(context).maybePop(),
                        icon: const Icon(
                          Icons.arrow_back_rounded,
                          color: Colors.white,
                        ),
                        style: IconButton.styleFrom(
                          backgroundColor: Colors.black.withValues(alpha: 0.34),
                        ),
                      ),
                      const Spacer(),
                      ..._actions(),
                    ],
                  ),
                ),
              ),
            ),
          ),
          Positioned(
            left: 0,
            right: 0,
            bottom: 0,
            child: Container(
              padding: const EdgeInsets.fromLTRB(20, 44, 20, 14),
              decoration: BoxDecoration(
                gradient: LinearGradient(
                  begin: Alignment.topCenter,
                  end: Alignment.bottomCenter,
                  colors: [
                    Colors.transparent,
                    Colors.black.withValues(alpha: 0.88),
                  ],
                ),
              ),
              child: SafeArea(
                top: false,
                child: Column(
                  mainAxisSize: MainAxisSize.min,
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Text(
                      _title,
                      maxLines: 2,
                      overflow: TextOverflow.ellipsis,
                      style: const TextStyle(
                        color: Colors.white,
                        fontSize: 17,
                        fontWeight: FontWeight.w700,
                      ),
                    ),
                    if (_subtitle.isNotEmpty)
                      Padding(
                        padding: const EdgeInsets.only(top: 4),
                        child: Text(
                          _subtitle,
                          style: const TextStyle(
                            color: Colors.white70,
                            fontSize: 12.5,
                          ),
                        ),
                      ),
                    if (!widget.fromLibrary && !_saved)
                      const Padding(
                        padding: EdgeInsets.only(top: 8),
                        child: Row(
                          children: [
                            Icon(
                              Icons.bookmark_add_outlined,
                              size: 14,
                              color: Colors.white54,
                            ),
                            SizedBox(width: 6),
                            Expanded(
                              child: Text(
                                'Tap the bookmark to keep this image in your collection.',
                                style: TextStyle(
                                  color: Colors.white54,
                                  fontSize: 12,
                                ),
                              ),
                            ),
                          ],
                        ),
                      ),
                  ],
                ),
              ),
            ),
          ),
        ],
      ),
    );
  }
}
