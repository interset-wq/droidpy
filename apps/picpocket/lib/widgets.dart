import 'package:material_ui/material_ui.dart';

import 'palette.dart';

/// Placeholder shown while a grid thumbnail is still loading.
class TilePlaceholder extends StatelessWidget {
  const TilePlaceholder({super.key});

  @override
  Widget build(BuildContext context) {
    return Container(
      color: Palette.surfaceHigh,
      alignment: Alignment.center,
      child: const SizedBox(
        width: 18,
        height: 18,
        child: CircularProgressIndicator(strokeWidth: 2, color: Colors.white24),
      ),
    );
  }
}

/// Placeholder shown when a thumbnail cannot be loaded.
class TileError extends StatelessWidget {
  const TileError({super.key});

  @override
  Widget build(BuildContext context) {
    return Container(
      color: Palette.surfaceHigh,
      alignment: Alignment.center,
      child: const Icon(
        Icons.broken_image_outlined,
        color: Colors.white24,
        size: 22,
      ),
    );
  }
}

/// Small rounded-square app mark (gradient with a gallery glyph).
class LogoMark extends StatelessWidget {
  const LogoMark({super.key, this.size = 36});

  final double size;

  @override
  Widget build(BuildContext context) {
    return Container(
      width: size,
      height: size,
      decoration: BoxDecoration(
        borderRadius: BorderRadius.circular(size * 0.28),
        gradient: const LinearGradient(
          begin: Alignment.topLeft,
          end: Alignment.bottomRight,
          colors: [Palette.accent, Palette.accentBlue],
        ),
      ),
      alignment: Alignment.center,
      child: Icon(
        Icons.photo_library_rounded,
        color: Colors.white,
        size: size * 0.56,
      ),
    );
  }
}
