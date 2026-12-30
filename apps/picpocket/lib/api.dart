import 'dart:async';
import 'dart:convert';
import 'dart:io';

/// Error returned by the local icrawler_core service.
class ApiException implements Exception {
  ApiException(this.statusCode, this.message);

  final int statusCode;
  final String message;

  @override
  String toString() => message;
}

int? _asInt(dynamic value) {
  if (value is int) return value;
  if (value is num) return value.round();
  if (value is String) return int.tryParse(value);
  return null;
}

String _asString(dynamic value, [String fallback = '']) {
  if (value == null) return fallback;
  return value.toString();
}

Map<String, dynamic> _asMap(dynamic value) {
  if (value is Map) return Map<String, dynamic>.from(value);
  return <String, dynamic>{};
}

List<Map<String, dynamic>> _asMapList(dynamic value) {
  if (value is! List) return const [];
  return value
      .whereType<Map>()
      .map((item) => Map<String, dynamic>.from(item))
      .toList(growable: false);
}

List<String> _asStringList(dynamic value) {
  if (value is! List) return const [];
  return value.map((item) => item.toString()).toList(growable: false);
}

class SearchImage {
  const SearchImage({
    required this.index,
    required this.name,
    required this.width,
    required this.height,
    required this.bytes,
    required this.saved,
  });

  factory SearchImage.fromJson(Map<String, dynamic> json) {
    return SearchImage(
      index: _asInt(json['index']) ?? 0,
      name: _asString(json['name']),
      width: _asInt(json['width']),
      height: _asInt(json['height']),
      bytes: _asInt(json['bytes']) ?? 0,
      saved: json['saved'] == true,
    );
  }

  final int index;
  final String name;
  final int? width;
  final int? height;
  final int bytes;
  final bool saved;

  SearchImage copyWith({bool? saved}) {
    return SearchImage(
      index: index,
      name: name,
      width: width,
      height: height,
      bytes: bytes,
      saved: saved ?? this.saved,
    );
  }
}

class SearchJob {
  const SearchJob({
    required this.id,
    required this.query,
    required this.engine,
    required this.limit,
    required this.state,
    required this.found,
    required this.images,
    required this.error,
    required this.createdAt,
    required this.updatedAt,
    required this.finishedAt,
  });

  factory SearchJob.fromJson(Map<String, dynamic> json) {
    return SearchJob(
      id: _asString(json['id']),
      query: _asString(json['query']),
      engine: _asString(json['engine'], 'bing'),
      limit: _asInt(json['limit']) ?? 0,
      state: _asString(json['state'], 'queued'),
      found: _asInt(json['found']) ?? 0,
      images: _asMapList(json['images'])
          .map(SearchImage.fromJson)
          .toList(growable: false),
      error: json['error'] == null ? null : _asString(json['error']),
      createdAt: _asInt(json['created_at']) ?? 0,
      updatedAt: _asInt(json['updated_at']) ?? 0,
      finishedAt: _asInt(json['finished_at']),
    );
  }

  static const Set<String> activeStates = {'queued', 'searching'};

  final String id;
  final String query;
  final String engine;
  final int limit;
  final String state;
  final int found;
  final List<SearchImage> images;
  final String? error;
  final int createdAt;
  final int updatedAt;
  final int? finishedAt;

  bool get isActive => activeStates.contains(state);
  bool get isFinished => state == 'finished';
  bool get isCancelled => state == 'cancelled';
  bool get isFailed => state == 'error';

  SearchJob markSaved(int index) {
    return SearchJob(
      id: id,
      query: query,
      engine: engine,
      limit: limit,
      state: state,
      found: found,
      images: images
          .map(
            (image) =>
                image.index == index ? image.copyWith(saved: true) : image,
          )
          .toList(growable: false),
      error: error,
      createdAt: createdAt,
      updatedAt: updatedAt,
      finishedAt: finishedAt,
    );
  }
}

class LibraryItem {
  const LibraryItem({
    required this.id,
    required this.name,
    required this.title,
    required this.query,
    required this.engine,
    required this.width,
    required this.height,
    required this.bytes,
    required this.ext,
    required this.mime,
    required this.createdAt,
  });

  factory LibraryItem.fromJson(Map<String, dynamic> json) {
    return LibraryItem(
      id: _asString(json['id']),
      name: _asString(json['name']),
      title: _asString(json['title']),
      query: _asString(json['query']),
      engine: _asString(json['engine']),
      width: _asInt(json['width']),
      height: _asInt(json['height']),
      bytes: _asInt(json['bytes']) ?? 0,
      ext: _asString(json['ext']),
      mime: _asString(json['mime'], 'application/octet-stream'),
      createdAt: _asInt(json['created_at']) ?? 0,
    );
  }

  final String id;
  final String name;
  final String title;
  final String query;
  final String engine;
  final int? width;
  final int? height;
  final int bytes;
  final String ext;
  final String mime;
  final int createdAt;
}

class CoreHealth {
  const CoreHealth({
    required this.status,
    required this.version,
    required this.python,
    required this.icrawler,
    required this.engines,
    required this.maxLimit,
    required this.libraryCount,
  });

  factory CoreHealth.fromJson(Map<String, dynamic> json) {
    return CoreHealth(
      status: _asString(json['status']),
      version: _asString(json['version']),
      python: _asString(json['python']),
      icrawler: _asString(json['icrawler']),
      engines: _asStringList(json['engines']),
      maxLimit: _asInt(json['max_limit']) ?? 60,
      libraryCount: _asInt(json['library_count']) ?? 0,
    );
  }

  final String status;
  final String version;
  final String python;
  final String icrawler;
  final List<String> engines;
  final int maxLimit;
  final int libraryCount;
}

/// HTTP client for the loopback icrawler_core service started by the bridge.
class PicPocketApi {
  PicPocketApi({required this.port, required this.token});

  final int port;
  final String token;
  final HttpClient _client = HttpClient()
    ..connectionTimeout = const Duration(seconds: 10)
    ..idleTimeout = const Duration(seconds: 20);

  String get _origin => 'http://127.0.0.1:$port';

  /// Headers required by `Image.network` when loading loopback images.
  Map<String, String> get imageHeaders => {
    HttpHeaders.authorizationHeader: 'Bearer $token',
  };

  String searchImageUrl(String jobId, int index) =>
      '$_origin/api/v1/search/$jobId/images/$index';

  String libraryImageUrl(String itemId) =>
      '$_origin/api/v1/library/$itemId/content';

  Future<Map<String, dynamic>> _request(
    String method,
    String path, {
    Map<String, dynamic>? body,
    Duration timeout = const Duration(seconds: 20),
    bool authenticated = true,
  }) async {
    final request = await _client
        .openUrl(method, Uri.parse('$_origin$path'))
        .timeout(const Duration(seconds: 10));
    if (authenticated) {
      request.headers.set(HttpHeaders.authorizationHeader, 'Bearer $token');
    }
    request.headers.set(HttpHeaders.acceptHeader, 'application/json');
    if (body != null) {
      final encoded = utf8.encode(jsonEncode(body));
      request.headers.contentType = ContentType.json;
      // The local Python server reads Content-Length rather than chunked bodies.
      request.contentLength = encoded.length;
      request.add(encoded);
    }
    final response = await request.close().timeout(timeout);
    final text = await utf8.decoder.bind(response).join().timeout(timeout);
    Map<String, dynamic> data;
    try {
      data = text.isEmpty
          ? <String, dynamic>{}
          : Map<String, dynamic>.from(jsonDecode(text) as Map);
    } catch (_) {
      throw ApiException(
        response.statusCode,
        'The local service returned an unexpected response.',
      );
    }
    if (response.statusCode >= 400) {
      throw ApiException(
        response.statusCode,
        _asString(data['error'], 'Request failed (${response.statusCode})'),
      );
    }
    return data;
  }

  Future<CoreHealth> health() async {
    final data = await _request(
      'GET',
      '/health',
      authenticated: false,
      // First launch on a cold or emulated device can spend >15 s unpacking
      // the Python runtime before the loopback server answers.
      timeout: const Duration(seconds: 60),
    );
    return CoreHealth.fromJson(data);
  }

  Future<SearchJob> startSearch({
    required String query,
    required String engine,
    required int limit,
  }) async {
    final data = await _request(
      'POST',
      '/api/v1/search',
      body: {'query': query, 'engine': engine, 'limit': limit},
    );
    return SearchJob.fromJson(_asMap(data['job']));
  }

  Future<SearchJob> search(String id) async {
    final data = await _request('GET', '/api/v1/search/$id');
    return SearchJob.fromJson(_asMap(data['job']));
  }

  Future<SearchJob> cancelSearch(String id) async {
    final data = await _request('POST', '/api/v1/search/$id/cancel');
    return SearchJob.fromJson(_asMap(data['job']));
  }

  Future<LibraryItem> saveToLibrary({
    required String jobId,
    required int index,
  }) async {
    final data = await _request(
      'POST',
      '/api/v1/library',
      body: {'job_id': jobId, 'index': index},
    );
    return LibraryItem.fromJson(_asMap(data['item']));
  }

  Future<List<LibraryItem>> library() async {
    final data = await _request('GET', '/api/v1/library');
    return _asMapList(data['items'])
        .map(LibraryItem.fromJson)
        .toList(growable: false);
  }

  Future<void> deleteItem(String id) async {
    await _request('DELETE', '/api/v1/library/$id');
  }

  void close() {
    _client.close(force: true);
  }
}
