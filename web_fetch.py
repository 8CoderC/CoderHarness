"""Bounded anonymous GETs. Only the harness chooses URLs, never the model."""
from base64 import b64encode
from contextlib import closing, suppress
from http.client import HTTPConnection, HTTPException
from io import BytesIO
from ipaddress import ip_address, ip_network
import re
import socket
import ssl
from threading import Timer
from time import monotonic
from urllib.parse import quote, urljoin, urlsplit
import zlib

from PIL import Image, ImageOps

PAGE_BYTES = 2_000_000
IMAGE_BYTES = 4_000_000
PAGE_TYPES = {"text/html", "application/xhtml+xml", "text/plain", "text/markdown"}
IMAGE_TYPES = {"image/jpeg", "image/png", "image/webp", "image/gif"}
AGENT = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
         "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")


def target(url):
    if not 1 <= len(url) <= 2048 or re.search(r'[\s\\<>\x00-\x1f\x7f]', url):
        raise ValueError("Некорректная ссылка.")
    parsed = urlsplit(url)
    port = {"https": 443, "http": 80}.get(parsed.scheme)
    host = (parsed.hostname or "").encode("idna").decode().lower().rstrip(".")
    if (not port or parsed.port not in (None, port) or parsed.username is not None
            or not re.fullmatch(r"[a-z0-9.-]+", host) or "." not in host
            or host.endswith((".local", ".localhost", ".internal", ".lan", ".home.arpa"))):
        raise ValueError("Допустимы только публичные HTTP(S) ссылки.")
    path = quote(parsed.path or "/", safe="/%:@!$&'()*+,;=-._~")
    if parsed.query:
        path += "?" + quote(parsed.query, safe="/?%:@!$&'()*+,;=-._~")
    return host, port, path


def _address(host, port):
    # Resolve once per hop, then connect to the same numeric address. No proxy or DNS retry.
    addresses = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    allowed = []
    for family, kind, proto, _, addr in addresses:
        ip = ip_address(addr[0])
        if (not ip.is_global or ip.is_multicast or ip.is_reserved or ip.is_loopback
                or ip.is_link_local or ip.is_unspecified or ip.is_private
                or (ip.version == 6 and (ip.ipv4_mapped or ip.sixtofour or ip.teredo
                                        or ip in ip_network("64:ff9b::/96")))):
            raise ValueError("Непубличный адрес заблокирован.")
        allowed.append((family, kind, proto, addr))
    if not allowed:
        raise ValueError("Адрес сайта не найден.")
    return min(allowed, key=lambda item: item[0] != socket.AF_INET)


def _body(response, cap):
    encoding = response.getheader("Content-Encoding", "identity").lower()
    if encoding not in ("gzip", "identity"):
        raise ValueError("Сжатие сайта не поддерживается.")
    if response.length and response.length > cap:
        raise ValueError("Файл превышает лимит загрузки.")
    raw = response.read(cap + 1)
    if len(raw) > cap:
        raise ValueError("Файл превышает лимит загрузки.")
    if encoding == "gzip":
        decoder = zlib.decompressobj(16 + zlib.MAX_WBITS)
        raw = decoder.decompress(raw, cap + 1)
        if len(raw) > cap or not decoder.eof:
            raise ValueError("Слишком большой или неполный ответ.")
    return raw


def _stop(sock):
    with suppress(OSError):
        sock.shutdown(socket.SHUT_RDWR)


def _get(url, image, *, resource=False):
    deadline = monotonic() + (6 if resource else 14)
    for _ in range(4):
        host, port, path = target(url)
        family, kind, proto, addr = _address(host, port)
        left = deadline - monotonic()
        if left <= 0:
            raise TimeoutError
        with closing(HTTPConnection(host, port)) as conn:
            sock = conn.sock = socket.socket(family, kind, proto)
            sock.settimeout(min(left, 7))
            sock.connect(addr)
            if port == 443:
                conn.sock = ssl.create_default_context().wrap_socket(sock, server_hostname=host)
            # Keep TLS hostname validation and HTTP authority tied to the original URL.
            timer = Timer(max(0, deadline - monotonic()), _stop, (conn.sock,))
            timer.start()
            try:
                conn.request("GET", path, headers={
                    "Host": host, "User-Agent": AGENT, "Connection": "close",
                    "Accept-Encoding": "identity" if image else "gzip",
                    "Accept": "image/jpeg,image/png,image/webp,image/gif" if image else "text/html,text/plain,*/*;q=0.1",
                })
                with conn.getresponse() as response:
                    if response.status in (301, 302, 303, 307, 308) and response.getheader("Location"):
                        new = urljoin(url, response.getheader("Location"))
                        if resource and target(new)[:2] != (host, port):
                            raise ValueError("Переход на другой сайт требует отдельного открытия.")
                        if port == 443 and urlsplit(new).scheme != "https":
                            raise ValueError("Небезопасное перенаправление.")
                        url = new
                        continue
                    if response.status != 200:
                        raise ValueError(f"Сайт вернул HTTP {response.status}.")
                    mime = response.headers.get_content_type()
                    if resource:
                        return url, response.getheader("Content-Type") or mime, None, _body(response, IMAGE_BYTES)
                    if mime not in (IMAGE_TYPES if image else PAGE_TYPES):
                        raise ValueError("Формат ресурса не поддерживается.")
                    data = _body(response, IMAGE_BYTES if image else PAGE_BYTES)
                    return url, mime, response.headers.get_content_charset(), data
            finally:
                timer.cancel()
    raise ValueError("Слишком много перенаправлений.")


def fetch(url, image=False):
    try:
        return _get(url, image)
    except (OSError, HTTPException, zlib.error) as error:
        raise ValueError("Не удалось загрузить ресурс. Попробуй другой источник.") from error


def decode(data, charset):
    if not charset:
        match = re.search(rb'charset\s*=\s*["\']?([a-zA-Z0-9_-]+)', data[:4096], re.I)
        charset = match[1].decode() if match else ""
    if charset.lower() not in ("windows-1251", "cp1251", "windows-1252", "iso-8859-1", "koi8-r", "gb18030",
                               "gbk", "shift_jis", "big5", "euc-jp", "euc-kr"):
        charset = "utf-8-sig"
    return data.decode(charset, errors="replace")


def thumbnail(data):
    try:
        with Image.open(BytesIO(data), formats=("JPEG", "PNG", "WEBP", "GIF")) as original:
            if original.width * original.height > 8_000_000 or min(original.size) < 32:
                raise ValueError("Неподходящий размер изображения.")
            original.thumbnail((768, 768))
            frame = ImageOps.exif_transpose(original).convert("RGBA")
            rgb = Image.new("RGB", frame.size, "white")
            rgb.paste(frame, mask=frame.getchannel("A"))
            out = BytesIO()
            rgb.save(out, format="JPEG", quality=84)
            return "data:image/jpeg;base64," + b64encode(out.getvalue()).decode("ascii")
    except (OSError, SyntaxError, Image.DecompressionBombError) as error:
        raise ValueError("Не удалось прочитать изображение.") from error
