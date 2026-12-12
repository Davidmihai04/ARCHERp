#!/usr/bin/env python3
"""Local web server and SQLite API for Colaborări cu sens."""

from __future__ import annotations

import base64
import argparse
import hashlib
import hmac
import json
import mimetypes
import os
import re
import secrets
import sqlite3
import threading
import time
import urllib.error
import urllib.request
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from http.client import HTTPException
from contextlib import contextmanager
from http import HTTPStatus
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit, urlencode

ROOT = Path(__file__).resolve().parent
DB_PATH = Path(os.environ.get("INFLUENCER_DB", ROOT / "influencers.sqlite3"))
HOST = os.environ.get("HOST", "127.0.0.1")
PORT = int(os.environ.get("PORT", "8000"))
SESSION_DAYS = 30
PASSWORD_ROUNDS = 310_000
MAX_BODY = 3 * 1024 * 1024
MAX_PHOTO = 2 * 1024 * 1024
ANAF_REQUEST_LOCK = threading.Lock()
ANAF_LAST_REQUEST = 0.0
DOMAINS = {"Fitness", "Beauty", "Lifestyle", "Gaming", "Educație", "Food", "Travel", "Fashion", "Altele"}


def connect_db() -> sqlite3.Connection:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(DB_PATH, timeout=10)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys = ON")
    db.execute("PRAGMA busy_timeout = 10000")
    return db


@contextmanager
def database():
    db = connect_db()
    try:
        yield db
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def init_db() -> None:
    with database() as db:
        db.executescript(
            """
            CREATE TABLE IF NOT EXISTS users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                email TEXT NOT NULL UNIQUE COLLATE NOCASE,
                name TEXT NOT NULL,
                account_type TEXT NOT NULL DEFAULT 'influencer',
                password_salt TEXT NOT NULL,
                password_hash TEXT NOT NULL,
                created_at INTEGER NOT NULL
            );
            CREATE TABLE IF NOT EXISTS channel_metrics (
                owner INTEGER REFERENCES users(id) ON DELETE CASCADE,
                platform TEXT NOT NULL, remote_id TEXT NOT NULL,
                snapshot TEXT NOT NULL, updated INTEGER NOT NULL,
                PRIMARY KEY(owner,platform)
            );
            CREATE TABLE IF NOT EXISTS channel_auth (
                state TEXT PRIMARY KEY, session TEXT NOT NULL, platform TEXT NOT NULL,
                expires INTEGER NOT NULL
            );
            CREATE TABLE IF NOT EXISTS wall_posts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                author INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                body TEXT NOT NULL, link TEXT NOT NULL, mime TEXT NOT NULL,
                clip BLOB, created INTEGER NOT NULL
            );
            CREATE INDEX IF NOT EXISTS wall_author ON wall_posts(author,id);
            CREATE TABLE IF NOT EXISTS first_follows (
                member INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                target INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                started INTEGER NOT NULL, PRIMARY KEY(member,target)
            );
            CREATE INDEX IF NOT EXISTS recent_follows ON first_follows(started,target);
            CREATE TABLE IF NOT EXISTS wall_actions (
                member INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                kind TEXT NOT NULL, target INTEGER NOT NULL, action TEXT NOT NULL,
                PRIMARY KEY(kind,target,action,member)
            );
            CREATE TABLE IF NOT EXISTS confirmations (
                id INTEGER PRIMARY KEY,
                sender INTEGER NOT NULL REFERENCES users(id),
                recipient INTEGER NOT NULL REFERENCES users(id) CHECK(recipient<>sender),
                sender_name TEXT NOT NULL, recipient_name TEXT NOT NULL,
                sender_identity TEXT NOT NULL, recipient_identity TEXT NOT NULL,
                kind TEXT NOT NULL CHECK(kind IN ('payment','activity')),
                campaign TEXT NOT NULL, reference TEXT NOT NULL, amount INTEGER,
                created INTEGER NOT NULL, state TEXT NOT NULL DEFAULT 'pending',
                decided INTEGER, reason TEXT
            );
            CREATE UNIQUE INDEX IF NOT EXISTS confirmation_reference
                ON confirmations(sender,kind,reference COLLATE NOCASE) WHERE state!='disputed';
            CREATE INDEX IF NOT EXISTS confirmation_inbox ON confirmations(recipient);
            CREATE TABLE IF NOT EXISTS campaign_results (
                id INTEGER PRIMARY KEY,
                owner INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                partner TEXT NOT NULL, campaign TEXT NOT NULL, day TEXT NOT NULL,
                platform TEXT NOT NULL, media TEXT NOT NULL,
                views INTEGER NOT NULL, likes INTEGER NOT NULL, comments INTEGER NOT NULL,
                income INTEGER, cost INTEGER, source TEXT NOT NULL, updated INTEGER NOT NULL,
                UNIQUE(owner, platform, media)
            );
            CREATE TABLE IF NOT EXISTS sessions (
                token_hash TEXT PRIMARY KEY,
                user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                expires_at INTEGER NOT NULL
            );
            CREATE INDEX IF NOT EXISTS sessions_expiry ON sessions(expires_at);
            CREATE TABLE IF NOT EXISTS profiles (
                user_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
                name TEXT NOT NULL,
                name_key TEXT NOT NULL DEFAULT '',
                photo TEXT NOT NULL DEFAULT '',
                domain TEXT NOT NULL,
                platforms TEXT NOT NULL,
                engagement REAL NOT NULL DEFAULT 0,
                audience_age TEXT NOT NULL DEFAULT '',
                audience_country TEXT NOT NULL DEFAULT '',
                interests TEXT NOT NULL DEFAULT '',
                rates TEXT NOT NULL DEFAULT '',
                collaborations TEXT NOT NULL DEFAULT '',
                portfolio TEXT NOT NULL DEFAULT '',
                social_platform TEXT NOT NULL DEFAULT '',
                social_username TEXT NOT NULL DEFAULT '',
                verification_code TEXT NOT NULL DEFAULT '',
                verification_status TEXT NOT NULL DEFAULT 'pending',
                verified_at INTEGER,
                is_public INTEGER NOT NULL DEFAULT 1,
                updated_at INTEGER NOT NULL
            );
            CREATE TABLE IF NOT EXISTS business_profiles (
                user_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
                brand_name TEXT NOT NULL,
                brand_key TEXT NOT NULL DEFAULT '',
                logo TEXT NOT NULL DEFAULT '',
                legal_name TEXT NOT NULL,
                cui TEXT NOT NULL,
                cui_normalized TEXT NOT NULL DEFAULT '',
                verification_status TEXT NOT NULL DEFAULT 'pending',
                verified_at INTEGER,
                domain TEXT NOT NULL,
                company_size TEXT NOT NULL,
                headquarters TEXT NOT NULL,
                website TEXT NOT NULL DEFAULT '',
                socials TEXT NOT NULL DEFAULT '',
                description TEXT NOT NULL,
                mission_values TEXT NOT NULL,
                products_services TEXT NOT NULL,
                proof_source_type TEXT NOT NULL DEFAULT '',
                proof_source_url TEXT NOT NULL DEFAULT '',
                verification_code TEXT NOT NULL DEFAULT '',
                is_public INTEGER NOT NULL DEFAULT 1,
                updated_at INTEGER NOT NULL
            );
            CREATE TABLE IF NOT EXISTS company_registry_cache (
                cui_normalized TEXT PRIMARY KEY,
                legal_name TEXT NOT NULL,
                address TEXT NOT NULL DEFAULT '',
                caen TEXT NOT NULL DEFAULT '',
                status TEXT NOT NULL DEFAULT '',
                fetched_at INTEGER NOT NULL
            );
            CREATE TABLE IF NOT EXISTS business_cui_checks (
                user_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
                cui_normalized TEXT NOT NULL,
                checked_at INTEGER NOT NULL
            );
            CREATE TABLE IF NOT EXISTS business_verification_claims (
                user_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
                cui_normalized TEXT NOT NULL,
                proof_source_type TEXT NOT NULL,
                proof_source_url TEXT NOT NULL,
                verification_code TEXT NOT NULL,
                created_at INTEGER NOT NULL
            );
            """
        )
        user_columns = {row[1] for row in db.execute("PRAGMA table_info(users)").fetchall()}
        if "account_type" not in user_columns:
            db.execute("ALTER TABLE users ADD COLUMN account_type TEXT NOT NULL DEFAULT 'influencer'")
        business_columns = {row[1] for row in db.execute("PRAGMA table_info(business_profiles)").fetchall()}
        business_migrations = {
            "brand_key": "TEXT NOT NULL DEFAULT ''",
            "cui_normalized": "TEXT NOT NULL DEFAULT ''",
            "verification_status": "TEXT NOT NULL DEFAULT 'pending'",
            "verified_at": "INTEGER",
            "proof_source_type": "TEXT NOT NULL DEFAULT ''",
            "proof_source_url": "TEXT NOT NULL DEFAULT ''",
            "verification_code": "TEXT NOT NULL DEFAULT ''",
        }
        for name, declaration in business_migrations.items():
            if name not in business_columns:
                db.execute(f"ALTER TABLE business_profiles ADD COLUMN {name} {declaration}")
        legacy_businesses = db.execute("SELECT user_id,brand_name,cui FROM business_profiles WHERE brand_key='' OR cui_normalized=''").fetchall()
        for row in legacy_businesses:
            db.execute("UPDATE business_profiles SET brand_key=?,cui_normalized=? WHERE user_id=?",
                       (row["brand_name"].casefold(), re.sub(r"\D", "", row["cui"]), row["user_id"]))
        columns = {row[1] for row in db.execute("PRAGMA table_info(profiles)").fetchall()}
        migrations = {
            "name_key": "TEXT NOT NULL DEFAULT ''",
            "social_platform": "TEXT NOT NULL DEFAULT ''",
            "social_username": "TEXT NOT NULL DEFAULT ''",
            "verification_code": "TEXT NOT NULL DEFAULT ''",
            "verification_status": "TEXT NOT NULL DEFAULT 'pending'",
            "verified_at": "INTEGER",
        }
        for name, declaration in migrations.items():
            if name not in columns:
                db.execute(f"ALTER TABLE profiles ADD COLUMN {name} {declaration}")
        legacy_names = db.execute("SELECT user_id,name FROM profiles WHERE name_key='' OR name_key IS NULL").fetchall()
        for row in legacy_names:
            db.execute("UPDATE profiles SET name_key=? WHERE user_id=?", (row["name"].casefold(), row["user_id"]))
        pending = db.execute("SELECT user_id FROM profiles WHERE verification_code='' OR verification_code IS NULL").fetchall()
        for row in pending:
            db.execute("UPDATE profiles SET verification_code=? WHERE user_id=?", (secrets.token_hex(4).upper(), row["user_id"]))
        db.execute("CREATE UNIQUE INDEX IF NOT EXISTS profiles_unique_public_name ON profiles(name COLLATE NOCASE)")
        db.execute("CREATE UNIQUE INDEX IF NOT EXISTS profiles_unique_public_name_unicode ON profiles(name_key)")
        db.execute("CREATE UNIQUE INDEX IF NOT EXISTS profiles_unique_social_username ON profiles(social_platform, social_username COLLATE NOCASE) WHERE social_username<>''")
        db.execute("CREATE UNIQUE INDEX IF NOT EXISTS businesses_unique_brand_key ON business_profiles(brand_key)")
        db.execute("CREATE UNIQUE INDEX IF NOT EXISTS businesses_unique_cui ON business_profiles(cui_normalized)")


def password_digest(password: str, salt_hex: str) -> str:
    return hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), bytes.fromhex(salt_hex), PASSWORD_ROUNDS).hex()


def linked_audience(db, owner, platform, username):
    row = db.execute("SELECT snapshot FROM channel_metrics WHERE owner=? AND platform=? AND updated>?",
                     (owner, platform, int(time.time()) - 28*86400)).fetchone()
    if row:
        metrics = json.loads(row["snapshot"])
        if metrics.get("authorized") and metrics.get("username") and metrics["username"].casefold() == username.casefold():
            return metrics.get("audience")
    return None


def profile_dict(db, row: sqlite3.Row, include_private: bool = False) -> dict:
    count = linked_audience(db, row["user_id"], row["social_platform"], row["social_username"])
    profile = {
        "id": row["user_id"],
        "name": row["name"],
        "photo": row["photo"],
        "domain": row["domain"],
        "platforms": f"{row['social_platform']}: {count}" if count is not None else "",
        "engagement": None,
        "audience_age": row["audience_age"],
        "audience_country": row["audience_country"],
        "interests": row["interests"],
        "rates": row["rates"],
        "collaborations": row["collaborations"],
        "portfolio": row["portfolio"],
        "social_platform": row["social_platform"],
        "social_username": row["social_username"],
        "verification_status": row["verification_status"],
        "is_public": bool(row["is_public"]),
    }
    if include_private:
        profile["verification_code"] = row["verification_code"]
        profile["verified_at"] = row["verified_at"]
    return profile


def business_profile_dict(row: sqlite3.Row) -> dict:
    return {
        "id": row["user_id"],
        "brand_name": row["brand_name"],
        "logo": row["logo"],
        "legal_name": row["legal_name"],
        "cui": row["cui"],
        "verification_status": row["verification_status"],
        "domain": row["domain"],
        "company_size": row["company_size"],
        "headquarters": row["headquarters"],
        "website": row["website"],
        "socials": row["socials"],
        "description": row["description"],
        "mission_values": row["mission_values"],
        "products_services": row["products_services"],
        "is_public": bool(row["is_public"]),
    }


CHANNELS = {
    "YouTube": ("https://accounts.google.com/o/oauth2/v2/auth", "https://oauth2.googleapis.com/token",
                "https://www.googleapis.com/auth/youtube.readonly https://www.googleapis.com/auth/yt-analytics.readonly"),
    "Instagram": ("https://www.instagram.com/oauth/authorize", "https://api.instagram.com/oauth/access_token",
                  "instagram_business_basic,instagram_business_manage_insights"),
    "TikTok": ("https://www.tiktok.com/v2/auth/authorize/", "https://open.tiktokapis.com/v2/oauth/token/",
               "user.info.basic,user.info.profile,user.info.stats,video.list"),
}


def channel_config(platform):
    origin = os.environ.get("ARCHER_ORIGIN", "").rstrip("/")
    client = os.environ.get(platform.upper() + "_CLIENT_ID")
    secret = os.environ.get(platform.upper() + "_CLIENT_SECRET")
    if not client or not secret or not re.fullmatch(r"https://[\w.-]+(:\d+)?", origin):
        if not (client and secret and platform == "YouTube" and
                re.fullmatch(r"http://(localhost|127\.0\.0\.1):\d+", origin)):
            return None
    key = "client_key" if platform == "TikTok" else "client_id"
    return {key: client, "redirect_uri": origin + "/api/channels/callback/" + platform}, secret


class NoChannelRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def channel_request(url, token=None, body=None, form=False):
    headers = {"Accept": "application/json"}
    if token:
        headers["Authorization"] = "Bearer " + token
    data = None
    if body is not None:
        headers["Content-Type"] = "application/x-www-form-urlencoded" if form else "application/json"
        data = (urlencode(body) if form else json.dumps(body)).encode()
    request = urllib.request.Request(url, headers=headers, data=data)
    try:
        with urllib.request.build_opener(NoChannelRedirect).open(request, timeout=12) as res:
            result = json.loads(res.read(512000))
        if not isinstance(result, dict) or result.get("error", {}).get("code") not in (None, "ok", 0):
            raise ValueError()
        return result
    except (OSError, HTTPException, AttributeError, ValueError):
        raise ValueError("Platforma nu a răspuns sau a refuzat accesul. Verifică permisiunile și valabilitatea tokenului.") from None


def channel_snapshot(platform, token):
    if not isinstance(token, str) or not re.fullmatch(r"[!-~]{5,4096}", token):
        raise ValueError("Este necesar un token de acces valid emis de această platformă.")
    today = datetime.now(timezone.utc).date()
    start, end = today - timedelta(days=28), today - timedelta(days=1)
    period = f"{start:%d.%m.%Y} – {end:%d.%m.%Y}"
    total = "Total cont"
    views = likes = audience = None
    view_label = like_label = period
    try:
        if platform == "YouTube":
            channel = channel_request("https://www.googleapis.com/youtube/v3/channels?part=snippet,statistics&mine=true", token)["items"][0]
            remote, name = channel["id"], channel["snippet"]["title"]
            handle = channel["snippet"].get("customUrl", "")
            username = handle[1:] if handle.startswith("@") else ""
            stats = channel["statistics"]
            if not stats.get("hiddenSubscriberCount"):
                audience = stats.get("subscriberCount")
            views, view_label = stats.get("viewCount"), total
            params = urlencode(dict(ids="channel==" + remote, startDate=start, endDate=end, metrics="likes"))
            report = channel_request("https://youtubeanalytics.googleapis.com/v2/reports?" + params, token)
            if report.get("rows"):
                likes = report["rows"][0][0]
        elif platform == "Instagram":
            graph = "https://graph.instagram.com/v25.0/"
            account = channel_request(graph + "me?fields=user_id,username,followers_count", token)
            remote, name = str(account["user_id"]), "@" + account["username"]
            username = account["username"]
            if not remote.isdigit():
                raise KeyError()
            audience = account.get("followers_count")
            params = urlencode(dict(metric="views,likes", period="day", metric_type="total_value",
                                    since=start.isoformat(), until=today.isoformat()))
            metrics = channel_request(graph + remote + "/insights?" + params, token)["data"]
            values = {row["name"]: row.get("total_value", {}).get("value") for row in metrics}
            views, likes = values.get("views"), values.get("likes")
        else:
            api = "https://open.tiktokapis.com/v2/"
            try:
                account = channel_request(api + "user/info/?fields=open_id,display_name,username,follower_count,likes_count", token)["data"]["user"]
            except ValueError:
                account = channel_request(api + "user/info/?fields=open_id,display_name,follower_count,likes_count", token)["data"]["user"]
            username = account.get("username", "")
            remote, name = account["open_id"], account["display_name"]
            audience, likes, like_label = account.get("follower_count"), account.get("likes_count"), total
            videos = channel_request(api + "video/list/?fields=id,view_count", token, {"max_count":20})["data"]["videos"]
            view_label = f"Clipuri publice recente ({len(videos)})"
            if videos and all(v.get("view_count") is not None for v in videos):
                views = sum(int(v["view_count"]) for v in videos)
        if not remote or not name or all(v is None for v in (views, likes, audience)):
            raise KeyError()
        return str(remote), dict(name=str(name), username=username, views=None if views is None else int(views),
                                 likes=None if likes is None else int(likes),
                                 audience=None if audience is None else int(audience),
                                 viewLabel=view_label, likeLabel=like_label)
    except (AttributeError, KeyError, IndexError, TypeError, OverflowError):
        raise ValueError("Contul nu a furnizat datele necesare. Verifică tipul contului și permisiunile.") from None




class AppHandler(BaseHTTPRequestHandler):
    server_version = "ColaborariCuSens/1.0"

    def log_message(self, fmt: str, *args: object) -> None:
        if getattr(self, "path", "").startswith("/api/channels/callback/"):
            return
        print(f"[{self.log_date_time_string()}] {self.address_string()} {fmt % args}")

    def end_headers(self) -> None:
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "strict-origin-when-cross-origin")
        self.send_header("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
        super().end_headers()

    def send_json(self, payload: dict, status: int = 200, extra_headers: dict[str, str] | None = None) -> None:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(data)))
        if extra_headers:
            for name, value in extra_headers.items():
                self.send_header(name, value)
        self.end_headers()
        self.wfile.write(data)

    def read_json(self, limit=MAX_BODY) -> dict:
        length = int(self.headers.get("Content-Length", "0"))
        if length <= 0 or length > limit:
            raise ValueError("Cerere goală sau prea mare.")
        raw = self.rfile.read(length)
        try:
            payload = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ValueError("Datele trimise nu sunt valide.") from exc
        if not isinstance(payload, dict):
            raise ValueError("Formatul cererii nu este valid.")
        return payload

    @staticmethod
    def clean_text(value: object, label: str, maximum: int, required: bool = False) -> str:
        if value is None:
            result = ""
        elif isinstance(value, (str, int, float)):
            result = str(value).strip()
        else:
            raise ValueError(f"Câmpul „{label}” nu este valid.")
        if len(result) > maximum:
            raise ValueError(f"Câmpul „{label}” depășește limita de {maximum} caractere.")
        if required and not result:
            raise ValueError(f"Completează câmpul „{label}”.")
        return result

    def current_user(self, db: sqlite3.Connection) -> sqlite3.Row | None:
        cookie = SimpleCookie(self.headers.get("Cookie", ""))
        morsel = cookie.get("ccs_session")
        if not morsel:
            return None
        token_hash = hashlib.sha256(morsel.value.encode("utf-8")).hexdigest()
        row = db.execute(
            "SELECT users.* FROM sessions JOIN users ON users.id=sessions.user_id "
            "WHERE sessions.token_hash=? AND sessions.expires_at>?",
            (token_hash, int(time.time())),
        ).fetchone()
        return row

    def set_session(self, token: str, max_age: int | None) -> str:
        secure = "; Secure" if self.headers.get("X-Forwarded-Proto", "").lower() == "https" else ""
        lifetime = "" if max_age is None else f"; Max-Age={max_age}"
        return f"ccs_session={token}; Path=/; HttpOnly; SameSite=Lax{lifetime}{secure}"

    def start_session(self, db, user_id, payload):
        now = int(time.time())
        lifetime = SESSION_DAYS * 86400 if payload.get("remember", True) is True else None
        previous = SimpleCookie(self.headers.get("Cookie", "")).get("ccs_session")
        if previous:
            db.execute("DELETE FROM sessions WHERE token_hash=?", (hashlib.sha256(previous.value.encode()).hexdigest(),))
        db.execute("DELETE FROM sessions WHERE expires_at<=?", (now,))
        token = secrets.token_urlsafe(32)
        db.execute("INSERT INTO sessions(token_hash,user_id,expires_at) VALUES(?,?,?)",
                   (hashlib.sha256(token.encode()).hexdigest(), user_id, now + (lifetime or 86400)))
        return self.set_session(token, lifetime)

    def channel_session(self):
        session = SimpleCookie(self.headers.get("Cookie", ""))["ccs_session"].value
        return hashlib.sha256(session.encode()).hexdigest()

    def save_channel(self, owner, platform, token):
        remote, metrics = channel_snapshot(platform, token)
        metrics["authorized"] = True
        with database() as db:
            user = self.current_user(db)
            if not user or user["id"] != owner:
                raise ValueError("Sesiunea a expirat.")
            result = db.execute("""
                INSERT INTO channel_metrics(owner,platform,remote_id,snapshot,updated) VALUES(?,?,?,?,?)
                ON CONFLICT(owner,platform) DO UPDATE SET snapshot=excluded.snapshot,updated=excluded.updated
                WHERE remote_id=excluded.remote_id
            """, (owner, platform, remote, json.dumps(metrics), int(time.time())))
            if not result.rowcount:
                raise ValueError("Ai autorizat alt cont. Elimină mai întâi asocierea existentă.")

    def channels(self, payload=None):
        with database() as db:
            user = self.current_user(db)
            if not user:
                return self.send_json({"error":"Autentifică-te pentru a vedea statisticile."}, 401)
            owner = user["id"]
            now = int(time.time())
            db.execute("DELETE FROM channel_auth WHERE expires<=?", (now,))
            db.execute("DELETE FROM channel_metrics WHERE updated<=?", (now-28*86400,))
            if payload is None:
                rows = db.execute("SELECT * FROM channel_metrics WHERE owner=?", (owner,))
                accounts = {r["platform"]:dict(json.loads(r["snapshot"]), updated=r["updated"]) for r in rows if json.loads(r["snapshot"]).get("authorized")}
                return self.send_json({"accounts":accounts, "oauth":[k for k in CHANNELS if channel_config(k)]})
            platform = payload.get("platform")
            action = payload.get("action")
            if not isinstance(platform,str) or platform not in CHANNELS:
                raise ValueError("Platformă necunoscută.")
            if action == "remove":
                db.execute("DELETE FROM channel_metrics WHERE owner=? AND platform=?", (owner,platform))
                db.execute("DELETE FROM channel_auth WHERE session=? AND platform=?", (self.channel_session(),platform))
            elif action == "authorize":
                config = channel_config(platform)
                if not config:
                    raise ValueError("Autorizarea prin platformă nu este configurată.")
                state = secrets.token_urlsafe(32)
                db.execute("INSERT INTO channel_auth VALUES(?,?,?,?)", (state,self.channel_session(),platform,now+600))
                params = dict(config[0], scope=CHANNELS[platform][2], response_type="code", state=state)
                url = CHANNELS[platform][0] + "?" + urlencode(params)
            else:
                raise ValueError("Acțiune necunoscută.")
        if action == "authorize":
            return self.send_json({"url":url})
        self.send_json({"ok":True})

    def channel_callback(self, platform, query):
        outcome = "error"
        try:
            if platform not in CHANNELS or not channel_config(platform):
                raise ValueError()
            with database() as db:
                user = self.current_user(db)
                if not user or not db.execute(
                    "DELETE FROM channel_auth WHERE state=? AND session=? AND platform=? AND expires>?",
                    (query["state"][0],self.channel_session(),platform,int(time.time()))
                ).rowcount:
                    raise ValueError()
            params, secret = channel_config(platform)
            fields = dict(params, client_secret=secret, code=query["code"][0], grant_type="authorization_code")
            token = channel_request(CHANNELS[platform][1], body=fields, form=True)["access_token"]
            self.save_channel(user["id"], platform, token)
            outcome = "ok"
        except (KeyError, ValueError):
            pass
        self.send_response(303)
        self.send_header("Location", "/app.html?profil=edit&sync=" + outcome)
        self.send_header("Cache-Control", "no-store")
        self.end_headers()


    def do_GET(self) -> None:  # noqa: N802
        parsed = urlsplit(self.path)
        path = unquote(parsed.path)
        if path == "/api/channels":
            self.channels()
        elif path.startswith("/api/channels/callback/"):
            self.channel_callback(path.rsplit("/", 1)[1], parse_qs(parsed.query))
        elif path == "/api/trends":
            self.trends()
        elif path == "/api/wall" or re.fullmatch(r"/api/wall/video/[0-9]{1,18}",path):
            self.wall(path, {k:v[0] for k,v in parse_qs(parsed.query).items()})
        elif path == "/api/confirmations":
            self.confirmations()
        elif path == "/api/analytics":
            self.analytics()
        elif path == "/api/profiles":
            self.get_profiles(parse_qs(parsed.query))
        elif re.fullmatch(r"/api/profiles/\d+", path):
            self.get_profile(int(path.rsplit("/", 1)[1]))
        elif path == "/api/businesses":
            self.get_businesses(parse_qs(parsed.query))
        elif re.fullmatch(r"/api/businesses/\d+", path):
            self.get_business(int(path.rsplit("/", 1)[1]))
        elif path == "/api/me":
            self.get_me()
        elif path.startswith("/api/"):
            self.send_json({"error": "Adresa API nu a fost găsită."}, HTTPStatus.NOT_FOUND)
        else:
            self.serve_file(path)

    def do_POST(self) -> None:  # noqa: N802
        path = urlsplit(self.path).path
        try:
            if path == "/api/wall":
                if self.headers.get_content_type() != "application/json":
                    raise ValueError("Format incorect.")
                self.wall(path, {}, True)
                return
            payload = self.read_json()
            if path in {"/api/confirmations", "/api/analytics", "/api/channels"} and self.headers.get_content_type() != "application/json":
                raise ValueError("Formatul cererii nu este acceptat.")
            if path == "/api/channels":
                self.channels(payload)
            elif path == "/api/confirmations":
                self.confirmations(payload)
            elif path == "/api/analytics":
                self.analytics(payload)
            elif path == "/api/signup":
                self.signup(payload)
            elif path == "/api/login":
                self.login(payload)
            elif path == "/api/logout":
                self.logout()
            elif path == "/api/business-lookup":
                self.lookup_business(payload)
            elif path == "/api/business-proof":
                self.start_business_proof(payload)
            else:
                self.send_json({"error": "Adresa API nu a fost găsită."}, HTTPStatus.NOT_FOUND)
        except ValueError as exc:
            self.send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)

    def do_PUT(self) -> None:  # noqa: N802
        if urlsplit(self.path).path != "/api/profile":
            if urlsplit(self.path).path != "/api/business-profile":
                self.send_json({"error": "Adresa API nu a fost găsită."}, HTTPStatus.NOT_FOUND)
                return
        try:
            if urlsplit(self.path).path == "/api/business-profile":
                self.save_business_profile(self.read_json())
            else:
                self.save_profile(self.read_json())
        except ValueError as exc:
            self.send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)

    def get_profiles(self, query: dict[str, list[str]]) -> None:
        search = (query.get("q") or [""])[0].strip()[:100]
        domain = (query.get("domain") or [""])[0].strip()[:50]
        sql = "SELECT * FROM profiles WHERE is_public=1 AND verification_status='approved'"
        args: list[object] = []
        if domain:
            sql += " AND domain=?"
            args.append(domain)
        if search:
            like = f"%{search}%"
            sql += " AND (name LIKE ? OR domain LIKE ? OR social_platform LIKE ? OR interests LIKE ? OR audience_country LIKE ? OR social_username LIKE ?)"
            args.extend([like] * 6)
        sql += " ORDER BY updated_at DESC LIMIT 100"
        with database() as db:
            rows = db.execute(sql, args).fetchall()
            profiles = [profile_dict(db, row) for row in rows]
        self.send_json({"profiles": profiles, "total": len(profiles)})

    def get_profile(self, user_id: int) -> None:
        with database() as db:
            row = db.execute("SELECT * FROM profiles WHERE user_id=? AND is_public=1 AND verification_status='approved'", (user_id,)).fetchone()
            profile = profile_dict(db, row) if row else None
        if not row:
            self.send_json({"error": "Profilul nu există sau nu este public."}, HTTPStatus.NOT_FOUND)
            return
        self.send_json({"profile": profile})

    def get_businesses(self, query: dict[str, list[str]]) -> None:
        search = (query.get("q") or [""])[0].strip()[:100]
        domain = (query.get("domain") or [""])[0].strip()[:100]
        sql = "SELECT * FROM business_profiles WHERE is_public=1 AND verification_status='approved'"
        args: list[object] = []
        if domain:
            sql += " AND domain=?"
            args.append(domain)
        if search:
            like = f"%{search}%"
            sql += " AND (brand_name LIKE ? OR legal_name LIKE ? OR domain LIKE ? OR headquarters LIKE ? OR description LIKE ? OR products_services LIKE ? OR socials LIKE ?)"
            args.extend([like] * 7)
        sql += " ORDER BY updated_at DESC LIMIT 100"
        with database() as db:
            rows = db.execute(sql, args).fetchall()
        businesses = [business_profile_dict(row) for row in rows]
        self.send_json({"businesses": businesses, "total": len(businesses)})

    def get_business(self, user_id: int) -> None:
        with database() as db:
            row = db.execute("SELECT * FROM business_profiles WHERE user_id=? AND is_public=1 AND verification_status='approved'", (user_id,)).fetchone()
        if not row:
            self.send_json({"error": "Profilul business nu există sau nu este public."}, HTTPStatus.NOT_FOUND)
            return
        self.send_json({"business": business_profile_dict(row)})

    def get_me(self) -> None:
        with database() as db:
            user = self.current_user(db)
            if not user:
                self.send_json({"error": "Nu ești autentificat."}, HTTPStatus.UNAUTHORIZED)
                return
            row = db.execute("SELECT * FROM profiles WHERE user_id=?", (user["id"],)).fetchone()
            profile = profile_dict(db, row, include_private=True) if row else None
            business = db.execute("SELECT * FROM business_profiles WHERE user_id=?", (user["id"],)).fetchone()
            business_claim = db.execute("SELECT cui_normalized,proof_source_type,proof_source_url,verification_code,created_at FROM business_verification_claims WHERE user_id=?", (user["id"],)).fetchone()
            overview = None
            if user["account_type"] == "admin":
                overview = dict(db.execute("""
                    SELECT (SELECT count(*) FROM profiles WHERE verification_status='pending') AS creators,
                           (SELECT count(*) FROM business_profiles WHERE verification_status='pending') AS brands
                """).fetchone())
        self.send_json({"overview": overview, "user": {"id": user["id"], "email": user["email"], "name": user["name"], "account_type": user["account_type"]},
                        "profile": profile,
                        "business_profile": business_profile_dict(business) if business else None,
                        "business_claim": dict(business_claim) if business_claim else None})

    def signup(self, payload: dict) -> None:
        email = self.clean_text(payload.get("email"), "e-mail", 254, True).lower()
        name = self.clean_text(payload.get("name"), "nume", 100, True)
        password = self.clean_text(payload.get("password"), "parolă", 200, True)
        account_type = self.clean_text(payload.get("account_type", "influencer"), "tip cont", 20, True)
        if account_type not in {"influencer", "business"}:
            raise ValueError("Alege Influencer sau Business pentru tipul de cont.")
        if not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", email):
            raise ValueError("Adresa de e-mail nu pare validă.")
        if len(password) < 10:
            raise ValueError("Parola trebuie să aibă cel puțin 10 caractere.")
        salt = secrets.token_bytes(16).hex()
        digest = password_digest(password, salt)
        try:
            with database() as db:
                cursor = db.execute(
                    "INSERT INTO users(email,name,account_type,password_salt,password_hash,created_at) VALUES(?,?,?,?,?,?)",
                    (email, name, account_type, salt, digest, int(time.time())),
                )
                user_id = cursor.lastrowid
                cookie = self.start_session(db,user_id,payload)
        except sqlite3.IntegrityError as exc:
            raise ValueError("Există deja un cont cu această adresă de e-mail.") from exc
        self.send_json({"user": {"id": user_id, "email": email, "name": name, "account_type": account_type}}, HTTPStatus.CREATED, {"Set-Cookie": cookie})

    def login(self, payload: dict) -> None:
        email = self.clean_text(payload.get("email"), "e-mail", 254, True).lower()
        password = self.clean_text(payload.get("password"), "parolă", 200, True)
        with database() as db:
            user = db.execute("SELECT * FROM users WHERE email=?", (email,)).fetchone()
            if not user or not hmac.compare_digest(password_digest(password, user["password_salt"]), user["password_hash"]):
                self.send_json({"error": "E-mailul sau parola nu sunt corecte."}, HTTPStatus.UNAUTHORIZED)
                return
            cookie = self.start_session(db,user["id"],payload)
        self.send_json({"user": {"id": user["id"], "email": user["email"], "name": user["name"], "account_type": user["account_type"]}}, extra_headers={"Set-Cookie": cookie})

    def logout(self) -> None:
        cookie = SimpleCookie(self.headers.get("Cookie", ""))
        morsel = cookie.get("ccs_session")
        if morsel:
            digest = hashlib.sha256(morsel.value.encode("utf-8")).hexdigest()
            with database() as db:
                db.execute("DELETE FROM sessions WHERE token_hash=?", (digest,))
        self.send_json({"ok": True}, extra_headers={"Set-Cookie": self.set_session("", 0)})

    def save_profile(self, payload: dict) -> None:
        with database() as db:
            user = self.current_user(db)
            if not user:
                self.send_json({"error": "Autentifică-te înainte să salvezi profilul."}, HTTPStatus.UNAUTHORIZED)
                return
            if user["account_type"] != "influencer":
                raise ValueError("Doar influencerii pot salva acest profil.")
            name = self.clean_text(payload.get("name"), "nume", 100, True)
            name_key = name.casefold()
            social_platform = self.clean_text(payload.get("social_platform"), "rețeaua socială", 20, True)
            if social_platform not in CHANNELS:
                raise ValueError("Alege Instagram, TikTok sau YouTube.")
            channel = db.execute(
                "SELECT snapshot FROM channel_metrics WHERE owner=? AND platform=? AND updated>?",
                (user["id"], social_platform, int(time.time()) - 28*86400),
            ).fetchone()
            if not channel:
                raise ValueError(f"Autentifică-te cu {social_platform} pentru a prelua datele contului.")
            metrics = json.loads(channel["snapshot"])
            username = metrics.get("username")
            count = metrics.get("audience")
            if not metrics.get("authorized") or not isinstance(username, str) or not username.strip():
                raise ValueError(f"Autentifică-te cu {social_platform} pentru a prelua datele contului.")
            if not isinstance(count, int) or count < 0:
                raise ValueError(f"{social_platform} nu a furnizat numărul de urmăritori sau abonați.")
            social_username = username.strip().lstrip("@").strip()
            pattern = r"[\w.\-·]{1,30}" if social_platform == "YouTube" else r"[A-Za-z0-9._]{1,30}"
            if not re.fullmatch(pattern, social_username):
                raise ValueError("Platforma a returnat un nume de utilizator nevalid.")
            social_username = social_username.lower()
            domain = self.clean_text(payload.get("domain"), "domeniu", 50, True)
            if domain not in DOMAINS:
                raise ValueError("Alege un domeniu din listă.")
            photo = self.clean_text(payload.get("photo", ""), "fotografie", MAX_PHOTO * 2, False)
            if photo:
                match = re.fullmatch(r"data:image/(png|jpeg|webp);base64,([A-Za-z0-9+/=]+)", photo)
                if not match:
                    raise ValueError("Fotografia trebuie să fie un fișier PNG, JPG sau WebP.")
                try:
                    photo_bytes = base64.b64decode(match.group(2), validate=True)
                except ValueError as exc:
                    raise ValueError("Fișierul fotografiei nu este valid.") from exc
                if len(photo_bytes) > MAX_PHOTO:
                    raise ValueError("Fotografia depășește limita de 2 MB.")
            is_public = 1 if payload.get("is_public") is True else 0
            old = db.execute("SELECT * FROM profiles WHERE user_id=?", (user["id"],)).fetchone()
            same_social_identity = bool(old and old["social_platform"] == social_platform and old["social_username"].casefold() == social_username.casefold())
            verification_code = old["verification_code"] if same_social_identity else secrets.token_hex(4).upper()
            verification_status = old["verification_status"] if same_social_identity else "pending"
            verified_at = old["verified_at"] if same_social_identity else None
            values = (
                name, name_key, photo, domain, "", -1,
                self.clean_text(payload.get("audience_age"), "vârsta audienței", 100),
                self.clean_text(payload.get("audience_country"), "țara audienței", 160),
                self.clean_text(payload.get("interests"), "interese", 500),
                self.clean_text(payload.get("rates"), "tarife", 1000),
                self.clean_text(payload.get("collaborations"), "colaborări anterioare", 1500),
                self.clean_text(payload.get("portfolio"), "portofoliu", 2000),
                social_platform, social_username, verification_code, verification_status, verified_at,
                is_public, int(time.time()), user["id"],
            )
            try:
                db.execute(
                    "INSERT INTO profiles(name,name_key,photo,domain,platforms,engagement,audience_age,audience_country,interests,rates,collaborations,portfolio,social_platform,social_username,verification_code,verification_status,verified_at,is_public,updated_at,user_id) "
                    "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(user_id) DO UPDATE SET "
                    "name=excluded.name,name_key=excluded.name_key,photo=excluded.photo,domain=excluded.domain,platforms=excluded.platforms,engagement=excluded.engagement,"
                    "audience_age=excluded.audience_age,audience_country=excluded.audience_country,interests=excluded.interests,rates=excluded.rates,"
                    "collaborations=excluded.collaborations,portfolio=excluded.portfolio,social_platform=excluded.social_platform,"
                    "social_username=excluded.social_username,verification_code=excluded.verification_code,verification_status=excluded.verification_status,"
                    "verified_at=excluded.verified_at,is_public=excluded.is_public,updated_at=excluded.updated_at",
                    values,
                )
            except sqlite3.IntegrityError as exc:
                duplicate_name = db.execute("SELECT 1 FROM profiles WHERE name_key=? AND user_id<>?", (name_key, user["id"])).fetchone()
                duplicate_business_name = db.execute("SELECT 1 FROM business_profiles WHERE brand_key=?", (name_key,)).fetchone()
                if duplicate_name or duplicate_business_name:
                    raise ValueError("Numele public este deja folosit. Alege un nume distinctiv.") from exc
                duplicate_handle = db.execute("SELECT 1 FROM profiles WHERE social_platform=? AND social_username=? COLLATE NOCASE AND user_id<>?", (social_platform, social_username, user["id"])).fetchone()
                if duplicate_handle:
                    raise ValueError(f"Contul @{social_username} de pe {social_platform} este deja revendicat.") from exc
                raise
            result = {"ok": True, "verification_status": verification_status, "verification_code": verification_code,
                      "social_platform": social_platform, "social_username": social_username, "is_public": bool(is_public)}
        self.send_json(result)

    def save_business_profile(self, payload: dict) -> None:
        with database() as db:
            user = self.current_user(db)
            if not user:
                self.send_json({"error": "Autentifică-te înainte să salvezi profilul business."}, HTTPStatus.UNAUTHORIZED)
                return
            if user["account_type"] != "business":
                raise ValueError("Acest cont nu este de tip Business. Creează un cont Business separat.")
            brand_name = self.clean_text(payload.get("brand_name"), "denumire brand", 120, True)
            brand_key = brand_name.casefold()
            cui = self.clean_text(payload.get("cui"), "CUI", 20, True).upper().replace(" ", "")
            cui_digits = cui[2:] if cui.startswith("RO") else cui
            if not re.fullmatch(r"\d{2,10}", cui_digits):
                raise ValueError("Introdu CUI-ul ca număr de 2–10 cifre; prefixul RO este opțional.")
            cui_normalized = cui_digits
            check = db.execute("SELECT cui_normalized,checked_at FROM business_cui_checks WHERE user_id=?", (user["id"],)).fetchone()
            if not check or check["cui_normalized"] != cui_normalized or int(time.time()) - check["checked_at"] > 86400:
                raise ValueError("Verifică din nou acest CUI înainte să salvezi profilul.")
            company = db.execute("SELECT legal_name,address,caen,status,fetched_at FROM company_registry_cache WHERE cui_normalized=?", (cui_normalized,)).fetchone()
            if not company or int(time.time()) - company["fetched_at"] > 86400:
                raise ValueError("Verifică mai întâi CUI-ul cu butonul «Verifică CUI».")
            claim = db.execute("SELECT * FROM business_verification_claims WHERE user_id=? AND cui_normalized=?", (user["id"], cui_normalized)).fetchone()
            if not claim or int(time.time()) - claim["created_at"] > 30 * 86400:
                raise ValueError("Completează pasul al doilea: generează un cod și adaugă-l pe canalul oficial al firmei.")
            legal_name = company["legal_name"]
            submitted_legal_name = self.clean_text(payload.get("legal_name"), "denumire juridică", 200, True)
            if submitted_legal_name.casefold() != legal_name.casefold():
                raise ValueError("Denumirea juridică trebuie să corespundă cu datele găsite în registrul ANAF.")
            domain = self.clean_text(payload.get("domain"), "domeniu de activitate", 100, True)
            company_size = self.clean_text(payload.get("company_size"), "dimensiune companie", 50, True)
            headquarters = self.clean_text(payload.get("headquarters"), "localizare sediu", 200)
            if not headquarters:
                headquarters = company["address"]
            if not headquarters:
                raise ValueError("Completează localizarea sediului companiei.")
            website = self.clean_text(payload.get("website"), "website", 300)
            if website:
                if not website.startswith(("https://", "http://")):
                    website = "https://" + website
                parsed_website = urlsplit(website)
                if parsed_website.scheme not in {"http", "https"} or not parsed_website.netloc or parsed_website.username or parsed_website.password:
                    raise ValueError("Adresa website-ului trebuie să fie un link http(s) valid.")
            socials = self.clean_text(payload.get("socials"), "conturi social media", 1200)
            social_lines = [line.strip() for line in socials.splitlines() if line.strip()]
            for line in social_lines:
                if ":" not in line:
                    raise ValueError("Adaugă fiecare cont social pe un rând, în formatul Instagram: https://…")
                platform, link = line.split(":", 1)
                parsed_link = urlsplit(link.strip())
                if not platform.strip() or parsed_link.scheme not in {"https", "http"} or not parsed_link.netloc:
                    raise ValueError("Verifică linkurile de social media și folosește adrese http(s) complete.")
            if claim["proof_source_type"] == "website":
                profile_host = (urlsplit(website).hostname or "").lower().removeprefix("www.") if website else ""
                proof_host = (urlsplit(claim["proof_source_url"]).hostname or "").lower().removeprefix("www.")
                if not profile_host or profile_host != proof_host:
                    raise ValueError("Website-ul profilului trebuie să fie același domeniu pe care va fi verificat codul unic.")
            else:
                proof_url = urlsplit(claim["proof_source_url"])
                matching_social = False
                for line in social_lines:
                    _, link = line.split(":", 1)
                    parsed_link = urlsplit(link.strip())
                    if (parsed_link.hostname or "").lower() == (proof_url.hostname or "").lower() and parsed_link.path.rstrip("/") == proof_url.path.rstrip("/"):
                        matching_social = True
                        break
                if not matching_social:
                    raise ValueError("Adaugă linkul contului social folosit pentru codul unic în lista de conturi sociale.")
            description = self.clean_text(payload.get("description"), "descriere companie", 2000, True)
            mission_values = self.clean_text(payload.get("mission_values"), "misiune și valori", 1500, True)
            products_services = self.clean_text(payload.get("products_services"), "produse și servicii", 2000, True)
            logo = self.clean_text(payload.get("logo", ""), "logo", MAX_PHOTO * 2)
            if not logo:
                raise ValueError("Adaugă logo-ul companiei înainte de publicare.")
            logo_match = re.fullmatch(r"data:image/(png|jpeg|webp);base64,([A-Za-z0-9+/=]+)", logo)
            if not logo_match:
                raise ValueError("Logo-ul trebuie să fie PNG, JPG sau WebP.")
            try:
                logo_bytes = base64.b64decode(logo_match.group(2), validate=True)
            except ValueError as exc:
                raise ValueError("Fișierul logo-ului nu este valid.") from exc
            if len(logo_bytes) > MAX_PHOTO:
                raise ValueError("Logo-ul depășește limita de 2 MB.")

            old = db.execute("SELECT * FROM business_profiles WHERE user_id=?", (user["id"],)).fetchone()
            proof_source_type = claim["proof_source_type"]
            proof_source_url = claim["proof_source_url"]
            verification_code = claim["verification_code"]
            same_identity = bool(old and old["legal_name"].casefold() == legal_name.casefold() and old["cui_normalized"] == cui_normalized
                                 and old["proof_source_type"] == proof_source_type and old["proof_source_url"] == proof_source_url
                                 and old["verification_code"] == verification_code)
            verification_status = old["verification_status"] if same_identity else "pending"
            verified_at = old["verified_at"] if same_identity else None
            values = (brand_name, brand_key, logo, legal_name, cui, cui_normalized, verification_status, verified_at,
                      domain, company_size, headquarters, website, "\n".join(social_lines), description, mission_values,
                      products_services, proof_source_type, proof_source_url, verification_code,
                      1 if payload.get("is_public") is True else 0, int(time.time()), user["id"])
            try:
                db.execute(
                    "INSERT INTO business_profiles(brand_name,brand_key,logo,legal_name,cui,cui_normalized,verification_status,verified_at,domain,company_size,headquarters,website,socials,description,mission_values,products_services,proof_source_type,proof_source_url,verification_code,is_public,updated_at,user_id) "
                    "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(user_id) DO UPDATE SET "
                    "brand_name=excluded.brand_name,brand_key=excluded.brand_key,logo=excluded.logo,legal_name=excluded.legal_name,cui=excluded.cui,"
                    "cui_normalized=excluded.cui_normalized,verification_status=excluded.verification_status,verified_at=excluded.verified_at,"
                    "domain=excluded.domain,company_size=excluded.company_size,headquarters=excluded.headquarters,website=excluded.website,"
                    "socials=excluded.socials,description=excluded.description,mission_values=excluded.mission_values,"
                    "products_services=excluded.products_services,proof_source_type=excluded.proof_source_type,proof_source_url=excluded.proof_source_url,"
                    "verification_code=excluded.verification_code,is_public=excluded.is_public,updated_at=excluded.updated_at",
                    values,
                )
            except sqlite3.IntegrityError as exc:
                duplicate_business = db.execute("SELECT 1 FROM business_profiles WHERE brand_key=? AND user_id<>?", (brand_key, user["id"])).fetchone()
                duplicate_influencer = db.execute("SELECT 1 FROM profiles WHERE name_key=?", (brand_key,)).fetchone()
                if duplicate_business or duplicate_influencer:
                    raise ValueError("Denumirea publică a brandului este deja folosită. Alege o denumire distinctivă.") from exc
                duplicate_cui = db.execute("SELECT 1 FROM business_profiles WHERE cui_normalized=? AND user_id<>?", (cui_normalized, user["id"])).fetchone()
                if duplicate_cui:
                    raise ValueError("Acest CUI este deja asociat unui profil business.") from exc
                raise
            result = {"ok": True, "verification_status": verification_status, "is_public": bool(payload.get("is_public"))}
        self.send_json(result)

    def lookup_business(self, payload: dict) -> None:
        with database() as db:
            user = self.current_user(db)
            if not user:
                self.send_json({"error": "Autentifică-te cu un cont Business înainte să verifici CUI-ul."}, HTTPStatus.UNAUTHORIZED)
                return
            if user["account_type"] != "business":
                raise ValueError("Verificarea CUI este disponibilă pentru conturile Business.")
        cui = self.clean_text(payload.get("cui"), "CUI", 20, True).upper().replace(" ", "")
        digits = cui[2:] if cui.startswith("RO") else cui
        if not re.fullmatch(r"\d{2,10}", digits):
            raise ValueError("Introdu CUI-ul ca număr de 2–10 cifre; prefixul RO este opțional.")
        with database() as db:
            cached = db.execute("SELECT legal_name,address,caen,status,fetched_at FROM company_registry_cache WHERE cui_normalized=?", (digits,)).fetchone()
        if cached and int(time.time()) - cached["fetched_at"] < 86400:
            with database() as db:
                db.execute("INSERT INTO business_cui_checks(user_id,cui_normalized,checked_at) VALUES(?,?,?) ON CONFLICT(user_id) DO UPDATE SET cui_normalized=excluded.cui_normalized,checked_at=excluded.checked_at", (user["id"], digits, int(time.time())))
            self.send_json({"cui": digits, "legal_name": cached["legal_name"], "address": cached["address"], "caen": cached["caen"], "status": cached["status"], "source": "ANAF", "cached": True})
            return
        request_body = json.dumps([{"cui": int(digits), "data": time.strftime("%Y-%m-%d")}]).encode("utf-8")
        request = urllib.request.Request(
            "https://webservicesp.anaf.ro/api/PlatitorTvaRest/v9/tva",
            data=request_body,
            headers={"Content-Type": "application/json", "Accept": "application/json", "User-Agent": "ColaborariCuSens/1.0"},
            method="POST",
        )
        try:
            global ANAF_LAST_REQUEST
            with ANAF_REQUEST_LOCK:
                delay = 1.05 - (time.monotonic() - ANAF_LAST_REQUEST)
                if delay > 0:
                    time.sleep(delay)
                ANAF_LAST_REQUEST = time.monotonic()
                with urllib.request.urlopen(request, timeout=8) as response:
                    result = json.loads(response.read(1024 * 512).decode("utf-8-sig"))
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, UnicodeDecodeError) as exc:
            self.send_json({"error": "Registrul ANAF nu răspunde momentan. Încearcă din nou în câteva minute."}, HTTPStatus.SERVICE_UNAVAILABLE)
            return
        found = result.get("found") or []
        data = next((item.get("date_generale", {}) for item in found if str((item.get("date_generale") or {}).get("cui", "")).lstrip("0") == digits.lstrip("0")), None)
        if not data or not data.get("denumire"):
            self.send_json({"error": "CUI-ul nu a fost găsit în registrul ANAF. Verifică numărul și încearcă din nou."}, HTTPStatus.NOT_FOUND)
            return
        address = str(data.get("adresa") or "").strip()
        if not address:
            sede = next((item for item in found if item.get("date_generale") is data), {})
            details = sede.get("adresa_sediu_social") or {}
            address = ", ".join(str(details.get(key, "")).strip() for key in ("sdenumire_Strada", "snumar_Strada", "sdenumire_Localitate", "sdenumire_Judet") if details.get(key))
        company = {"cui": digits, "legal_name": str(data["denumire"]).strip(), "address": address,
                   "caen": str(data.get("cod_CAEN") or ""), "status": str(data.get("stare_inregistrare") or "")}
        now = int(time.time())
        with database() as db:
            db.execute("INSERT INTO company_registry_cache(cui_normalized,legal_name,address,caen,status,fetched_at) VALUES(?,?,?,?,?,?) "
                       "ON CONFLICT(cui_normalized) DO UPDATE SET legal_name=excluded.legal_name,address=excluded.address,caen=excluded.caen,status=excluded.status,fetched_at=excluded.fetched_at",
                       (digits, company["legal_name"], company["address"], company["caen"], company["status"], now))
            db.execute("INSERT INTO business_cui_checks(user_id,cui_normalized,checked_at) VALUES(?,?,?) ON CONFLICT(user_id) DO UPDATE SET cui_normalized=excluded.cui_normalized,checked_at=excluded.checked_at", (user["id"], digits, now))
        company.update({"source": "ANAF", "cached": False})
        self.send_json(company)

    def start_business_proof(self, payload: dict) -> None:
        with database() as db:
            user = self.current_user(db)
            if not user:
                self.send_json({"error": "Autentifică-te cu un cont Business înainte să începi verificarea."}, HTTPStatus.UNAUTHORIZED)
                return
            if user["account_type"] != "business":
                raise ValueError("Acest pas este disponibil doar pentru conturile Business.")
            check = db.execute("SELECT cui_normalized,checked_at FROM business_cui_checks WHERE user_id=?", (user["id"],)).fetchone()
        if not check or int(time.time()) - check["checked_at"] > 900:
            raise ValueError("Reia pasul 1 și verifică CUI-ul înainte să generezi codul de confirmare.")
        source_type = self.clean_text(payload.get("proof_source_type"), "tipul sursei oficiale", 20, True)
        if source_type not in {"website", "social"}:
            raise ValueError("Alege website-ul oficial sau un cont social oficial al companiei.")
        source_url = self.clean_text(payload.get("proof_source_url"), "linkul sursei oficiale", 500, True)
        if "://" not in source_url:
            source_url = "https://" + source_url
        parsed = urlsplit(source_url)
        if parsed.scheme != "https" or not parsed.netloc or parsed.username or parsed.password:
            raise ValueError("Folosește un link HTTPS public către website-ul sau contul social oficial.")
        code = "CCS-" + secrets.token_hex(4).upper()
        now = int(time.time())
        with database() as db:
            db.execute("INSERT INTO business_verification_claims(user_id,cui_normalized,proof_source_type,proof_source_url,verification_code,created_at) VALUES(?,?,?,?,?,?) "
                       "ON CONFLICT(user_id) DO UPDATE SET cui_normalized=excluded.cui_normalized,proof_source_type=excluded.proof_source_type,proof_source_url=excluded.proof_source_url,verification_code=excluded.verification_code,created_at=excluded.created_at",
                       (user["id"], check["cui_normalized"], source_type, source_url, code, now))
        self.send_json({"ok": True, "verification_code": code, "proof_source_type": source_type,
                        "proof_source_url": source_url, "expires_in_days": 30})

    def wall(self, path, query, write=False):
        with database() as db:
            user = self.current_user(db)
            if not user:
                self.send_json({"error":"Autentifică-te pentru a vedea pagina Social."},401)
                return
            uid = user["id"]
            if path.startswith("/api/wall/video/"):
                self.wall_video(db,int(path.split("/")[-1]))
                return
            if write:
                data = self.read_json(34*1024*1024)
                db.execute("BEGIN IMMEDIATE")
                result = self.wall_change(db,uid,data)
            else:
                result = self.wall_feed(db,uid,query)
        self.send_json(result)

    def wall_video(self,db,pid):
        row=db.execute("SELECT mime,length(clip) FROM wall_posts WHERE id=? AND clip IS NOT NULL",(pid,)).fetchone()
        if not row:
            self.send_error(404)
            return
        mime,size=row
        start,end=0,size-1
        header=self.headers.get("Range")
        if header:
            match=re.fullmatch(r"bytes=([0-9]{0,15})-([0-9]{0,15})",header)
            if not match or not any(match.groups()):
                self.send_error(416)
                return
            if match[1]:
                start=int(match[1])
                if match[2]:
                    end=min(end,int(match[2]))
            else:
                start=max(0,size-int(match[2]))
            if start>end:
                self.send_error(416)
                return
        self.send_response(206 if header else 200)
        self.send_header("Accept-Ranges","bytes")
        self.send_header("Content-Type",mime)
        self.send_header("Cache-Control","private, no-store")
        if header:
            self.send_header("Content-Range",f"bytes {start}-{end}/{size}")
        self.send_header("Content-Length",str(end-start+1))
        self.end_headers()
        try:
            with db.blobopen("wall_posts","clip",pid,readonly=True) as blob:
                blob.seek(start)
                while start<=end:
                    chunk=blob.read(min(262144,end-start+1))
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    start+=len(chunk)
        except (ConnectionError,sqlite3.Error):
            return

    @staticmethod
    def wall_counts(db,uid,kind,target):
        rows=db.execute("""SELECT action,count(*) AS n,max(member=?) AS mine FROM wall_actions
                           WHERE kind=? AND target=? GROUP BY action""",(uid,kind,target))
        return {r["action"]:{"count":r["n"],"active":bool(r["mine"])} for r in rows}

    def wall_change(self,db,uid,data):
        action=data.get("action")
        if action=="create":
            body=self.clean_text(data.get("body"),"text",3000)
            link=self.clean_text(data.get("link"),"link",1500)
            if link:
                url=urlsplit(link)
                if url.scheme not in ("http","https") or not url.hostname or url.username is not None or re.search(r"[\s\\]",link):
                    raise ValueError("Introdu un link complet http sau https.")
            clip,mime=None,""
            if data.get("clip"):
                if not isinstance(data["clip"],str):
                    raise ValueError("Fișier invalid.")
                clip=base64.b64decode(data["clip"],validate=True)
                if len(clip)>25*1024*1024:
                    raise ValueError("Clipul depășește 25 MB.")
                if clip[4:8]==b"ftyp" and len(clip)>16:
                    mime="video/mp4"
                elif clip.startswith(bytes.fromhex("1a45dfa3")) and b"webm" in clip[:128]:
                    mime="video/webm"
                else:
                    raise ValueError("Alege un clip MP4 sau WebM.")
            if not (body or link or clip):
                raise ValueError("Adaugă text, un link sau un clip.")
            pid=db.execute("INSERT INTO wall_posts(author,body,link,mime,clip,created) VALUES(?,?,?,?,?,?)",
                           (uid,body,link,mime,clip,int(time.time()))).lastrowid
            return {"id":pid}
        kind=data.get("kind")
        if kind not in ("post","account") or not re.fullmatch("[1-9][0-9]{0,17}",str(data.get("id"))):
            raise ValueError("Selecție invalidă.")
        target=int(data["id"])
        if action=="delete" and kind=="post":
            if not db.execute("DELETE FROM wall_posts WHERE author=? AND id=?",(uid,target)).rowcount:
                raise ValueError("Poți șterge doar postările tale.")
            db.execute("DELETE FROM wall_actions WHERE kind='post' AND target=?",(target,))
            return {"ok":True}
        sql="SELECT 1 FROM wall_posts WHERE id=?" if kind=="post" else "SELECT 1 FROM users WHERE id=?"
        if action not in ("like","follow") or not db.execute(sql,(target,)).fetchone() or (kind=="account" and uid==target):
            raise ValueError("Acțiune indisponibilă.")
        args=(uid,kind,target,action)
        if data.get("active") is True:
            db.execute("INSERT OR IGNORE INTO wall_actions(member,kind,target,action) VALUES(?,?,?,?)",args)
            if kind=="account" and action=="follow":
                db.execute("INSERT OR IGNORE INTO first_follows VALUES(?,?,?)",(uid,target,int(time.time())))
        elif data.get("active") is False:
            db.execute("DELETE FROM wall_actions WHERE member=? AND kind=? AND target=? AND action=?",args)
        else:
            raise ValueError("Stare invalidă.")
        return self.wall_counts(db,uid,kind,target)

    def trends(self):
        now=int(time.time())
        day=86400
        with database() as db:
            user=self.current_user(db)
            if not user:
                self.send_json({"error":"Autentifică-te."},401)
                return
            uid=user["id"]
            rows=db.execute("""
                SELECT p.user_id,p.name,p.domain,p.social_platform,p.social_username,
                       SUM(f.started>?) AS recent, SUM(f.started<=?) AS previous
                FROM first_follows f
                JOIN wall_actions a ON a.kind='account' AND a.action='follow'
                    AND a.target=f.target AND a.member=f.member
                JOIN profiles p ON p.user_id=f.target
                JOIN users u ON u.id=p.user_id
                WHERE p.is_public=1 AND p.verification_status='approved'
                  AND u.account_type='influencer' AND u.created_at>=? AND f.started>?
                  AND (EXISTS(SELECT 1 FROM profiles WHERE user_id=f.member AND verification_status='approved')
                    OR EXISTS(SELECT 1 FROM business_profiles WHERE user_id=f.member AND verification_status='approved'))
                GROUP BY p.user_id HAVING recent>=2 AND recent>previous
                ORDER BY (recent-previous) DESC,recent DESC,p.user_id
            """,(now-7*day,now-7*day,now-90*day,now-14*day)).fetchall()
            rising=[]
            for row in rows:
                audience = linked_audience(db, row["user_id"], row["social_platform"], row["social_username"])
                if audience is not None and 0<audience<10000:
                    rising.append({k:row[k] for k in ("user_id","name","domain","recent","previous")} | {"audience":audience})
                if len(rising)==10:
                    break
            daily=[0]*28
            for f in db.execute("""SELECT started FROM first_follows f JOIN wall_actions a
                                ON a.target=f.target AND a.member=f.member AND a.kind='account' AND a.action='follow'
                                WHERE f.target=? AND started>? AND started<=?""",(uid,now-28*day,now)):
                daily[27-(now-f[0])//day]+=1
            totals=dict(db.execute("""SELECT count(*) AS posts, count(nullif(mime,'')) AS reels,
                    (SELECT count(*) FROM wall_actions WHERE kind='account' AND target=? AND action='follow') AS followers,
                    (SELECT count(*) FROM wall_actions a JOIN wall_posts w ON w.id=a.target
                    WHERE a.kind='post' AND a.action='like' AND w.author=?) AS likes
                    FROM wall_posts WHERE author=?""",(uid,uid,uid)).fetchone())
        self.send_json({"daily":daily,"rising":rising,"totals":totals})

    def wall_feed(self,db,uid,query):
        authors={}
        def author(aid):
            if aid in authors:
                return
            row=db.execute("""SELECT name,photo FROM profiles WHERE user_id=? AND is_public=1 AND verification_status='approved'
                            UNION ALL SELECT brand_name,logo FROM business_profiles WHERE user_id=? AND is_public=1
                            AND verification_status='approved'""",(aid,aid)).fetchone()
            authors[aid]={"name":row[0] if row else f"Utilizator #{aid}","photo":row[1] if row else "",
                          "verified":bool(row),"actions":self.wall_counts(db,uid,"account",aid)}
        sql="SELECT id,author,body,link,mime,created FROM wall_posts WHERE 1=1"
        args=[]
        for key,condition in (("post","id=?"),("account","author=?"),("before","id<?")):
            if key in query:
                if not re.fullmatch("[1-9][0-9]{0,17}",query[key]):
                    return {"uid":uid,"posts":[],"authors":{},"more":False}
                value=int(query[key])
                sql+=" AND "+condition
                args.append(value)
                if key=="account":
                    account=db.execute("SELECT name,account_type FROM users WHERE id=?",(value,)).fetchone()
                    if account:
                        author(value)
                        info=authors[value]
                        info["role"]=account["account_type"]
                        if uid==value or info["verified"]:
                            business=account["account_type"]=="business"
                            table="business_profiles" if business else "profiles"
                            row=db.execute(f"SELECT * FROM {table} WHERE user_id=?",(value,)).fetchone()
                            if row:
                                details=business_profile_dict(row) if business else profile_dict(db,row)
                                info["name"]=details.get("brand_name") or details.get("name")
                                info["photo"]=details.pop("photo","") or details.pop("logo","")
                                info["details"]=details
                            elif uid==value:
                                info["name"]=account["name"]
                        info["total"]=db.execute("SELECT count(*) FROM wall_posts WHERE author=?",(value,)).fetchone()[0]
        if query.get("filter")=="following":
            sql+=""" AND EXISTS(SELECT 1 FROM wall_actions a WHERE a.member=? AND a.action='follow'
                     AND ((a.kind='account' AND a.target=wall_posts.author) OR (a.kind='post' AND a.target=wall_posts.id)))"""
            args.append(uid)
        elif query.get("filter")=="reels":
            sql+=" AND mime<>''"
        rows=db.execute(sql+" ORDER BY id DESC LIMIT 11",args).fetchall()
        posts=[]
        for row in rows[:10]:
            author(row["author"])
            posts.append({**dict(row),"actions":self.wall_counts(db,uid,"post",row["id"])})
        return {"uid":uid,"posts":posts,"authors":authors,"more":len(rows)>10}

    def confirmations(self, payload=None):
        with database() as db:
            if payload is not None:
                db.execute("BEGIN IMMEDIATE")
            user = self.current_user(db)
            if not user:
                self.send_json({"error":"Autentifică-te din nou."}, 401)
                return
            uid = user["id"]
            business = user["account_type"] == "business"
            kind = "payment" if business else "activity"
            def identity(account):
                return db.execute("""
                    SELECT profiles.name, social_platform || ':' || lower(social_username) AS ident
                    FROM profiles JOIN users ON users.id=user_id
                    WHERE user_id=? AND account_type='influencer' AND verification_status='approved'
                    UNION ALL SELECT brand_name,cui_normalized FROM business_profiles JOIN users ON users.id=user_id
                    WHERE user_id=? AND account_type='business' AND verification_status='approved'
                """, (account,account)).fetchone()
            own = identity(uid)
            partners = []
            if own:
                sql = ("SELECT user_id AS id,name FROM profiles" if business else
                       "SELECT user_id AS id,brand_name AS name FROM business_profiles")
                partners = [dict(p) for p in db.execute(sql+" WHERE verification_status='approved' AND is_public=1 ORDER BY 2")]
            if payload is not None:
                if not own:
                    raise ValueError("Ai nevoie de un profil aprobat.")
                now = int(time.time())
                action = payload.get("action")
                if action == "create":
                    target = int(self.clean_text(payload.get("partner"),"partener", 12, True))
                    other = identity(target)
                    if not other or target == uid or not any(p["id"] == target for p in partners):
                        raise ValueError("Alege un partener verificat din listă.")
                    campaign = self.clean_text(payload.get("campaign"),"campanie",120,True)
                    ref = self.clean_text(payload.get("reference"),"referință",400,True)
                    amount = None
                    if business:
                        ref = "".join(ref.upper().split())
                        value = self.clean_text(payload.get("amount"),"sumă",13,True).replace(",",".")
                        if len(ref)<5 or not re.fullmatch(r"[0-9]{1,10}(?:\.[0-9]{1,2})?",value) or Decimal(value)<=0:
                            raise ValueError("Introdu o referință de minimum 5 caractere și o sumă pozitivă în lei.")
                        amount = int(Decimal(value)*100)
                    else:
                        link = urlsplit(ref)
                        if link.scheme != "https" or not link.hostname or link.username or link.password or link.path in ("","/"):
                            raise ValueError("Adaugă linkul HTTPS al postării.")
                        ref = link._replace(fragment="").geturl()
                    try:
                        db.execute("""INSERT INTO confirmations(sender,recipient,sender_name,recipient_name,sender_identity,
                            recipient_identity,kind,campaign,reference,amount,created) VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
                            (uid,target,own["name"],other["name"],own["ident"],other["ident"],kind,campaign,ref,amount,now))
                    except sqlite3.IntegrityError:
                        raise ValueError("Există deja o cerere pentru această referință.")
                elif action in ("confirmed","disputed"):
                    item = db.execute("SELECT * FROM confirmations WHERE id=? AND recipient=? AND state='pending'",
                                      (self.clean_text(payload.get("id"),"cerere",15,True),uid)).fetchone()
                    if not item or item["recipient_identity"] != own["ident"]:
                        raise ValueError("Cererea nu mai este disponibilă pentru acest profil.")
                    sender = identity(item["sender"])
                    if action == "confirmed" and (not sender or sender["ident"] != item["sender_identity"]):
                        raise ValueError("Identitatea expeditorului nu mai corespunde.")
                    reason = self.clean_text(payload.get("reason"),"motiv",500,action=="disputed")
                    db.execute("UPDATE confirmations SET state=?,decided=?,reason=? WHERE id=? AND recipient=? AND state='pending'",
                               (action,now,reason,item["id"],uid))
                else:
                    raise ValueError("Acțiune necunoscută.")
            rows = db.execute("""SELECT id,sender_name,recipient_name,kind,campaign,reference,amount,created,state,decided,reason,
                                 recipient=? AS incoming FROM confirmations WHERE sender=? OR recipient=? ORDER BY id DESC""",
                              (uid,uid,uid)).fetchall()
        self.send_json({"verified":bool(own),"partners":partners,"items":[dict(row) for row in rows]})

    def analytics(self, payload=None):
        with database() as db:
            user = self.current_user(db)
            if not user:
                self.send_json({"error":"Autentifică-te din nou."}, 401)
                return
            owner = user["id"]
            if payload is not None:
                if user["account_type"] == "admin":
                    raise ValueError("Administratorul are acces doar la previzualizare.")
                action = payload.get("action")
                if action == "delete":
                    db.execute("DELETE FROM campaign_results WHERE owner=? AND id=?", (owner, int(str(payload.get("id")))))
                elif action in ("manual", "csv", "sync"):
                    records = payload.get("records")
                    if not isinstance(records, list) or not 1 <= len(records) <= (500 if action == "csv" else 1):
                        raise ValueError("Selectează între 1 și 500 de postări.")
                    for record in records:
                        if not isinstance(record, dict):
                            raise ValueError("Date invalide.")
                        self.save_result(db, owner, record, action, payload.get("token"))
                else:
                    raise ValueError("Acțiune necunoscută.")
            rows = db.execute("SELECT id,partner,campaign,day,platform,media,views,likes,comments,income,cost,source,updated FROM campaign_results WHERE owner=? ORDER BY day DESC,id DESC", (owner,)).fetchall()
        self.send_json({"role":user["account_type"],"records":[dict(row) for row in rows]})

    def save_result(self, db, owner, record, action, token):
        def field(key, limit=120):
            return self.clean_text(record.get(key), key, limit, True)

        partner, campaign, platform, media = field("partner"), field("campaign"), field("platform"), field("media", 500)
        try:
            day = date.fromisoformat(field("day", 10)).isoformat()
        except ValueError:
            raise ValueError("Folosește data în format AAAA-LL-ZZ.")
        if platform == "YouTube":
            link = urlsplit(media)
            if link.hostname in {"youtube.com","www.youtube.com","m.youtube.com","youtu.be"}:
                media = parse_qs(link.query).get("v",[link.path.rstrip("/").split("/")[-1]])[0]
            valid = re.fullmatch(r"[a-zA-Z0-9_-]{11}", media)
        elif platform in ("TikTok", "Instagram"):
            if platform == "TikTok":
                match = re.fullmatch(r"https://(?:www\.)?tiktok\.com/@[^/]+/video/([0-9]+).*", media)
                if match:
                    media = match[1]
            valid = re.fullmatch(r"[0-9]{1,30}", media)
        else:
            raise ValueError("Alege YouTube, Instagram sau TikTok.")
        if not valid:
            raise ValueError("Verifică ID-ul postării. Pentru Instagram folosește ID-ul numeric din API.")
        def money(key):
            value = str(record.get(key,"")).strip().replace(",",".")
            if not value:
                return None
            if not re.fullmatch(r"[0-9]{1,10}(?:\.[0-9]{1,2})?", value):
                raise ValueError("Introdu sume pozitive în lei, cu cel mult două zecimale.")
            return int(Decimal(value)*100)
        income, cost = money("income"), money("cost")
        if action == "sync":
            metrics = self.platform_metrics(platform, media, token)
        else:
            metrics = [record.get(k) for k in ("views","likes","comments")]
        if not all(re.fullmatch(r"[0-9]{1,14}", str(v)) for v in metrics):
            raise ValueError("Lipsesc statistici sau valorile nu sunt numere întregi pozitive.")
        db.execute("""INSERT INTO campaign_results(owner,partner,campaign,day,platform,media,views,likes,comments,income,cost,source,updated)
                      VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)
                      ON CONFLICT(owner,platform,media) DO UPDATE SET partner=excluded.partner,campaign=excluded.campaign,
                      day=excluded.day,views=excluded.views,likes=excluded.likes,comments=excluded.comments,
                      income=excluded.income,cost=excluded.cost,source=excluded.source,updated=excluded.updated""",
                   (owner,partner,campaign,day,platform,media,*map(int,metrics),income,cost,action,int(time.time())))

    def platform_metrics(self, platform, media, token):
        if self.client_address[0] not in ("127.0.0.1","::1") and self.headers.get("X-Forwarded-Proto") != "https":
            raise ValueError("Sincronizarea necesită HTTPS sau acces local.")
        if platform == "YouTube" and not token:
            token = os.environ.get("YOUTUBE_API_KEY")
        if not isinstance(token,str) or not re.fullmatch(r"[!-~]{5,4096}",token):
            raise ValueError("Introdu cheia API sau tokenul pentru platforma aleasă.")
        headers = {"Authorization":"Bearer " + token}
        body = None
        if platform == "YouTube":
            url = "https://www.googleapis.com/youtube/v3/videos?part=statistics&id=" + media
            headers = {"X-Goog-Api-Key":token}
        elif platform == "TikTok":
            url = "https://open.tiktokapis.com/v2/video/query/?fields=id,view_count,like_count,comment_count"
            body = json.dumps({"filters":{"video_ids":[media]}}).encode()
            headers["Content-Type"] = "application/json"
        else:
            url = f"https://graph.instagram.com/v25.0/{media}/insights?metric=views,likes,comments"
        class NoRedirect(urllib.request.HTTPRedirectHandler):
            def redirect_request(self, *args):
                return None
        try:
            req = urllib.request.Request(url, data=body, headers=headers)
            with urllib.request.build_opener(NoRedirect).open(req, timeout=12) as res:
                data = json.loads(res.read(512000))
            if platform == "YouTube":
                stats = data["items"][0]["statistics"]
                return [stats[k] for k in ("viewCount","likeCount","commentCount")]
            if platform == "TikTok":
                stats = data["data"]["videos"][0]
                return [stats[k] for k in ("view_count","like_count","comment_count")]
            stats = {item["name"]: item["values"][0]["value"] for item in data["data"]}
            return [stats[k] for k in ("views","likes","comments")]
        except (OSError, HTTPException, ValueError, KeyError, IndexError, TypeError):
            raise ValueError(f"{platform} nu a furnizat toate datele. Verifică ID-ul, accesul și valabilitatea cheii sau folosește CSV.") from None

    def serve_file(self, url_path: str) -> None:
        relative = url_path.lstrip("/") or "index.html"
        target = (ROOT / relative).resolve()
        try:
            target.relative_to(ROOT)
        except ValueError:
            self.send_error(HTTPStatus.FORBIDDEN)
            return
        if target.is_dir():
            target = target / "index.html"
        if not target.is_file() or target.name == "server.py" or target.name.startswith("influencers.sqlite") or target.name.startswith("."):
            self.send_error(HTTPStatus.NOT_FOUND)
            return
        data = target.read_bytes()
        content_type = mimetypes.guess_type(target.name)[0] or "application/octet-stream"
        if target.suffix == ".webmanifest":
            content_type = "application/manifest+json"
        if target.suffix in {".html", ".webmanifest", ".js", ".svg"}:
            content_type += "; charset=utf-8"
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-cache" if target.suffix in {".html", ".js", ".webmanifest"} else "public, max-age=3600")
        self.end_headers()
        self.wfile.write(data)


def main() -> None:
    init_db()
    parser = argparse.ArgumentParser(description="Colaborări cu sens: server local și verificare profile.")
    parser.add_argument("action", nargs="?", choices={"pending", "approve", "create-preview-admin"})
    parser.add_argument("target", nargs="?", help="la approve: influencer/business sau ID (implicit influencer)")
    parser.add_argument("profile_id", nargs="?", help="ID-ul profilului când este specificat tipul")
    args = parser.parse_args()
    if args.action == "create-preview-admin":
        password = secrets.token_urlsafe(18)
        salt = secrets.token_hex(16)
        email = "admin@colaborari.test"
        with database() as db:
            if db.execute("SELECT 1 FROM users WHERE email=?", (email,)).fetchone():
                parser.error("Adresa există deja.")
            db.execute("INSERT INTO users(email,name,account_type,password_salt,password_hash,created_at) VALUES(?,?,?,?,?,?)",
                       (email, "Administrator", "admin", salt, password_digest(password, salt), int(time.time())))
        print(email, password)
        return
    if args.action == "pending":
        with database() as db:
            influencer_rows = db.execute("SELECT user_id,name,social_platform,social_username,verification_code FROM profiles WHERE verification_status='pending' ORDER BY updated_at").fetchall()
            business_rows = db.execute("SELECT user_id,brand_name,legal_name,cui,domain,proof_source_type,proof_source_url,verification_code FROM business_profiles WHERE verification_status='pending' ORDER BY updated_at").fetchall()
        if not influencer_rows and not business_rows:
            print("Nu există profiluri în așteptarea verificării.")
        for row in influencer_rows:
            print(f"influencer ID {row['user_id']} | {row['name']} | {row['social_platform']} @{row['social_username']} | cod: {row['verification_code']}")
        for row in business_rows:
            print(f"business ID {row['user_id']} | {row['brand_name']} | {row['legal_name']} | CUI {row['cui']} | {row['domain']}")
            print(f"  Dovadă: {row['proof_source_type']} {row['proof_source_url']} | cod: {row['verification_code']}")
        return
    if args.action == "approve":
        if args.profile_id:
            profile_type = args.target
            profile_id_text = args.profile_id
            if profile_type not in {"influencer", "business"}:
                parser.error("Tipul trebuie să fie influencer sau business.")
        else:
            profile_type = "influencer"
            profile_id_text = args.target
        if not profile_id_text or not profile_id_text.isdigit():
            parser.error("Pentru approve este necesar ID-ul profilului.")
        profile_id = int(profile_id_text)
        if profile_type == "business":
            with database() as db:
                row = db.execute("SELECT user_id,brand_name,legal_name,cui,cui_normalized,verification_status,proof_source_type,proof_source_url,verification_code FROM business_profiles WHERE user_id=?", (profile_id,)).fetchone()
            if not row:
                parser.error("Profilul business nu a fost găsit.")
            if not row["verification_code"] or not row["proof_source_url"]:
                parser.error("Profilul nu are dovada pasului 2. Cere proprietarului să regenereze codul pe canalul oficial.")
            print(f"Verifică denumirea juridică {row['legal_name']} și CUI {row['cui']} în evidența oficială.")
            print(f"Deschide sursa oficiala: {row['proof_source_type']} {row['proof_source_url']}")
            print(f"Verifica faptul ca sursa apartine companiei si afiseaza codul {row['verification_code']}.")
            code_confirmation = input("Tasteaza codul afisat pe sursa oficiala: ").strip().upper()
            if code_confirmation != row["verification_code"]:
                print("Aprobarea a fost anulata; codul nu s-a potrivit.")
                return
            confirmation = input(f"Tastează CUI-ul {row['cui']} după verificarea companiei {row['legal_name']}: ").strip().upper()
            if re.sub(r"\D", "", confirmation) != row["cui_normalized"]:
                print("Aprobarea a fost anulată; CUI-ul nu s-a potrivit.")
                return
            with database() as db:
                db.execute("UPDATE business_profiles SET verification_status='approved',verified_at=? WHERE user_id=?", (int(time.time()), profile_id))
            print(f"Profilul business {row['brand_name']} a fost aprobat. Va apărea public dacă publicarea este activă.")
            return
        with database() as db:
            row = db.execute("SELECT user_id,name,social_platform,social_username,verification_code,verification_status FROM profiles WHERE user_id=?", (profile_id,)).fetchone()
        if not row:
            parser.error("Profilul nu a fost găsit.")
        print(f"Verifică public {row['social_platform']} @{row['social_username']}.")
        print(f"Confirmă că profilul social afișează codul: {row['verification_code']}")
        confirmation = input(f"Tastează @{row['social_username']} după ce ai confirmat codul pentru {row['name']}: ").strip().lstrip("@").casefold()
        if confirmation != row["social_username"].casefold():
            print("Aprobarea a fost anulată; username-ul nu s-a potrivit.")
            return
        with database() as db:
            db.execute("UPDATE profiles SET verification_status='approved',verified_at=? WHERE user_id=?", (int(time.time()), profile_id))
        print(f"Profilul {row['name']} a fost aprobat. Va apărea public dacă creatorul a activat publicarea.")
        return
    server = ThreadingHTTPServer((HOST, PORT), AppHandler)
    print(f"Colaborări cu sens rulează la http://{HOST}:{PORT}")
    print(f"Baza SQLite: {DB_PATH}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nServer oprit.")
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
