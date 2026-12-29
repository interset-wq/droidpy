import 'dart:async';

import 'package:flutter/services.dart';
import 'package:material_ui/material_ui.dart';

import 'api.dart';
import 'collection_tab.dart';
import 'discover_tab.dart';
import 'format.dart';
import 'palette.dart';
import 'widgets.dart';

const MethodChannel _channel = MethodChannel(
  'io.github.intersetwq.picpocket/native',
);

void main() {
  WidgetsFlutterBinding.ensureInitialized();
  runApp(const PicPocketApp());
}

class PicPocketApp extends StatelessWidget {
  const PicPocketApp({super.key});

  @override
  Widget build(BuildContext context) {
    final base = ColorScheme.fromSeed(
      seedColor: Palette.accent,
      brightness: Brightness.dark,
    );
    final scheme = base.copyWith(
      primary: Palette.accent,
      onPrimary: const Color(0xFF04211D),
      secondary: Palette.coral,
      onSecondary: const Color(0xFF2B1108),
      surface: Palette.surface,
      surfaceContainer: Palette.surfaceHigh,
      surfaceContainerHigh: Palette.surfaceTop,
      surfaceContainerHighest: const Color(0xFF243545),
      outline: Palette.outline,
      error: Palette.danger,
    );
    return MaterialApp(
      title: 'PicPocket',
      debugShowCheckedModeBanner: false,
      themeMode: ThemeMode.dark,
      theme: ThemeData(
        useMaterial3: true,
        brightness: Brightness.dark,
        colorScheme: scheme,
        scaffoldBackgroundColor: Palette.background,
        appBarTheme: const AppBarTheme(
          backgroundColor: Colors.transparent,
          elevation: 0,
          scrolledUnderElevation: 0,
        ),
        navigationBarTheme: NavigationBarThemeData(
          backgroundColor: Palette.surface,
          indicatorColor: Palette.accent.withValues(alpha: 0.16),
          height: 68,
          labelTextStyle: WidgetStateProperty.resolveWith(
            (states) => TextStyle(
              fontSize: 12,
              fontWeight: states.contains(WidgetState.selected)
                  ? FontWeight.w700
                  : FontWeight.w500,
              color: states.contains(WidgetState.selected)
                  ? Colors.white
                  : Colors.white60,
            ),
          ),
          iconTheme: WidgetStateProperty.resolveWith(
            (states) => IconThemeData(
              color: states.contains(WidgetState.selected)
                  ? Palette.accent
                  : Colors.white60,
            ),
          ),
        ),
        snackBarTheme: const SnackBarThemeData(
          behavior: SnackBarBehavior.floating,
        ),
        filledButtonTheme: FilledButtonThemeData(
          style: FilledButton.styleFrom(
            minimumSize: const Size.fromHeight(52),
            shape: RoundedRectangleBorder(
              borderRadius: BorderRadius.circular(16),
            ),
            textStyle: const TextStyle(
              fontSize: 15,
              fontWeight: FontWeight.w700,
            ),
          ),
        ),
        inputDecorationTheme: InputDecorationTheme(
          filled: true,
          fillColor: Palette.surfaceHigh,
          hintStyle: const TextStyle(color: Colors.white38),
          contentPadding: const EdgeInsets.symmetric(
            horizontal: 16,
            vertical: 17,
          ),
          border: OutlineInputBorder(
            borderRadius: BorderRadius.circular(16),
            borderSide: const BorderSide(color: Palette.outline),
          ),
          enabledBorder: OutlineInputBorder(
            borderRadius: BorderRadius.circular(16),
            borderSide: const BorderSide(color: Palette.outline),
          ),
          focusedBorder: OutlineInputBorder(
            borderRadius: BorderRadius.circular(16),
            borderSide: const BorderSide(color: Palette.accent, width: 1.4),
          ),
        ),
        dialogTheme: const DialogThemeData(
          backgroundColor: Palette.surfaceTop,
          shape: RoundedRectangleBorder(
            borderRadius: BorderRadius.all(Radius.circular(22)),
          ),
        ),
        bottomSheetTheme: const BottomSheetThemeData(
          backgroundColor: Palette.surface,
          shape: RoundedRectangleBorder(
            borderRadius: BorderRadius.vertical(top: Radius.circular(24)),
          ),
        ),
      ),
      home: const _BootstrapGate(),
    );
  }
}

class CoreSession {
  const CoreSession({required this.api, required this.health});

  final PicPocketApi api;
  final CoreHealth health;
}

class _BootstrapGate extends StatefulWidget {
  const _BootstrapGate();

  @override
  State<_BootstrapGate> createState() => _BootstrapGateState();
}

class _BootstrapGateState extends State<_BootstrapGate> {
  CoreSession? _session;
  Object? _error;
  bool _loading = true;

  @override
  void initState() {
    super.initState();
    _boot();
  }

  Future<void> _boot() async {
    setState(() {
      _loading = true;
      _error = null;
    });
    PicPocketApi? api;
    try {
      final result = await _channel.invokeMapMethod<String, dynamic>(
        'startCore',
      );
      if (result == null) {
        throw StateError('The native bridge returned no data.');
      }
      final port = (result['port'] as num).toInt();
      final token = result['token'] as String;
      api = PicPocketApi(port: port, token: token);
      final health = await api.health();
      if (!mounted) {
        api.close();
        return;
      }
      setState(() {
        _session = CoreSession(api: api!, health: health);
        _loading = false;
      });
    } catch (error) {
      api?.close();
      if (!mounted) return;
      setState(() {
        _error = error;
        _loading = false;
      });
    }
  }

  @override
  Widget build(BuildContext context) {
    final session = _session;
    if (session != null) return HomeShell(session: session);
    if (_loading) return const _BootView();
    return _BootErrorView(error: _error, onRetry: _boot);
  }
}

class _BootView extends StatelessWidget {
  const _BootView();

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      body: Container(
        decoration: const BoxDecoration(
          gradient: LinearGradient(
            begin: Alignment.topLeft,
            end: Alignment.bottomRight,
            colors: [Color(0xFF0F2A33), Palette.background],
          ),
        ),
        child: Center(
          child: Padding(
            padding: const EdgeInsets.all(32),
            child: Column(
              mainAxisSize: MainAxisSize.min,
              children: [
                const LogoMark(size: 88),
                const SizedBox(height: 22),
                const Text(
                  'PicPocket',
                  style: TextStyle(
                    fontSize: 30,
                    fontWeight: FontWeight.w800,
                    letterSpacing: -0.4,
                  ),
                ),
                const SizedBox(height: 6),
                const Text(
                  'Image search in your pocket',
                  style: TextStyle(color: Colors.white54, fontSize: 13.5),
                ),
                const SizedBox(height: 30),
                const SizedBox(
                  width: 26,
                  height: 26,
                  child: CircularProgressIndicator(strokeWidth: 2.4),
                ),
                const SizedBox(height: 14),
                const Text(
                  'Starting the image engine…',
                  style: TextStyle(color: Colors.white54, fontSize: 13),
                ),
              ],
            ),
          ),
        ),
      ),
    );
  }
}

class _BootErrorView extends StatelessWidget {
  const _BootErrorView({required this.error, required this.onRetry});

  final Object? error;
  final VoidCallback onRetry;

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      body: SafeArea(
        child: Center(
          child: SingleChildScrollView(
            padding: const EdgeInsets.all(28),
            child: Column(
              mainAxisSize: MainAxisSize.min,
              children: [
                Container(
                  width: 76,
                  height: 76,
                  decoration: BoxDecoration(
                    color: Palette.surfaceHigh,
                    shape: BoxShape.circle,
                    border: Border.all(color: Palette.outline),
                  ),
                  child: const Icon(
                    Icons.cloud_off_rounded,
                    size: 34,
                    color: Palette.danger,
                  ),
                ),
                const SizedBox(height: 20),
                const Text(
                  "Couldn't start the engine",
                  textAlign: TextAlign.center,
                  style: TextStyle(fontSize: 20, fontWeight: FontWeight.w800),
                ),
                const SizedBox(height: 10),
                Text(
                  error?.toString() ?? 'Unknown error',
                  textAlign: TextAlign.center,
                  style: const TextStyle(
                    color: Colors.white60,
                    fontSize: 13,
                    height: 1.4,
                  ),
                ),
                const SizedBox(height: 22),
                FilledButton(
                  style: FilledButton.styleFrom(
                    minimumSize: const Size(180, 48),
                    padding: const EdgeInsets.symmetric(horizontal: 22),
                  ),
                  onPressed: onRetry,
                  child: const Text('Try again'),
                ),
              ],
            ),
          ),
        ),
      ),
    );
  }
}

class HomeShell extends StatefulWidget {
  const HomeShell({super.key, required this.session});

  final CoreSession session;

  @override
  State<HomeShell> createState() => _HomeShellState();
}

class _HomeShellState extends State<HomeShell> {
  int _index = 0;
  final ValueNotifier<int> _libraryRevision = ValueNotifier<int>(0);

  @override
  void dispose() {
    _libraryRevision.dispose();
    super.dispose();
  }

  void _select(int index) {
    if (index == 1) _libraryRevision.value++;
    setState(() => _index = index);
  }

  void _showAbout() {
    showModalBottomSheet<void>(
      context: context,
      isScrollControlled: true,
      useSafeArea: true,
      showDragHandle: true,
      backgroundColor: Palette.surface,
      builder: (_) => _AboutSheet(health: widget.session.health),
    );
  }

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      appBar: AppBar(
        titleSpacing: 16,
        title: const Row(
          children: [
            LogoMark(size: 36),
            SizedBox(width: 10),
            Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              mainAxisSize: MainAxisSize.min,
              children: [
                Text(
                  'PicPocket',
                  style: TextStyle(
                    fontSize: 19,
                    fontWeight: FontWeight.w800,
                    letterSpacing: -0.2,
                  ),
                ),
                Text(
                  'icrawler in your pocket',
                  style: TextStyle(
                    fontSize: 11.5,
                    color: Colors.white54,
                    fontWeight: FontWeight.w500,
                  ),
                ),
              ],
            ),
          ],
        ),
        actions: [
          IconButton(
            tooltip: 'About',
            onPressed: _showAbout,
            icon: const Icon(Icons.info_outline_rounded),
          ),
        ],
      ),
      body: IndexedStack(
        index: _index,
        children: [
          DiscoverTab(
            api: widget.session.api,
            libraryRevision: _libraryRevision,
          ),
          CollectionTab(
            api: widget.session.api,
            libraryRevision: _libraryRevision,
            onBrowse: () => _select(0),
          ),
        ],
      ),
      bottomNavigationBar: NavigationBar(
        selectedIndex: _index,
        onDestinationSelected: _select,
        destinations: const [
          NavigationDestination(
            icon: Icon(Icons.explore_outlined),
            selectedIcon: Icon(Icons.explore_rounded),
            label: 'Discover',
          ),
          NavigationDestination(
            icon: Icon(Icons.bookmarks_outlined),
            selectedIcon: Icon(Icons.bookmarks_rounded),
            label: 'Collection',
          ),
        ],
      ),
    );
  }
}

class _AboutSheet extends StatelessWidget {
  const _AboutSheet({required this.health});

  final CoreHealth health;

  @override
  Widget build(BuildContext context) {
    final engines = health.engines.isEmpty
        ? 'unknown'
        : health.engines.map(engineLabel).join(', ');
    return SingleChildScrollView(
      padding: const EdgeInsets.fromLTRB(22, 0, 22, 24),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          const Row(
            children: [
              LogoMark(size: 52),
              SizedBox(width: 14),
              Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Text(
                    'PicPocket',
                    style: TextStyle(fontSize: 22, fontWeight: FontWeight.w800),
                  ),
                  SizedBox(height: 2),
                  Text(
                    'Version 0.1.0',
                    style: TextStyle(color: Colors.white54, fontSize: 12),
                  ),
                ],
              ),
            ],
          ),
          const SizedBox(height: 18),
          _InfoRow(
            label: 'Engine core',
            value: 'icrawler_core ${health.version}',
          ),
          _InfoRow(
            label: 'icrawler',
            value: health.icrawler.isEmpty ? 'unknown' : health.icrawler,
          ),
          _InfoRow(label: 'Python', value: health.python),
          _InfoRow(label: 'Search engines', value: engines),
          _InfoRow(
            label: 'Max results',
            value: '${health.maxLimit} per search',
          ),
          const SizedBox(height: 14),
          Container(height: 1, color: Palette.outline),
          const SizedBox(height: 14),
          const Text(
            'About',
            style: TextStyle(fontSize: 14, fontWeight: FontWeight.w700),
          ),
          const SizedBox(height: 6),
          const Text(
            'PicPocket is a demo app for pymobile: a Python service core runs on-device in CPython and is wrapped in a self-contained Android AAR. Image search and fetching use the icrawler library.',
            style: TextStyle(color: Colors.white70, fontSize: 13, height: 1.45),
          ),
          const SizedBox(height: 14),
          const Text(
            'Notes',
            style: TextStyle(fontSize: 14, fontWeight: FontWeight.w700),
          ),
          const SizedBox(height: 6),
          const Text(
            '• Results come from public Bing and Baidu image search pages; availability and image quality vary.\n'
            '• Bing results are JPEG-only in icrawler 0.6.10.\n'
            "• Saved images live in the app's private storage; use Share to send a copy elsewhere.\n"
            '• Respect copyright and each site\'s terms when saving or sharing images.',
            style: TextStyle(color: Colors.white70, fontSize: 13, height: 1.45),
          ),
          const SizedBox(height: 20),
          SizedBox(
            width: double.infinity,
            child: FilledButton(
              onPressed: () => Navigator.of(context).pop(),
              child: const Text('Close'),
            ),
          ),
        ],
      ),
    );
  }
}

class _InfoRow extends StatelessWidget {
  const _InfoRow({required this.label, required this.value});

  final String label;
  final String value;

  @override
  Widget build(BuildContext context) {
    return Padding(
      padding: const EdgeInsets.symmetric(vertical: 5),
      child: Row(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          SizedBox(
            width: 128,
            child: Text(
              label,
              style: const TextStyle(color: Colors.white54, fontSize: 13),
            ),
          ),
          Expanded(
            child: Text(
              value,
              style: const TextStyle(
                color: Colors.white,
                fontSize: 13,
                fontWeight: FontWeight.w600,
              ),
            ),
          ),
        ],
      ),
    );
  }
}
