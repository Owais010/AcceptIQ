import email
import json
import logging
import socketserver
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
import socket

logger = logging.getLogger(__name__)

MESSAGES = []
LOCK = threading.Lock()


def clear_messages():
    with LOCK:
        MESSAGES.clear()


class SMTPHandler(socketserver.StreamRequestHandler):
    def handle(self):
        self.wfile.write(b"220 mailpit.local ESMTP Mock\r\n")
        self.wfile.flush()
        mail_from = ""
        rcpt_to = []
        data_lines = []
        in_data = False

        while True:
            line = self.rfile.readline()
            if not line:
                break
            text = line.decode("utf-8", errors="ignore").rstrip("\r\n")
            if in_data:
                if text == ".":
                    in_data = False
                    raw_email = "\r\n".join(data_lines)
                    msg_obj = email.message_from_string(raw_email)
                    body_text = ""
                    if msg_obj.is_multipart():
                        for part in msg_obj.walk():
                            if part.get_content_type() == "text/plain":
                                body_text = part.get_payload(decode=True).decode("utf-8", errors="ignore")
                                break
                    else:
                        payload = msg_obj.get_payload(decode=True)
                        body_text = payload.decode("utf-8", errors="ignore") if payload else msg_obj.get_payload()

                    with LOCK:
                        msg_id = str(len(MESSAGES) + 1)
                        to_list = [{"Address": addr.strip("<> ")} for addr in rcpt_to]
                        MESSAGES.append({
                            "ID": msg_id,
                            "To": to_list,
                            "Text": body_text or raw_email
                        })
                    self.wfile.write(b"250 2.0.0 Ok: queued\r\n")
                    self.wfile.flush()
                else:
                    data_lines.append(text)
            else:
                upper = text.upper()
                if upper.startswith("EHLO") or upper.startswith("HELO"):
                    self.wfile.write(b"250-mailpit.local\r\n250 8BITMIME\r\n")
                elif upper.startswith("MAIL FROM:"):
                    mail_from = text[10:].strip()
                    self.wfile.write(b"250 2.1.0 Ok\r\n")
                elif upper.startswith("RCPT TO:"):
                    rcpt_to.append(text[8:].strip())
                    self.wfile.write(b"250 2.1.5 Ok\r\n")
                elif upper == "DATA":
                    in_data = True
                    data_lines = []
                    self.wfile.write(b"354 End data with <CR><LF>.<CR><LF>\r\n")
                elif upper == "QUIT":
                    self.wfile.write(b"221 2.0.0 Bye\r\n")
                    self.wfile.flush()
                    break
                elif upper == "RSET":
                    mail_from = ""
                    rcpt_to = []
                    data_lines = []
                    in_data = False
                    self.wfile.write(b"250 2.0.0 Ok\r\n")
                elif upper == "NOOP":
                    self.wfile.write(b"250 2.0.0 Ok\r\n")
                else:
                    self.wfile.write(b"502 5.5.2 Command not implemented\r\n")
                self.wfile.flush()


class HTTPHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path == "/api/v1/messages":
            with LOCK:
                res = {"messages": [{"ID": m["ID"], "To": m["To"]} for m in reversed(MESSAGES)]}
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps(res).encode())
        elif self.path.startswith("/api/v1/message/"):
            msg_id = self.path.split("/")[-1]
            with LOCK:
                match = next((m for m in MESSAGES if m["ID"] == msg_id), None)
            if match:
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(json.dumps({"Text": match["Text"]}).encode())
            else:
                self.send_response(404)
                self.end_headers()
        else:
            self.send_response(404)
            self.end_headers()

    def log_message(self, format, *args):
        pass


class ReusableTCPServer(socketserver.TCPServer):
    allow_reuse_address = True


class ReusableHTTPServer(HTTPServer):
    allow_reuse_address = True


def is_port_in_use(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        return s.connect_ex(("127.0.0.1", port)) == 0


def start_mock_mailpit():
    smtp_server = None
    http_server = None

    if not is_port_in_use(1025):
        try:
            smtp_server = ReusableTCPServer(("127.0.0.1", 1025), SMTPHandler)
            t1 = threading.Thread(target=smtp_server.serve_forever, daemon=True)
            t1.start()
        except Exception as e:
            logger.warning(f"Failed to start mock SMTP server on 1025: {e}")

    if not is_port_in_use(8025):
        try:
            http_server = ReusableHTTPServer(("127.0.0.1", 8025), HTTPHandler)
            t2 = threading.Thread(target=http_server.serve_forever, daemon=True)
            t2.start()
        except Exception as e:
            logger.warning(f"Failed to start mock HTTP server on 8025: {e}")

    return smtp_server, http_server
