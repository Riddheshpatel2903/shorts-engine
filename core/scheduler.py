"""
Content Publishing Calendar & Slot Scheduler Engine.

Features:
1. Manages calendar slots (e.g. 09:00 AM, 12:00 PM, 06:00 PM) across days and weeks.
2. Tracks persistent schedule registry in workspace/publishing_schedule.json.
3. Automatically attaches stored .meta.json captions and titles with each scheduled video.
4. Auto-fills upcoming empty slots with ready unscheduled shorts.
5. Executes visible automated publishing to YouTube Shorts and Instagram Reels.
"""

import os
import json
import time
import logging
import threading
from datetime import datetime, date, timedelta
from pathlib import Path
from typing import Dict, Any, List, Optional

from config import WORKSPACE_DIR, OUTPUT_DIR, DOWNLOADS_DIR
from core.exporter import exporter
from core.publisher import publisher

logger = logging.getLogger("ViralShortsEngine.Scheduler")

SCHEDULE_FILE = Path(WORKSPACE_DIR) / "publishing_schedule.json"
# 12-Hour Daytime Window (Morning to Night: 09:00 AM to 09:00 PM in 30-minute intervals)
DAILY_SLOTS = [
    "09:00 AM", "09:30 AM", "10:00 AM", "10:30 AM", "11:00 AM", "11:30 AM",
    "12:00 PM", "12:30 PM", "01:00 PM", "01:30 PM", "02:00 PM", "02:30 PM",
    "03:00 PM", "03:30 PM", "04:00 PM", "04:30 PM", "05:00 PM", "05:30 PM",
    "06:00 PM", "06:30 PM", "07:00 PM", "07:30 PM", "08:00 PM", "08:30 PM",
    "09:00 PM"
]

__all__ = [
    "scheduler",
    "scheduler_daemon",
    "DAILY_SLOTS",
    "ContentScheduler",
    "BackgroundSchedulerDaemon"
]


class ContentScheduler:
    """
    Publishing Calendar & Schedule Management Engine.
    """

    def __init__(self):
        self.schedule_file = SCHEDULE_FILE
        self._active_uploads = set()
        self._ensure_file()

    def _ensure_file(self):
        if not self.schedule_file.exists():
            self._save({})

    def _load(self) -> Dict[str, Any]:
        try:
            if self.schedule_file.exists():
                with open(self.schedule_file, "r", encoding="utf-8") as f:
                    return json.load(f)
        except Exception as e:
            logger.error(f"Failed to read publishing schedule: {e}")
        return {}

    def _save(self, data: Dict[str, Any]):
        try:
            with open(self.schedule_file, "w", encoding="utf-8") as f:
                json.dump(data, f, indent=2, ensure_ascii=False)
        except Exception as e:
            logger.error(f"Failed to save publishing schedule: {e}")

    @staticmethod
    def make_slot_key(date_str: str, time_slot: str) -> str:
        """Constructs a unique identifier for a calendar slot."""
        clean_time = time_slot.replace(" ", "").replace(":", "")
        return f"{date_str}_{clean_time}"

    def get_schedule(self) -> Dict[str, Any]:
        """Returns the full publishing schedule dictionary."""
        return self._load()

    def get_slot(self, date_str: str, time_slot: str) -> Optional[Dict[str, Any]]:
        """Gets slot details by date and time slot."""
        key = self.make_slot_key(date_str, time_slot)
        return self._load().get(key)

    def schedule_short(
        self,
        date_str: str,
        time_slot: str,
        video_path: str,
        platforms: Optional[List[str]] = None,
        custom_title: Optional[str] = None,
        custom_caption: Optional[str] = None,
        custom_tags: Optional[str] = None
    ) -> Dict[str, Any]:
        """
        Schedules a short to a calendar date & time slot.
        Loads stored .meta.json caption and title automatically unless overridden.
        """
        v_path = Path(video_path)
        if not v_path.exists():
            return {"success": False, "error": f"Video file not found: {video_path}"}

        # 1. Retrieve stored content-accurate metadata from sidecar .meta.json
        stored_meta = exporter.get_clip_metadata(v_path)
        effective_title = custom_title or stored_meta.get("title") or v_path.stem
        effective_caption = custom_caption or stored_meta.get("instagram_caption") or stored_meta.get("caption") or effective_title
        effective_tags = custom_tags or stored_meta.get("hashtags") or "#shorts #viral #reels"

        chosen_platforms = platforms or ["youtube", "instagram"]
        slot_key = self.make_slot_key(date_str, time_slot)

        schedule = self._load()
        slot_data = {
            "slot_key": slot_key,
            "date": date_str,
            "time_slot": time_slot,
            "video_path": str(v_path),
            "video_name": v_path.name,
            "title": effective_title,
            "caption": effective_caption,
            "hashtags": effective_tags,
            "platforms": chosen_platforms,
            "status": "scheduled",  # scheduled | published | failed
            "scheduled_at": datetime.now().isoformat(),
            "published_at": None,
            "urls": {}
        }

        schedule[slot_key] = slot_data
        self._save(schedule)
        logger.info(f"Scheduled '{v_path.name}' to slot {slot_key} ({chosen_platforms})")

        return {"success": True, "slot": slot_data}

    def unschedule_slot(self, date_str: str, time_slot: str) -> bool:
        """Removes a scheduled video from a time slot."""
        slot_key = self.make_slot_key(date_str, time_slot)
        schedule = self._load()
        if slot_key in schedule:
            del schedule[slot_key]
            self._save(schedule)
            logger.info(f"Unscheduled slot: {slot_key}")
            return True
        return False

    def unschedule_by_path(self, video_path: str) -> bool:
        """Removes any calendar scheduled slots referencing this video deliverable."""
        schedule = self._load()
        v_name = Path(video_path).name
        to_del = [
            k for k, v in schedule.items()
            if v.get("video_path") == video_path or v.get("video_name") == v_name
        ]
        if to_del:
            for k in to_del:
                del schedule[k]
            self._save(schedule)
            logger.info(f"Removed {len(to_del)} calendar slots referencing {v_name}")
            return True
        return False

    def list_all_available_shorts(self) -> List[Dict[str, Any]]:
        """
        Scans workspace/output and workspace/downloads/viral_reels for 9:16 Shorts.
        Enriches each short with its stored .meta.json, size, and scheduling status.
        """
        schedule = self._load()
        scheduled_paths = {entry.get("video_path") for entry in schedule.values() if entry.get("video_path")}
        scheduled_names = {entry.get("video_name") for entry in schedule.values() if entry.get("video_name")}

        search_dirs = [
            OUTPUT_DIR,
            Path(DOWNLOADS_DIR) / "viral_reels",
            Path(r"C:\Users\patel\OneDrive\Desktop\Personal_Works\ViralShortsEngine\workspace\output"),
            Path(r"C:\Users\patel\OneDrive\Desktop\Personal_Works\ViralShortsEngine\workspace\downloads\viral_reels")
        ]

        candidates: List[Path] = []
        for s_dir in search_dirs:
            if s_dir.exists():
                try:
                    for p in s_dir.glob("*.mp4"):
                        if p.is_file() and p.stat().st_size > 0:
                            candidates.append(p)
                except Exception:
                    pass

        # De-duplicate by resolved path and filename
        seen_names = set()
        unique_paths = []
        for p in candidates:
            if p.name not in seen_names:
                seen_names.add(p.name)
                unique_paths.append(p)

        unique_paths.sort(key=lambda p: p.stat().st_mtime, reverse=True)

        results = []
        for p in unique_paths:
            # Check if it is a 16:9 long video
            is_long = "long_" in p.name.lower() or "compilation" in p.name.lower()
            if is_long:
                continue

            meta = exporter.get_clip_metadata(p)
            str_path = str(p)
            is_scheduled = (str_path in scheduled_paths) or (p.name in scheduled_names)

            # Extract viral score hint
            viral_score = meta.get("viral_score", 92)
            if not isinstance(viral_score, (int, float)):
                viral_score = 92

            size_mb = p.stat().st_size / (1024 * 1024)

            results.append({
                "path": str_path,
                "name": p.name,
                "stem": p.stem,
                "size_mb": round(size_mb, 2),
                "is_scheduled": is_scheduled,
                "title": meta.get("title") or p.stem,
                "caption": meta.get("instagram_caption") or meta.get("caption") or "",
                "hashtags": meta.get("hashtags") or "#shorts #viral #reels",
                "viral_score": int(viral_score),
                "mtime": p.stat().st_mtime
            })

        return results

    def list_unscheduled_shorts(self) -> List[Dict[str, Any]]:
        """Returns only the ready shorts that have not been scheduled yet."""
        return [s for s in self.list_all_available_shorts() if not s["is_scheduled"]]

    def find_next_available_slot(self, start_date_str: Optional[str] = None, days_ahead: int = 3) -> tuple:
        """
        Finds the very next empty 12-hour daytime slot across the specified day window
        (Today, Tomorrow, Day after Tomorrow). Returns (date_str, time_slot).
        """
        schedule = self._load()
        start = datetime.strptime(start_date_str, "%Y-%m-%d").date() if start_date_str else date.today()

        for day_offset in range(days_ahead):
            current_date = start + timedelta(days=day_offset)
            date_key = current_date.strftime("%Y-%m-%d")

            for slot_time in DAILY_SLOTS:
                slot_key = self.make_slot_key(date_key, slot_time)
                if slot_key not in schedule:
                    return (date_key, slot_time)

        # If all slots in window are booked, return first slot of the next day
        fallback_date = (start + timedelta(days=days_ahead)).strftime("%Y-%m-%d")
        return (fallback_date, DAILY_SLOTS[0])

    def auto_fill_3days(self, start_date_str: Optional[str] = None) -> int:
        """
        Auto-populates empty upcoming calendar slots over the 3-day window
        (Today, Tomorrow, Day after Tomorrow) with ready unscheduled viral shorts.
        Returns count of newly scheduled shorts.
        """
        unscheduled = self.list_unscheduled_shorts()
        if not unscheduled:
            return 0

        schedule = self._load()
        start = datetime.strptime(start_date_str, "%Y-%m-%d").date() if start_date_str else date.today()

        scheduled_count = 0
        u_idx = 0

        for day_offset in range(3):
            current_date = start + timedelta(days=day_offset)
            date_key = current_date.strftime("%Y-%m-%d")

            for slot_time in DAILY_SLOTS:
                if u_idx >= len(unscheduled):
                    break

                slot_key = self.make_slot_key(date_key, slot_time)
                if slot_key not in schedule:
                    short_item = unscheduled[u_idx]
                    self.schedule_short(
                        date_str=date_key,
                        time_slot=slot_time,
                        video_path=short_item["path"],
                        platforms=["youtube", "instagram"],
                        custom_title=short_item.get("title"),
                        custom_caption=short_item.get("caption"),
                        custom_tags=short_item.get("hashtags")
                    )
                    scheduled_count += 1
                    u_idx += 1

            if u_idx >= len(unscheduled):
                break

        return scheduled_count

    def auto_fill_week(self, start_date_str: Optional[str] = None) -> int:
        """
        Auto-populates empty upcoming calendar slots over the next 7 days
        with ready unscheduled viral shorts. Returns count of newly scheduled shorts.
        """
        unscheduled = self.list_unscheduled_shorts()
        if not unscheduled:
            return 0

        schedule = self._load()
        start = datetime.strptime(start_date_str, "%Y-%m-%d").date() if start_date_str else date.today()

        scheduled_count = 0
        u_idx = 0

        for day_offset in range(7):
            current_date = start + timedelta(days=day_offset)
            date_key = current_date.strftime("%Y-%m-%d")

            for slot_time in DAILY_SLOTS:
                if u_idx >= len(unscheduled):
                    break

                slot_key = self.make_slot_key(date_key, slot_time)
                if slot_key not in schedule:
                    short_item = unscheduled[u_idx]
                    self.schedule_short(
                        date_str=date_key,
                        time_slot=slot_time,
                        video_path=short_item["path"],
                        platforms=["youtube", "instagram"],
                        custom_title=short_item.get("title"),
                        custom_caption=short_item.get("caption"),
                        custom_tags=short_item.get("hashtags")
                    )
                    scheduled_count += 1
                    u_idx += 1

            if u_idx >= len(unscheduled):
                break

        return scheduled_count

    def publish_slot_now(self, slot_key: str) -> Dict[str, Any]:
        """
        Immediately publishes the video in the specified scheduled slot
        using stored .meta.json captions and titles.
        """
        schedule = self._load()
        slot = schedule.get(slot_key)
        if not slot:
            return {"success": False, "error": f"Slot '{slot_key}' not found in schedule."}

        v_path = Path(slot["video_path"])
        if not v_path.exists():
            return {"success": False, "error": f"Video deliverable missing: {v_path}"}

        platforms = slot.get("platforms", ["youtube", "instagram"])
        results = {}

        # 1. YouTube Shorts Upload
        if "youtube" in platforms:
            yt_res = publisher.publish_to_youtube(
                video_path=str(v_path),
                title=slot.get("title", v_path.stem),
                description=slot.get("caption", ""),
                tags=slot.get("hashtags", "")
            )
            results["youtube"] = yt_res
            if yt_res.get("success"):
                slot.setdefault("urls", {})["youtube"] = yt_res.get("url")

        # 2. Instagram Reels Upload
        if "instagram" in platforms:
            full_caption = f"{slot.get('caption', '')}\n\n{slot.get('hashtags', '')}".strip()
            ig_res = publisher.publish_to_instagram(
                video_url_or_path=str(v_path),
                caption=full_caption
            )
            results["instagram"] = ig_res
            if ig_res.get("success"):
                slot.setdefault("urls", {})["instagram"] = ig_res.get("url")

        # Update slot status
        has_success = any(r.get("success") for r in results.values() if isinstance(r, dict))
        slot["status"] = "published" if has_success else "failed"
        slot["published_at"] = datetime.now().isoformat()
        slot["publish_results"] = results

        schedule[slot_key] = slot
        self._save(schedule)

        return {"success": has_success, "slot": slot, "results": results}

    def check_and_publish_due_slots(self) -> List[Dict[str, Any]]:
        """
        Actively checks schedule for slots whose date and time have arrived.
        Automatically triggers publishing to YouTube Shorts & Instagram Reels.
        """
        schedule = self._load()
        now = datetime.now()
        executed = []

        for slot_key, slot in list(schedule.items()):
            if slot.get("status") != "scheduled":
                continue
            d_str = slot.get("date")
            t_str = slot.get("time_slot")
            if not d_str or not t_str:
                continue

            try:
                slot_dt = datetime.strptime(f"{d_str} {t_str}", "%Y-%m-%d %I:%M %p")
            except Exception as e:
                logger.warning(f"Could not parse slot time {d_str} {t_str}: {e}")
                continue

            # If current time is equal to or past scheduled time:
            if now >= slot_dt:
                if slot_key in self._active_uploads:
                    continue
                self._active_uploads.add(slot_key)
                logger.info(f"⏰ Scheduled slot '{slot_key}' is DUE (scheduled: {slot_dt}, now: {now}). Starting automated upload...")
                try:
                    res = self.publish_slot_now(slot_key)
                    executed.append({"slot_key": slot_key, "title": slot.get("title"), "result": res})
                    logger.info(f"Automated upload for '{slot_key}' finished. Success: {res.get('success')}")
                except Exception as ex:
                    logger.error(f"Error during automated publish of '{slot_key}': {ex}")
                finally:
                    self._active_uploads.discard(slot_key)

        return executed

    def get_next_due_slot(self) -> Optional[Dict[str, Any]]:
        """
        Finds the earliest upcoming scheduled slot that has not been published yet.
        Returns details and time remaining in minutes/seconds.
        """
        schedule = self._load()
        now = datetime.now()
        upcoming = []

        for slot_key, slot in schedule.items():
            if slot.get("status") != "scheduled":
                continue
            d_str = slot.get("date")
            t_str = slot.get("time_slot")
            if not d_str or not t_str:
                continue
            try:
                slot_dt = datetime.strptime(f"{d_str} {t_str}", "%Y-%m-%d %I:%M %p")
            except Exception:
                continue

            diff = (slot_dt - now).total_seconds()
            upcoming.append((diff, slot_dt, slot_key, slot))

        if not upcoming:
            return None

        # Sort by closest time
        upcoming.sort(key=lambda x: x[0])
        diff_sec, slot_dt, slot_key, slot = upcoming[0]
        return {
            "slot_key": slot_key,
            "title": slot.get("title", slot.get("video_name", "Video")),
            "date": slot.get("date"),
            "time_slot": slot.get("time_slot"),
            "datetime": slot_dt.isoformat(),
            "seconds_remaining": max(0, int(diff_sec)),
            "minutes_remaining": max(0, int(diff_sec // 60)),
            "is_due_now": diff_sec <= 0
        }


class BackgroundSchedulerDaemon:
    """
    Background daemon thread that continuously monitors publishing_schedule.json.
    Whenever a slot's scheduled time arrives, it automatically executes upload
    and publishing to YouTube Shorts and Instagram Reels.
    """
    def __init__(self, scheduler_inst: ContentScheduler, check_interval_sec: int = 15):
        self.scheduler = scheduler_inst
        self.check_interval_sec = check_interval_sec
        self._thread = None
        self._running = False
        self._last_check = None
        self._last_published = []
        self._lock = threading.Lock()

    def start(self):
        with self._lock:
            if self._running and self._thread and self._thread.is_alive():
                return
            self._running = True
            self._thread = threading.Thread(target=self._run_loop, daemon=True, name="AutoPublisherDaemon")
            self._thread.start()
            logger.info("🟢 Background Auto-Publish Scheduler Daemon started (interval: %ds).", self.check_interval_sec)

    def stop(self):
        with self._lock:
            self._running = False

    def is_running(self) -> bool:
        return self._running and self._thread is not None and self._thread.is_alive()

    def trigger_check_now(self) -> List[Dict[str, Any]]:
        """Forces an immediate check and upload of any due slots."""
        return self.scheduler.check_and_publish_due_slots()

    def _run_loop(self):
        while self._running:
            try:
                self._last_check = datetime.now()
                res = self.scheduler.check_and_publish_due_slots()
                if res:
                    self._last_published.extend(res)
                    logger.info("Daemon executed %d due uploads at %s", len(res), self._last_check)
            except Exception as e:
                logger.error("Daemon exception during check: %e", e)

            # Sleep in small 0.5s increments for instant clean shutdown
            for _ in range(int(self.check_interval_sec * 2)):
                if not self._running:
                    break
                time.sleep(0.5)

    def get_status(self) -> Dict[str, Any]:
        next_due = self.scheduler.get_next_due_slot()
        return {
            "running": self.is_running(),
            "check_interval_sec": self.check_interval_sec,
            "last_check": self._last_check.isoformat() if self._last_check else None,
            "next_due": next_due,
            "last_published_count": len(self._last_published)
        }


# Global singleton instances
scheduler = ContentScheduler()
scheduler_daemon = BackgroundSchedulerDaemon(scheduler, check_interval_sec=15)
# Auto-start the background publisher daemon
scheduler_daemon.start()
