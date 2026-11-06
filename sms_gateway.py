#!/usr/bin/env python3
"""Loopback HTTP SMS gateway for Huawei HiLink modems."""
from __future__ import annotations

import argparse
import http.cookiejar
import json
import re
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime
from http.server import BaseHTTPRequestHandler, HTTPServer

MAX_BODY = 8192
PHONE_RE = re.compile(r"^\+?[0-9]{3,15}$")


class ModemError(RuntimeError):
    pass


def _xml(fields: list[tuple[str, str]]) -> str:
    root = ET.Element("request")
    for name, value in fields:
        ET.SubElement(root, name).text = value
    return ET.tostring(root, encoding="unicode")


def build_list_request(page: int, limit: int, box: int) -> str:
    return _xml([
        ("PageIndex", str(page)),
        ("ReadCount", str(limit)),
        ("BoxType", str(box)),
        ("SortType", "0"),
        ("Ascending", "0"),
        ("UnreadPreferred", "0"),
    ])


def build_send_request(phone: str, content: str, date: str | None = None) -> str:
    root = ET.Element("request")
    ET.SubElement(root, "Index").text = "-1"
    phones = ET.SubElement(root, "Phones")
    ET.SubElement(phones, "Phone").text = phone
    ET.SubElement(root, "Sca").text = ""
    ET.SubElement(root, "Content").text = content
    ET.SubElement(root, "Length").text = str(len(content))
    ET.SubElement(root, "Reserved").text = "1"
    ET.SubElement(root, "Date").text = date or datetime.now().astimezone().strftime("%Y-%m-%d %H:%M:%S")
    return ET.tostring(root, encoding="unicode")


def validate_message(phone: object, content: object) -> tuple[str, str]:
    if not isinstance(phone, str) or not PHONE_RE.fullmatch(phone):
        raise ValueError("phone must contain 3-15 digits with optional leading +")
    if not isinstance(content, str) or not 1 <= len(content) <= 1600:
        raise ValueError("content length must be 1-1600 characters")
    return phone, content


def parse_messages(xml_text: str) -> dict[str, object]:
    root = ET.fromstring(xml_text)
    if root.tag == "error":
        raise ModemError(root.findtext("code") or "unknown modem error")
    messages = []
    for node in root.findall(".//Message"):
        messages.append({child.tag: child.text or "" for child in node})
    count_text = root.findtext("Count")
    return {"count": int(count_text) if count_text and count_text.isdigit() else len(messages), "messages": messages}


class HiLinkClient:
    def __init__(self, base_url: str, timeout: float = 10) -> None:
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self.cookies = http.cookiejar.CookieJar()
        self.opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self.cookies))

    def _request(self, path: str, body: str | None = None, token: str = "") -> str:
        data = body.encode() if body is not None else None
        request = urllib.request.Request(self.base_url + path, data=data, method="POST" if data is not None else "GET")
        if data is not None:
            request.add_header("Content-Type", "text/xml")
        if token:
            request.add_header("__RequestVerificationToken", token)
            request.add_header("_ResponseSource", "Broswer")
        with self.opener.open(request, timeout=self.timeout) as response:
            return response.read().decode("utf-8")

    def _token(self) -> str:
        root = ET.fromstring(self._request("/api/webserver/SesTokInfo"))
        token = root.findtext("TokInfo")
        if not token:
            raise ModemError("modem returned no CSRF token")
        session = root.findtext("SesInfo")
        if session and session.startswith("SessionID="):
            host = urllib.parse.urlparse(self.base_url).hostname or "192.168.8.1"
            self.cookies.set_cookie(http.cookiejar.Cookie(
                0, "SessionID", session.removeprefix("SessionID="), None, False,
                host, False, False, "/", False, False, None, False, None, None, {},
            ))
        return token

    @staticmethod
    def _checked_root(xml_text: str) -> ET.Element:
        root = ET.fromstring(xml_text)
        if root.tag == "error":
            raise ModemError(root.findtext("code") or "unknown modem error")
        return root

    def health(self) -> dict[str, str]:
        root = self._checked_root(self._request("/api/device/information", token=self._token()))
        return {
            "device": root.findtext("DeviceName") or "",
            "software": root.findtext("SoftwareVersion") or "",
            "webui": root.findtext("WebUIVersion") or "",
        }

    def messages(self, page: int, limit: int, box: int) -> dict[str, object]:
        response = self._request("/api/sms/sms-list", build_list_request(page, limit, box), self._token())
        return parse_messages(response)

    def send(self, phone: str, content: str) -> None:
        root = self._checked_root(self._request("/api/sms/send-sms", build_send_request(phone, content), self._token()))
        if (root.text or "").strip() != "OK":
            raise ModemError("modem did not accept message")


class GatewayHandler(BaseHTTPRequestHandler):
    client: HiLinkClient

    def _json(self, status: int, payload: object) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _query_int(self, query: dict[str, list[str]], name: str, default: int, minimum: int, maximum: int) -> int:
        try:
            value = int(query.get(name, [str(default)])[0])
        except ValueError as error:
            raise ValueError(f"{name} must be an integer") from error
        if not minimum <= value <= maximum:
            raise ValueError(f"{name} must be {minimum}-{maximum}")
        return value

    def do_GET(self) -> None:
        try:
            url = urllib.parse.urlsplit(self.path)
            if url.path == "/health":
                self._json(200, {"ok": True, **self.client.health()})
                return
            if url.path == "/messages":
                query = urllib.parse.parse_qs(url.query)
                page = self._query_int(query, "page", 1, 1, 100000)
                limit = self._query_int(query, "limit", 20, 1, 100)
                box = self._query_int(query, "box", 1, 1, 3)
                self._json(200, self.client.messages(page, limit, box))
                return
            self._json(404, {"error": "not found"})
        except ValueError as error:
            self._json(400, {"error": str(error)})
        except (ET.ParseError, ModemError, OSError, urllib.error.URLError) as error:
            self._json(502, {"error": str(error)})

    def do_POST(self) -> None:
        try:
            if urllib.parse.urlsplit(self.path).path != "/messages":
                self._json(404, {"error": "not found"})
                return
            if self.headers.get_content_type() != "application/json":
                raise ValueError("Content-Type must be application/json")
            try:
                length = int(self.headers.get("Content-Length", ""))
            except ValueError as error:
                raise ValueError("valid Content-Length required") from error
            if not 1 <= length <= MAX_BODY:
                raise ValueError(f"Content-Length must be 1-{MAX_BODY}")
            try:
                payload = json.loads(self.rfile.read(length))
            except (json.JSONDecodeError, UnicodeDecodeError) as error:
                raise ValueError("body must be valid UTF-8 JSON") from error
            if not isinstance(payload, dict):
                raise ValueError("body must be a JSON object")
            phone, content = validate_message(payload.get("phone"), payload.get("content"))
            self.client.send(phone, content)
            self._json(202, {"ok": True})
        except ValueError as error:
            self._json(400, {"error": str(error)})
        except (ET.ParseError, ModemError, OSError, urllib.error.URLError) as error:
            self._json(502, {"error": str(error)})

    def log_message(self, format: str, *args: object) -> None:
        print(f"{self.client_address[0]} {format % args}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8787)
    parser.add_argument("--modem-url", default="http://192.168.8.1")
    args = parser.parse_args()
    if not 1 <= args.port <= 65535:
        parser.error("port must be 1-65535")
    parsed = urllib.parse.urlparse(args.modem_url)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        parser.error("modem-url must be an HTTP(S) URL")

    GatewayHandler.client = HiLinkClient(args.modem_url)
    server = HTTPServer(("127.0.0.1", args.port), GatewayHandler)
    print(f"SMS gateway listening on http://127.0.0.1:{args.port}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
