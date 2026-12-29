import 'dart:io';

import 'package:flutter_test/flutter_test.dart';
import 'package:picpocket/api.dart';

void main() {
  test('SearchJob parses images and state helpers', () {
    final job = SearchJob.fromJson({
      'id': 's1',
      'query': 'cat',
      'engine': 'bing',
      'limit': 24,
      'state': 'searching',
      'found': 2,
      'images': [
        {
          'index': 1,
          'name': '000001.jpg',
          'width': 1280,
          'height': 851,
          'bytes': 365146,
          'saved': false,
        },
        {
          'index': 2,
          'name': '000002.jpg',
          'width': 640,
          'height': 480,
          'bytes': 1000,
          'saved': true,
        },
      ],
      'error': null,
      'created_at': 100,
      'updated_at': 105,
      'finished_at': null,
    });
    expect(job.id, 's1');
    expect(job.query, 'cat');
    expect(job.engine, 'bing');
    expect(job.limit, 24);
    expect(job.found, 2);
    expect(job.isActive, isTrue);
    expect(job.isFinished, isFalse);
    expect(job.isCancelled, isFalse);
    expect(job.isFailed, isFalse);
    expect(job.images, hasLength(2));
    expect(job.images.first.width, 1280);
    expect(job.images.first.bytes, 365146);
    expect(job.images.first.saved, isFalse);
    expect(job.images.last.saved, isTrue);

    final saved = job.markSaved(1);
    expect(saved.images.first.saved, isTrue);
    expect(saved.images.last.saved, isTrue);
    expect(job.images.first.saved, isFalse);
    expect(saved.id, 's1');

    final failed = SearchJob.fromJson({
      'id': 's2',
      'state': 'error',
      'error': 'boom',
    });
    expect(failed.isFailed, isTrue);
    expect(failed.isActive, isFalse);
    expect(failed.error, 'boom');
    expect(failed.images, isEmpty);
    expect(failed.engine, 'bing');

    final cancelled = SearchJob.fromJson({'id': 's3', 'state': 'cancelled'});
    expect(cancelled.isCancelled, isTrue);
  });

  test('LibraryItem and CoreHealth parse fields and defaults', () {
    final item = LibraryItem.fromJson({
      'id': 'l1',
      'name': 'l1.jpg',
      'title': 'cat',
      'query': 'cat',
      'engine': 'bing',
      'width': 626,
      'height': 544,
      'bytes': 40273,
      'ext': 'jpg',
      'mime': 'image/jpeg',
      'created_at': 1798558934,
    });
    expect(item.id, 'l1');
    expect(item.name, 'l1.jpg');
    expect(item.title, 'cat');
    expect(item.width, 626);
    expect(item.height, 544);
    expect(item.mime, 'image/jpeg');
    expect(item.createdAt, 1798558934);

    final sparse = LibraryItem.fromJson({'id': 'l2'});
    expect(sparse.mime, 'application/octet-stream');
    expect(sparse.width, isNull);
    expect(sparse.bytes, 0);

    final health = CoreHealth.fromJson({
      'status': 'ok',
      'version': '0.1.0',
      'python': '3.13.12',
      'icrawler': '0.6.10',
      'engines': ['bing', 'baidu'],
      'max_limit': 60,
      'library_count': 3,
    });
    expect(health.status, 'ok');
    expect(health.engines, ['bing', 'baidu']);
    expect(health.maxLimit, 60);
    expect(health.libraryCount, 3);

    final fallback = CoreHealth.fromJson({'status': 'ok'});
    expect(fallback.engines, isEmpty);
    expect(fallback.maxLimit, 60);
  });

  test('PicPocketApi builds loopback URLs and auth headers', () {
    final api = PicPocketApi(port: 4321, token: 'secret');
    expect(
      api.searchImageUrl('s1', 3),
      'http://127.0.0.1:4321/api/v1/search/s1/images/3',
    );
    expect(
      api.libraryImageUrl('l1'),
      'http://127.0.0.1:4321/api/v1/library/l1/content',
    );
    expect(api.imageHeaders[HttpHeaders.authorizationHeader], 'Bearer secret');
    api.close();
  });

  test('ApiException exposes its message', () {
    final error = ApiException(404, 'image not found');
    expect(error.statusCode, 404);
    expect(error.toString(), 'image not found');
  });
}
