"""
Local dev server that mimics API Gateway HTTP API v2.0 and invokes the
Lambda handler. Lets you test the frontend chat widget end-to-end without
deploying to AWS.

Usage:
    python -m backend.local_server

Then point the frontend at http://localhost:8000/api/chat by setting
    window.INTENSION_API_URL = "http://localhost:8000/api/chat"
in the browser console, or by opening the site with a query override.

Rate limiting is disabled by default (no RATE_LIMIT_TABLE env var set).
"""

import json
from http.server import BaseHTTPRequestHandler, HTTPServer

from backend.lambda_handler import handler


PORT = 8765


class LambdaProxyHandler(BaseHTTPRequestHandler):
    def _build_event(self, method: str) -> dict:
        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(length).decode("utf-8") if length else ""
        return {
            "requestContext": {
                "http": {
                    "method": method,
                    "sourceIp": self.client_address[0],
                },
            },
            "body": body,
            "isBase64Encoded": False,
        }

    def _send_lambda_response(self, result: dict):
        self.send_response(result["statusCode"])
        for k, v in result.get("headers", {}).items():
            self.send_header(k, v)
        self.end_headers()
        body = result.get("body", "")
        if body:
            self.wfile.write(body.encode("utf-8"))

    def do_OPTIONS(self):
        result = handler(self._build_event("OPTIONS"), None)
        self._send_lambda_response(result)

    def do_POST(self):
        if self.path != "/api/chat":
            self.send_response(404)
            self.end_headers()
            return
        try:
            result = handler(self._build_event("POST"), None)
        except Exception as e:
            result = {
                "statusCode": 500,
                "headers": {"Content-Type": "application/json"},
                "body": json.dumps({"error": str(e)}),
            }
        self._send_lambda_response(result)

    def log_message(self, format, *args):
        # Cleaner log format
        print(f"[{self.log_date_time_string()}] {format % args}")


def main():
    print(f"Local API running at http://localhost:{PORT}/api/chat")
    print("Point your frontend at this URL to test.")
    print("Ctrl+C to stop.\n")
    HTTPServer(("localhost", PORT), LambdaProxyHandler).serve_forever()


if __name__ == "__main__":
    main()
