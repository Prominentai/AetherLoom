"""NovelAI web-compatible multipart image requests with a known wire length."""
import base64
import json
import secrets
import time


def transfer_timeout(timeout, length):
    """Allow one extra second per 256 KiB, bounded even on stalled sockets."""
    connect, read = timeout
    extra = (length + 262143) // 262144
    # Depending on the requests/urllib3 version either socket timeout may
    # apply during send. Neither is an absolute deadline for the entire job.
    return min(600, connect + extra), min(600, read + extra)


class ImageBody:
    """Single-use body. Keep the cache plan intact for explicit key repair."""

    def __init__(self, payload, check_stop, notify):
        boundary = secrets.token_hex(16)
        self.content_type = 'multipart/form-data; boundary=' + boundary
        self._parts = []
        self._length = 0
        self._check_stop = check_stop
        self._notify = notify
        names = {}

        def part(name, mime, data):
            header = (f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"; '
                      f'filename="blob"\r\nContent-Type: {mime}\r\n\r\n').encode('ascii')
            if isinstance(data, str):
                # Data is always standard padded base64 produced by the client.
                size = len(data) // 4 * 3 - data.endswith('=') - data.endswith('==')
            else:
                size = len(data)
            self._length += len(header) + size + 2
            self._parts.extend((header, data, b'\r\n'))

        def attach(data, name):
            if data not in names:
                names[data] = name
                part(name, 'image/png', data)
            return names[data]

        request = payload.copy()
        for field in ('image', 'mask'):
            if request.get(field):
                request[field] = attach(request[field], field)
        if 'parameters' in request:
            params = request['parameters'] = request['parameters'].copy()
            for field in ('image', 'mask', 'reference_image'):
                if params.get(field):
                    params[field] = attach(params[field], field)
            for field, prefix in (('reference_image_multiple_cached', 'ref_multiple'),
                                  ('director_reference_images_cached', 'director_ref')):
                if field in params:
                    entries = params[field] = [item.copy() for item in params[field]]
                    for index, item in enumerate(entries):
                        if item.get('data'):
                            item['data'] = attach(item['data'], f'{prefix}_{index}')
        self.has_media = bool(names)
        part('request', 'application/json', json.dumps(
            request, ensure_ascii=False, allow_nan=False, separators=(',', ':')).encode('utf-8'))
        end = f'--{boundary}--\r\n'.encode('ascii')
        self._parts.append(end)
        self._length += len(end)

    def __len__(self):
        return self._length

    def __iter__(self):
        if not self._parts:
            raise RuntimeError('不能重复发送 NovelAI 请求')
        parts, self._parts = self._parts, None
        sent = 0
        next_update = 0
        for part in parts:
            encoded = isinstance(part, str)
            # 64 KiB of base64 is a multiple of four; don't buffer a second
            # copy of the entire request while the socket drains.
            for start in range(0, len(part), 65536):
                self._check_stop()
                if self.has_media and time.monotonic() >= next_update:
                    self._notify(sent, self._length)
                    next_update = time.monotonic() + .25
                chunk = part[start:start + 65536]
                if encoded:
                    chunk = base64.b64decode(chunk, validate=True)
                yield chunk
                sent += len(chunk)
        self._check_stop()
        self._notify(sent, self._length)
        # requests retains its PreparedRequest until the response is closed.
        self._notify = self._check_stop = None
