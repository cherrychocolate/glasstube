"""Vercel Flask entry point for the GlassTube device player."""
import os
from pathlib import Path
import sys
from time import perf_counter
from uuid import uuid4

from flask import Flask, Response, jsonify, request, send_from_directory

WORKBENCH = Path(__file__).resolve().parent / 'workbench'
sys.path.insert(0, str(WORKBENCH))
import bilibili_connector as connector

app = Flask(__name__, static_folder=None)
PUBLIC = WORKBENCH / 'public'


@app.get('/api/bilibili/<path:endpoint>')
def bilibili(endpoint):
    origin = request.headers.get('Origin')
    if origin and origin not in {request.host_url.rstrip('/'), f'https://{request.host}'}:
        return jsonify(error='不允许跨站请求'), 403
    if endpoint == 'account/status':
        return jsonify(state='disconnected')
    if endpoint.startswith('account/'):
        return jsonify(error='账号授权未启用'), 403

    token = request.args.get('token', '')
    if endpoint in {'play', 'manifest', 'media', 'init'} and not os.environ.get('GLASSTUBE_PLAYBACK_SECRET'):
        return jsonify(error='尚未配置在线播放器。'), 503
    if endpoint == 'manifest':
        payload = connector.manifest_payload(token)
        if not payload:
            return jsonify(error='播放地址已过期。'), 404
        return Response(payload, mimetype='application/dash+xml', headers={'Cache-Control': 'no-store'})
    if endpoint == 'init':
        # The signed URL identifies one exact byte slice. Range is not part of its cache key.
        initialization = connector.open_initialization(token)
        if initialization is None:
            return jsonify(error='视频初始化数据暂不可用。'), 502
        with initialization:
            response = Response(initialization.read(), mimetype=initialization.headers.get_content_type())
            response.headers['Server-Timing'] = initialization.headers['Server-Timing']
        response.headers['Cache-Control'] = 'public, max-age=15'
        response.headers['Vercel-CDN-Cache-Control'] = 'public, s-maxage=15'
        response.vary.add('Origin')
        return response
    if endpoint == 'media':
        media_started = perf_counter()
        trace = uuid4().hex[:12]
        upstream, error, status = connector.open_media(token, request.headers.get('Range'))
        if error:
            app.logger.warning('media_open_failed trace=%s status=%s', trace, status)
            return jsonify(error=error, trace=trace), status
        headers = {'Content-Type': upstream.headers.get_content_type(),
                   'Cache-Control': 'private, no-store',
                   'X-Content-Type-Options': 'nosniff'}
        for name in ('Content-Length', 'Content-Range', 'Accept-Ranges', 'Server-Timing'):
            if name in upstream.headers:
                headers[name] = upstream.headers[name]
        headers['X-GlassTube-Trace'] = trace
        expected = upstream.headers.get('Content-Length')

        def stream_media():
            sent = 0
            complete = False
            try:
                for chunk in connector.media_chunks(upstream):
                    sent += len(chunk)
                    yield chunk
                complete = expected is None or str(sent) == expected
            finally:
                if not complete:
                    app.logger.warning(
                        'media_incomplete trace=%s status=%s bytes=%s expected=%s elapsed_ms=%.0f',
                        trace, status, sent, expected, (perf_counter() - media_started) * 1000,
                    )

        response = Response(stream_media(), status=status, headers=headers)
        response.call_on_close(upstream.close)
        return response

    started = perf_counter()
    try:
        result = connector.route('/api/bilibili/' + endpoint, request.args.to_dict(flat=False))
        response = jsonify(result)
    except connector.BiliUnavailable as error:
        response = jsonify(error.response())
        response.status_code = error.status
        app.logger.warning("bilibili_request_failed endpoint=%s status=%s reason=%s", endpoint, error.status, error.reason)
    except ValueError as error:
        response = jsonify(error=str(error))
        response.status_code = 400
    response.headers['Cache-Control'] = 'no-store'
    if endpoint in {'home', 'category', 'region', 'shorts', 'parts', 'related', 'video'} and response.status_code == 200 and 'fresh' not in request.args:
        ttl = 20 if endpoint in {'home', 'category', 'region', 'shorts'} else 60
        response.headers['Cache-Control'] = 'public, max-age=10'
        response.headers['Vercel-CDN-Cache-Control'] = f'public, s-maxage={ttl}, stale-while-revalidate=40'
        response.vary.add('Origin')
    if endpoint == 'play':
        response.headers['Server-Timing'] = f'play_source;dur={(perf_counter() - started) * 1000:.1f}'
    return response


@app.get('/')
@app.get('/<path:asset>')
def static_asset(asset='index.html'):
    return send_from_directory(PUBLIC, asset)
