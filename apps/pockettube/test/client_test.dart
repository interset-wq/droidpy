import 'dart:convert';
import 'dart:io';

import 'package:flutter_test/flutter_test.dart';
import 'package:pockettube/api.dart';

void main() {
  test('YtdlpApi sends bearer token and a Content-Length JSON body', () async {
    final server = await HttpServer.bind(InternetAddress.loopbackIPv4, 0);
    addTearDown(server.close);
    String? seenAuth;
    String? seenBody;
    String? seenPath;
    String? seenMethod;
    String? seenContentLength;
    server.listen((request) async {
      seenAuth = request.headers.value(HttpHeaders.authorizationHeader);
      seenPath = request.uri.path;
      seenMethod = request.method;
      seenContentLength = request.headers.value(
        HttpHeaders.contentLengthHeader,
      );
      seenBody = await utf8.decoder.bind(request).join();
      request.response.headers.contentType = ContentType.json;
      request.response.write(
        jsonEncode({
          'title': 'Demo clip',
          'formats': [],
          'merge_only_formats': 0,
        }),
      );
      await request.response.close();
    });

    final api = YtdlpApi(port: server.port, token: 'tok');
    addTearDown(api.close);
    final info = await api.analyze('https://example.invalid/watch');
    expect(info.title, 'Demo clip');
    expect(seenMethod, 'POST');
    expect(seenPath, '/api/v1/info');
    expect(seenAuth, 'Bearer tok');
    expect(seenContentLength, isNotNull);
    expect(jsonDecode(seenBody!), {'url': 'https://example.invalid/watch'});
  });

  test('YtdlpApi surfaces service error messages', () async {
    final server = await HttpServer.bind(InternetAddress.loopbackIPv4, 0);
    addTearDown(server.close);
    server.listen((request) async {
      await request.drain<void>();
      request.response.statusCode = 400;
      request.response.headers.contentType = ContentType.json;
      request.response.write(jsonEncode({'error': 'url is required'}));
      await request.response.close();
    });

    final api = YtdlpApi(port: server.port, token: 'tok');
    addTearDown(api.close);
    await expectLater(
      api.analyze('bad'),
      throwsA(
        isA<ApiException>().having(
          (error) => error.message,
          'message',
          'url is required',
        ),
      ),
    );
  });
}
