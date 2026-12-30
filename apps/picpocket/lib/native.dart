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

/// Starts or updates the foreground-service notification for an active search.
Future<void> startAppForeground({
  required String jobId,
  required String title,
  required String text,
}) async {
  await nativeChannel.invokeMethod<bool>('startForeground', {
    'jobId': jobId,
    'title': title,
    'text': text,
  });
}

/// Stops the foreground-service notification when no search is active.
Future<void> stopAppForeground() async {
  await nativeChannel.invokeMethod<bool>('stopForeground');
}
