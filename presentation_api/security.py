import hmac
from urllib.parse import urlsplit

from starlette.responses import JSONResponse

from presentation_api.config import is_loopback

ALLOWED_ORIGINS = [
    f"http://{host}:{port}"
    for host in ("localhost", "127.0.0.1", "[::1]")
    for port in (5173, 5175)
]
HEALTH_PATHS = {"/health", "/api/presentation/v1/health"}


def valid_host(value):
    try:
        parsed = urlsplit("//" + value)
        return bool(
            parsed.hostname
            and (parsed.hostname == "testserver" or is_loopback(parsed.hostname))
            and not parsed.username and not parsed.password
            and not parsed.path and not parsed.query and not parsed.fragment
            and parsed.port != 0 and not any(char.isspace() for char in value)
        )
    except ValueError:
        return False


class LocalRequestGuard:
    """Pure ASGI guard bounds chunked bodies before JSON parsing or DB access."""

    def __init__(self, app, settings):
        self.app = app
        self.settings = settings

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)

        async def reject(status, code, message):
            await JSONResponse({"error": {"code": code, "message": message}}, status_code=status)(scope, receive, send)

        headers = {}
        for key, value in scope["headers"]:
            headers.setdefault(key.lower(), []).append(value)
        hosts = headers.get(b"host", [])
        if len(hosts) != 1 or not valid_host(hosts[0].decode("latin-1")):
            return await reject(400, "invalid_host", "Only loopback hosts are allowed.")
        origins = headers.get(b"origin", [])
        if len(origins) > 1 or (origins and origins[0].decode("latin-1") not in ALLOWED_ORIGINS):
            return await reject(403, "invalid_origin", "Origin is not allowed.")

        preflight = scope["method"] == "OPTIONS" and origins and b"access-control-request-method" in headers
        if scope["path"] not in HEALTH_PATHS and not preflight:
            keys = headers.get(b"x-presentation-key", [])
            if len(keys) != 1 or not hmac.compare_digest(keys[0], self.settings.api_key.encode("ascii")):
                return await reject(401, "unauthorized", "A valid presentation key is required.")

        lengths = headers.get(b"content-length", [])
        if lengths:
            if len(lengths) != 1 or not lengths[0].isdigit():
                return await reject(400, "invalid_content_length", "Invalid content length.")
            significant = lengths[0].lstrip(b"0") or b"0"
            if (
                len(significant) > len(str(self.settings.max_body_bytes))
                or int(significant) > self.settings.max_body_bytes
            ):
                return await reject(413, "body_too_large", "Request body exceeds the allowed size.")
        if b"content-encoding" in headers and headers[b"content-encoding"] != [b"identity"]:
            return await reject(415, "unsupported_encoding", "Compressed request bodies are not supported.")

        body = bytearray()
        while True:
            message = await receive()
            if message["type"] == "http.disconnect":
                return
            chunk = message.get("body", b"")
            if len(body) + len(chunk) > self.settings.max_body_bytes:
                return await reject(413, "body_too_large", "Request body exceeds the allowed size.")
            body.extend(chunk)
            if not message.get("more_body", False):
                break

        delivered = False

        async def buffered_receive():
            nonlocal delivered
            if not delivered:
                delivered = True
                return {"type": "http.request", "body": bytes(body), "more_body": False}
            return await receive()

        await self.app(scope, buffered_receive, send)
