String formatBytes(int? bytes) {
  if (bytes == null || bytes <= 0) return '';
  if (bytes < 1024) return '$bytes B';
  const units = ['KB', 'MB', 'GB', 'TB'];
  var value = bytes / 1024;
  var unit = 0;
  while (value >= 1024 && unit < units.length - 1) {
    value /= 1024;
    unit++;
  }
  final digits = value >= 100 ? 0 : 1;
  return '${value.toStringAsFixed(digits)} ${units[unit]}';
}

String formatDims(int? width, int? height) {
  if (width == null || height == null || width <= 0 || height <= 0) return '';
  return '$width × $height';
}

String engineLabel(String engine) {
  switch (engine.toLowerCase()) {
    case 'bing':
      return 'Bing';
    case 'baidu':
      return 'Baidu';
    default:
      if (engine.isEmpty) return 'Unknown';
      return engine[0].toUpperCase() + engine.substring(1);
  }
}

String relativeTime(int createdAt, {DateTime? now}) {
  if (createdAt <= 0) return '';
  final current = now ?? DateTime.now();
  final seconds = current.millisecondsSinceEpoch ~/ 1000 - createdAt;
  if (seconds < 60) return 'just now';
  if (seconds < 3600) return '${seconds ~/ 60}m ago';
  if (seconds < 86400) return '${seconds ~/ 3600}h ago';
  return '${seconds ~/ 86400}d ago';
}
