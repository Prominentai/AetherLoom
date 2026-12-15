"""Session-only NovelAI image cache shared by page and canvas generation."""
from collections import OrderedDict
import hmac
import secrets
import threading


# Match the web client: HMAC-SHA256 over the actual base64 string. Derive a
# separate signing secret per API key, without storing credentials or images.
_SESSION = secrets.token_bytes(32)
_LOCK = threading.Lock()
_KNOWN = OrderedDict()
_LIMIT = 2048
_SINGLE = ("image", "mask", "reference_image")
_MULTIPLE = ("director_reference_images", "reference_image_multiple")


class UploadPlan:
    """One submission, with its original bytes available for selective repair."""

    def __init__(self, request, token):
        self._request = request
        self._keys = {}
        parameters = request["parameters"]
        secret = hmac.digest(_SESSION, token.encode("ascii"), "sha256")
        for field in _SINGLE + _MULTIPLE:
            value = parameters.get(field)
            if not value:
                continue
            values = [value] if field in _SINGLE else value
            self._keys[field] = [hmac.digest(secret, item.encode("ascii"), "sha256").hex()
                                 for item in values]
        self._all = {key for keys in self._keys.values() for key in keys}
        with _LOCK:
            self._omitted = {key for key in self._all if key in _KNOWN}

    def payload(self):
        parameters = self._request["parameters"].copy()
        available = set(self._omitted)
        for field, keys in self._keys.items():
            if field in _SINGLE:
                key = keys[0]
                parameters[field + "_cache_secret_key"] = key
                if key in available:
                    del parameters[field]
                available.add(key)
            else:
                values = parameters.pop(field)
                entries = parameters[field + "_cached"] = []
                for key, value in zip(keys, values):
                    entry = {"cache_secret_key": key}
                    if key not in available:
                        entry["data"] = value
                        available.add(key)
                    entries.append(entry)
        return dict(self._request, parameters=parameters)

    def summary(self):
        total = sum(map(len, self._keys.values()))
        uploads = len(self._all) - len(self._omitted)
        return {"uploads": uploads, "reused": total - uploads}

    def invalidate(self, invalid):
        """Only a nonempty subset of this POST's omitted keys is repairable."""
        if (not isinstance(invalid, list) or not invalid or
                not all(isinstance(k, str) and k in self._omitted for k in invalid)):
            return False
        self._omitted.difference_update(invalid)
        with _LOCK:
            for key in invalid:
                _KNOWN.pop(key, None)
        return True

    def accepted(self):
        # Never publish a speculative entry while another key is being tried,
        # or after a timeout, rate limit or other rejected upload.
        with _LOCK:
            for key in self._all:
                _KNOWN[key] = None
                _KNOWN.move_to_end(key)
            while len(_KNOWN) > _LIMIT:
                _KNOWN.popitem(last=False)
