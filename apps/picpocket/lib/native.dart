import 'package:flutter/services.dart';

const MethodChannel nativeChannel = MethodChannel(
  'io.github.intersetwq.picpocket/native',
);

/// Shares one saved library file through the Android share sheet.
Future<void> shareImageFile({
  required String name,
  required String mime,
  required String title,
}) async {
  await nativeChannel.invokeMethod<bool>('shareFile', {
    'name': name,
    'mime': mime,
    'title': title,
  });
}
