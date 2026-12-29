import 'package:flutter_test/flutter_test.dart';
import 'package:picpocket/format.dart';

void main() {
  test('formatBytes formats common sizes', () {
    expect(formatBytes(null), '');
    expect(formatBytes(0), '');
    expect(formatBytes(-5), '');
    expect(formatBytes(512), '512 B');
    expect(formatBytes(1536), '1.5 KB');
    expect(formatBytes(365146), '357 KB');
    expect(formatBytes(1000000), '977 KB');
    expect(formatBytes(132500000), '126 MB');
    expect(formatBytes(1167163), '1.1 MB');
  });

  test('formatDims and engineLabel handle missing or odd input', () {
    expect(formatDims(1280, 851), '1280 × 851');
    expect(formatDims(null, 851), '');
    expect(formatDims(0, 851), '');
    expect(engineLabel('bing'), 'Bing');
    expect(engineLabel('BAIDU'), 'Baidu');
    expect(engineLabel('google'), 'Google');
    expect(engineLabel(''), 'Unknown');
  });

  test('relativeTime buckets saved timestamps', () {
    final now = DateTime.fromMillisecondsSinceEpoch(1000000 * 1000);
    int ago(int seconds) => 1000000 - seconds;
    expect(relativeTime(0, now: now), '');
    expect(relativeTime(ago(5), now: now), 'just now');
    expect(relativeTime(ago(120), now: now), '2m ago');
    expect(relativeTime(ago(7200), now: now), '2h ago');
    expect(relativeTime(ago(172800), now: now), '2d ago');
  });
}
