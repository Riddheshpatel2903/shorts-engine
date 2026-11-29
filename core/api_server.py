"""
Lightweight REST API Server for ViralShorts Studio.
Runs locally on 127.0.0.1:8765 to support real-time mouse drag-and-drop scheduling,
instant video playback, deletion, and background publication status without page refreshes.
"""

import os
import sys
import json
import logging
import mimetypes
import threading
from pathlib import Path
from http.server import HTTPServer, BaseHTTPRequestHandler
from urllib.parse import urlparse, parse_qs
from datetime import date, datetime, timedelta

try:
    from core.scheduler import scheduler, scheduler_daemon, DAILY_SLOTS
except ImportError:
    import importlib
    import core.scheduler
    importlib.reload(core.scheduler)
    from core.scheduler import scheduler, scheduler_daemon, DAILY_SLOTS
from core.cleaner import workspace_cleaner
from core.publisher import publisher

logger = logging.getLogger("ViralShortsEngine.ApiServer")

DEFAULT_PORT = 8765


class SchedulerApiHandler(BaseHTTPRequestHandler):
    """Handles REST API and video streaming requests from the calendar frontend."""

    def _send_cors_headers(self):
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type, Range")
        self.send_header("Access-Control-Expose-Headers", "Content-Range, Content-Length, Accept-Ranges")

    def do_OPTIONS(self):
        self.send_response(200)
        self._send_cors_headers()
        self.end_headers()

    def do_GET(self):
        parsed = urlparse(self.path)
        path = parsed.path
        query = parse_qs(parsed.query)

        if path == "/api/status":
            self._handle_status()
        elif path == "/api/data":
            self._handle_data()
        elif path == "/api/video":
            self._handle_video_stream(query)
        else:
            self.send_response(404)
            self._send_cors_headers()
            self.end_headers()
            self.wfile.write(b'{"error": "Not found"}')

    def do_POST(self):
        parsed = urlparse(self.path)
        path = parsed.path

        content_length = int(self.headers.get("Content-Length", 0))
        body = self.rfile.read(content_length) if content_length > 0 else b"{}"

        try:
            data = json.loads(body.decode("utf-8")) if body else {}
        except Exception:
            data = {}

        if path == "/api/schedule":
            self._handle_schedule(data)
        elif path == "/api/unschedule":
            self._handle_unschedule(data)
        elif path == "/api/delete_video":
            self._handle_delete_video(data)
        elif path == "/api/publish_now":
            self._handle_publish_now(data)
        elif path == "/api/auto_fill_3days":
            self._handle_autofill(data)
        elif path == "/api/check_due_now":
            self._handle_check_due()
        else:
            self.send_response(404)
            self._send_cors_headers()
            self.end_headers()
            self.wfile.write(b'{"error": "Unknown API endpoint"}')

    # Handlers
    def _handle_status(self):
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self._send_cors_headers()
        self.end_headers()
        st = scheduler_daemon.get_status()
        resp = {"success": True, "daemon": st}
        self.wfile.write(json.dumps(resp).encode("utf-8"))

    def _handle_data(self):
        today = date.today()
        three_days = [today + timedelta(days=i) for i in range(3)]
        day_info = []
        for d in three_days:
            label = "🌟 TODAY" if d == today else ("☀️ TOMORROW" if d == today + timedelta(days=1) else "🚀 DAY AFTER")
            day_info.append({
                "date_str": d.strftime("%Y-%m-%d"),
                "label": label,
                "display": d.strftime("%a, %b %d"),
                "is_today": (d == today)
            })

        schedule = scheduler.get_schedule()
        all_shorts = scheduler.list_all_available_shorts()
        daemon_st = scheduler_daemon.get_status()

        resp = {
            "success": True,
            "three_days": day_info,
            "daily_slots": DAILY_SLOTS,
            "schedule": schedule,
            "all_shorts": all_shorts,
            "daemon": daemon_st,
            "server_time": datetime.now().strftime("%Y-%m-%d %I:%M:%S %p")
        }

        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self._send_cors_headers()
        self.end_headers()
        self.wfile.write(json.dumps(resp, ensure_ascii=False).encode("utf-8"))

    def _handle_schedule(self, data: dict):
        video_path = data.get("video_path")
        date_str = data.get("date")
        time_slot = data.get("time_slot")

        if not video_path or not date_str or not time_slot:
            self.send_response(400)
            self.send_header("Content-Type", "application/json")
            self._send_cors_headers()
            self.end_headers()
            self.wfile.write(json.dumps({"success": False, "error": "Missing video_path, date, or time_slot"}).encode("utf-8"))
            return

        res = scheduler.schedule_short(
            date_str=date_str,
            time_slot=time_slot,
            video_path=video_path,
            platforms=data.get("platforms", ["youtube", "instagram"])
        )

        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self._send_cors_headers()
        self.end_headers()
        self.wfile.write(json.dumps(res, ensure_ascii=False).encode("utf-8"))

    def _handle_unschedule(self, data: dict):
        date_str = data.get("date")
        time_slot = data.get("time_slot")
        slot_key = data.get("slot_key")

        if slot_key and "_" in slot_key:
            parts = slot_key.split("_", 1)
            # Reconstruct date and time slot from schedule
            sched = scheduler.get_schedule()
            if slot_key in sched:
                date_str = sched[slot_key].get("date")
                time_slot = sched[slot_key].get("time_slot")

        if not date_str or not time_slot:
            self.send_response(400)
            self.send_header("Content-Type", "application/json")
            self._send_cors_headers()
            self.end_headers()
            self.wfile.write(json.dumps({"success": False, "error": "Could not determine slot"}).encode("utf-8"))
            return

        ok = scheduler.unschedule_slot(date_str, time_slot)
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self._send_cors_headers()
        self.end_headers()
        self.wfile.write(json.dumps({"success": ok}).encode("utf-8"))

    def _handle_delete_video(self, data: dict):
        video_path = data.get("video_path")
        if not video_path:
            self.send_response(400)
            self.send_header("Content-Type", "application/json")
            self._send_cors_headers()
            self.end_headers()
            self.wfile.write(json.dumps({"success": False, "error": "Missing video_path"}).encode("utf-8"))
            return

        scheduler.unschedule_by_path(video_path)
        ok = workspace_cleaner.delete_single_deliverable(video_path)

        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self._send_cors_headers()
        self.end_headers()
        self.wfile.write(json.dumps({"success": ok}).encode("utf-8"))

    def _handle_publish_now(self, data: dict):
        slot_key = data.get("slot_key")
        if not slot_key:
            self.send_response(400)
            self.send_header("Content-Type", "application/json")
            self._send_cors_headers()
            self.end_headers()
            self.wfile.write(json.dumps({"success": False, "error": "Missing slot_key"}).encode("utf-8"))
            return

        res = scheduler.publish_slot_now(slot_key)
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self._send_cors_headers()
        self.end_headers()
        self.wfile.write(json.dumps(res, ensure_ascii=False).encode("utf-8"))

    def _handle_autofill(self, data: dict):
        start_date = data.get("start_date") or date.today().strftime("%Y-%m-%d")
        count = scheduler.auto_fill_3days(start_date)
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self._send_cors_headers()
        self.end_headers()
        self.wfile.write(json.dumps({"success": True, "filled": count}).encode("utf-8"))

    def _handle_check_due(self):
        res = scheduler_daemon.trigger_check_now()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self._send_cors_headers()
        self.end_headers()
        self.wfile.write(json.dumps({"success": True, "published": res}).encode("utf-8"))

    def _handle_video_stream(self, query: dict):
        raw_path = query.get("path", [None])[0]
        if not raw_path:
            self.send_response(400)
            self._send_cors_headers()
            self.end_headers()
            return

        v_file = Path(raw_path).resolve()
        if not v_file.exists() or not v_file.is_file():
            self.send_response(404)
            self._send_cors_headers()
            self.end_headers()
            return

        file_size = v_file.stat().st_size
        range_header = self.headers.get("Range")

        try:
            with open(v_file, "rb") as f:
                if range_header:
                    # Parse range header e.g. "bytes=0-1024"
                    range_val = range_header.strip().lower()
                    if range_val.startswith("bytes="):
                        ranges = range_val[6:].split("-")
                        start = int(ranges[0]) if ranges[0] else 0
                        end = int(ranges[1]) if len(ranges) > 1 and ranges[1] else file_size - 1
                        end = min(end, file_size - 1)
                        length = end - start + 1

                        self.send_response(206)
                        self.send_header("Content-Type", "video/mp4")
                        self.send_header("Content-Range", f"bytes {start}-{end}/{file_size}")
                        self.send_header("Content-Length", str(length))
                        self.send_header("Accept-Ranges", "bytes")
                        self._send_cors_headers()
                        self.end_headers()

                        f.seek(start)
                        self.wfile.write(f.read(length))
                        return

                self.send_response(200)
                self.send_header("Content-Type", "video/mp4")
                self.send_header("Content-Length", str(file_size))
                self.send_header("Accept-Ranges", "bytes")
                self._send_cors_headers()
                self.end_headers()

                # Stream in chunks
                chunk = f.read(1024 * 512)
                while chunk:
                    self.wfile.write(chunk)
                    chunk = f.read(1024 * 512)
        except (ConnectionResetError, BrokenPipeError):
            pass
        except Exception as e:
            logger.debug(f"Video stream error: {e}")

    def log_message(self, format, *args):
        # Keep server silent in console
        pass


class LocalApiServer:
    """Manages the background HTTP API server thread."""

    def __init__(self, port: int = DEFAULT_PORT):
        self.port = port
        self.server = None
        self.thread = None
        self._running = False
        self._lock = threading.Lock()

    def start(self):
        with self._lock:
            if self._running and self.thread and self.thread.is_alive():
                return self.port

            # Attempt to bind to default port or find next available
            for p in range(self.port, self.port + 10):
                try:
                    self.server = HTTPServer(("127.0.0.1", p), SchedulerApiHandler)
                    self.port = p
                    break
                except OSError:
                    continue

            if not self.server:
                logger.error("Could not bind LocalApiServer to any port in range 8765-8775")
                return None

            self._running = True
            self.thread = threading.Thread(target=self.server.serve_forever, daemon=True, name="LocalSchedulerApiServer")
            self.thread.start()
            logger.info(f"🟢 Local Scheduler API Server active on http://127.0.0.1:{self.port}")
            return self.port

    def stop(self):
        with self._lock:
            if self.server:
                try:
                    self.server.shutdown()
                except Exception:
                    pass
                self.server = None
            self._running = False


# Global singleton instance
api_server = LocalApiServer()
api_server.start()
