import asyncpg
import os
import re
from datetime import datetime

DATABASE_URL = os.getenv("DATABASE_URL")

async def get_pool():
    return await asyncpg.create_pool(DATABASE_URL)

pool = None

async def init_db():
    global pool
    pool = await asyncpg.create_pool(DATABASE_URL)
    async with pool.acquire() as conn:
        await conn.execute("""
            CREATE TABLE IF NOT EXISTS users (
                user_id BIGINT PRIMARY KEY,
                partner_id BIGINT,
                name TEXT,
                username TEXT,
                photo_url TEXT,
                link_code TEXT UNIQUE,
                created_at TEXT
            )
        """)
        await conn.execute("""
            CREATE TABLE IF NOT EXISTS events (
                id SERIAL PRIMARY KEY,
                user_id BIGINT,
                partner_id BIGINT,
                title TEXT,
                date TEXT,
                description TEXT,
                created_at TEXT
            )
        """)
        await conn.execute("""
            CREATE TABLE IF NOT EXISTS wishlist (
                id SERIAL PRIMARY KEY,
                user_id BIGINT,
                partner_id BIGINT,
                title TEXT,
                cat TEXT,
                description TEXT,
                link TEXT,
                photo TEXT,
                created_at TEXT
            )
        """)
        try:
            await conn.execute("ALTER TABLE wishlist ADD COLUMN IF NOT EXISTS link TEXT")
            await conn.execute("ALTER TABLE wishlist ADD COLUMN IF NOT EXISTS photo TEXT")
            await conn.execute("ALTER TABLE wishlist ADD COLUMN IF NOT EXISTS status TEXT DEFAULT 'будем смотреть'")
        except:
            pass
        await conn.execute("ALTER TABLE wishlist ADD COLUMN IF NOT EXISTS year TEXT")
        await conn.execute("ALTER TABLE wishlist ADD COLUMN IF NOT EXISTS genre TEXT")
        await conn.execute("ALTER TABLE wishlist ADD COLUMN IF NOT EXISTS movie_key TEXT")
        await _collapse_watch_dupes(conn)
        await conn.execute("""
            CREATE UNIQUE INDEX IF NOT EXISTS wishlist_user_movie_key
            ON wishlist (user_id, movie_key)
            WHERE cat = 'посмотреть' AND movie_key <> ''
        """)
        await conn.execute("""
            CREATE TABLE IF NOT EXISTS moods (
                user_id BIGINT PRIMARY KEY,
                mood TEXT,
                updated_at TEXT
            )
        """)
        await conn.execute("""
            CREATE TABLE IF NOT EXISTS reminders (
                id SERIAL PRIMARY KEY,
                event_title TEXT,
                event_date TEXT,
                remind_at TEXT,
                user_id BIGINT,
                partner_id BIGINT,
                target TEXT,
                custom_text TEXT,
                sent INTEGER DEFAULT 0
            )
        """)
        await conn.execute("""
            CREATE TABLE IF NOT EXISTS saved_dates (
                id SERIAL PRIMARY KEY,
                user_id BIGINT,
                partner_id BIGINT,
                title TEXT,
                cat TEXT,
                description TEXT,
                link TEXT,
                photo TEXT,
                status TEXT DEFAULT 'хотим',
                created_at TEXT
            )
        """)
        await conn.execute("""
            CREATE TABLE IF NOT EXISTS home_items (
                id SERIAL PRIMARY KEY,
                user_id BIGINT,
                partner_id BIGINT,
                kind TEXT,
                sub TEXT,
                title TEXT,
                place TEXT,
                note TEXT,
                assignee TEXT,
                done INTEGER DEFAULT 0,
                created_at TEXT
            )
        """)
        await conn.execute("ALTER TABLE home_items ADD COLUMN IF NOT EXISTS qty INTEGER DEFAULT 1")
        await _ensure_saved_dates(conn)
        await _detach_stale_shares(conn)

_SHARED_TABLES = ("events", "wishlist", "saved_dates", "home_items")

def _visible_clause():
    return """(
        user_id = $1 OR (
            partner_id = $1 AND EXISTS (
                SELECT 1 FROM users u WHERE u.user_id = $1 AND u.partner_id IS NOT NULL
            )
        )
    )"""

async def _detach_stale_shares(conn):
    for table in _SHARED_TABLES:
        await conn.execute(f"""
            UPDATE {table} AS t
            SET partner_id = NULL
            WHERE t.partner_id IS NOT NULL
              AND NOT EXISTS (
                SELECT 1 FROM users u
                WHERE u.user_id = t.user_id AND u.partner_id = t.partner_id
              )
        """)
    await conn.execute("""
        UPDATE home_items
        SET assignee = user_id::text
        WHERE partner_id IS NULL
          AND COALESCE(assignee, 'both') IS DISTINCT FROM user_id::text
    """)

async def _ensure_saved_dates(conn):
    await conn.execute("""
        CREATE TABLE IF NOT EXISTS saved_dates (
            id SERIAL PRIMARY KEY,
            user_id BIGINT,
            partner_id BIGINT,
            title TEXT,
            cat TEXT,
            description TEXT,
            link TEXT,
            photo TEXT,
            status TEXT DEFAULT 'хотим',
            created_at TEXT
        )
    """)
    for column, kind in (
        ("user_id", "BIGINT"),
        ("partner_id", "BIGINT"),
        ("title", "TEXT"),
        ("cat", "TEXT"),
        ("description", "TEXT"),
        ("link", "TEXT"),
        ("photo", "TEXT"),
        ("status", "TEXT"),
        ("created_at", "TEXT"),
    ):
        await conn.execute(f"ALTER TABLE saved_dates ADD COLUMN IF NOT EXISTS {column} {kind}")
        await conn.execute(f"ALTER TABLE saved_dates ALTER COLUMN {column} TYPE {kind}")

async def get_or_create_user(user_id: int, name: str = None, username: str = None, photo_url: str = None):
    async with pool.acquire() as conn:
        row = await conn.fetchrow("SELECT * FROM users WHERE user_id = $1", user_id)
        if row:
            return row
        code = str(user_id)[-6:].zfill(6)
        now = datetime.now().isoformat()
        await conn.execute("""
            INSERT INTO users (user_id, name, username, photo_url, link_code, created_at)
            VALUES ($1, $2, $3, $4, $5, $6)
            ON CONFLICT (user_id) DO NOTHING
        """, user_id, name, username, photo_url, code, now)
        return await conn.fetchrow("SELECT * FROM users WHERE user_id = $1", user_id)

async def get_user_by_code(code: str):
    async with pool.acquire() as conn:
        return await conn.fetchrow("SELECT user_id, name, username, photo_url FROM users WHERE link_code = $1", code)

async def link_partners(user_id: int, partner_id: int):
    async with pool.acquire() as conn:
        await conn.execute("INSERT INTO users (user_id) VALUES ($1) ON CONFLICT DO NOTHING", user_id)
        await conn.execute("INSERT INTO users (user_id) VALUES ($1) ON CONFLICT DO NOTHING", partner_id)
        
        row = await conn.fetchrow("SELECT partner_id FROM users WHERE user_id = $1", user_id)
        if row and row["partner_id"]:
            return False, "У тебя уже есть партнёр"
        row = await conn.fetchrow("SELECT partner_id FROM users WHERE user_id = $1", partner_id)
        if row and row["partner_id"]:
            return False, "У этого пользователя уже есть партнёр"
        
        await conn.execute("UPDATE users SET partner_id = $1 WHERE user_id = $2", partner_id, user_id)
        await conn.execute("UPDATE users SET partner_id = $1 WHERE user_id = $2", user_id, partner_id)
        return True, "Успешно"

async def unlink_partners(user_id: int):
    async with pool.acquire() as conn:
        row = await conn.fetchrow("SELECT partner_id FROM users WHERE user_id = $1", user_id)
        if not row or not row["partner_id"]:
            return False, "Партнёр не привязан"
        partner_id = row["partner_id"]
        await conn.execute("UPDATE users SET partner_id = NULL WHERE user_id = $1 OR user_id = $2", user_id, partner_id)
        await _detach_stale_shares(conn)
        return True, "Отвязано"

async def get_partner_info(user_id: int):
    async with pool.acquire() as conn:
        row = await conn.fetchrow("SELECT partner_id FROM users WHERE user_id = $1", user_id)
        if not row or not row["partner_id"]:
            return None
        return await conn.fetchrow("SELECT user_id, name, username, photo_url FROM users WHERE user_id = $1", row["partner_id"])

async def add_event(user_id: int, title: str, date: str, description: str = ""):
    partner = await get_partner_info(user_id)
    partner_id = partner["user_id"] if partner else None
    async with pool.acquire() as conn:
        await conn.execute("""
            INSERT INTO events (user_id, partner_id, title, date, description, created_at)
            VALUES ($1, $2, $3, $4, $5, $6)
        """, user_id, partner_id, title, date, description, datetime.now().isoformat())
    return True

async def delete_event(user_id: int, title: str, date: str):
    async with pool.acquire() as conn:
        await conn.execute("""
            DELETE FROM events 
            WHERE (user_id = $1 OR partner_id = $1) AND title = $2 AND date = $3
        """, user_id, title, date)
    return True

async def get_events(user_id: int):
    async with pool.acquire() as conn:
        rows = await conn.fetch("""
            SELECT title, date, description FROM events
            WHERE """ + _visible_clause() + """
            ORDER BY date
        """, user_id)
        return [(r["title"], r["date"], r["description"]) for r in rows]

async def add_reminder(event_title: str, event_date: str, remind_at: str, user_id: int, partner_id, target: str, text: str = ""):
    async with pool.acquire() as conn:
        await conn.execute("""
            INSERT INTO reminders (event_title, event_date, remind_at, user_id, partner_id, target, custom_text)
            VALUES ($1, $2, $3, $4, $5, $6, $7)
        """, event_title, event_date, remind_at, user_id, partner_id, target, text)
    return True

def movie_identity(link):
    match = re.search(r"/(movie|tv)/(\d+)", link or "")
    if match:
        return match.group(1) + ":" + match.group(2)
    return ""


def _norm_movie_title(title):
    return " ".join((title or "").lower().replace("ё", "е").split())


async def _collapse_watch_dupes(conn):
    rows = await conn.fetch("""
        SELECT id, user_id, title, COALESCE(link, '') AS link, COALESCE(status, '') AS status,
               COALESCE(movie_key, '') AS movie_key
        FROM wishlist WHERE cat = 'посмотреть'
        ORDER BY id
    """)
    groups = {}
    for row in rows:
        ident = movie_identity(row["link"]) or row["movie_key"]
        if ident:
            bucket = ("id", row["user_id"], ident)
        elif row["link"].strip():
            bucket = ("link", row["user_id"], row["link"].strip())
        else:
            bucket = ("title", row["user_id"], _norm_movie_title(row["title"]))
        groups.setdefault(bucket, []).append(row)
    titled = {}
    for bucket, group in groups.items():
        if bucket[0] == "title":
            continue
        for row in group:
            titled.setdefault((row["user_id"], _norm_movie_title(row["title"])), set()).add(bucket)
    for bucket, group in list(groups.items()):
        if bucket[0] != "title":
            continue
        identities = titled.get((bucket[1], bucket[2]), set())
        if len(identities) == 1:
            groups[next(iter(identities))].extend(group)
            groups.pop(bucket)
    for bucket, group in groups.items():
        keep = max(group, key=lambda row: (
            1 if row["status"] == "просмотрено" else 0,
            1 if movie_identity(row["link"]) else 0,
            row["id"],
        ))
        ident = movie_identity(keep["link"]) or (bucket[2] if bucket[0] == "id" else "")
        if ident:
            await conn.execute("UPDATE wishlist SET movie_key = $1 WHERE id = $2", ident, keep["id"])
        extra = [row["id"] for row in group if row["id"] != keep["id"]]
        if extra:
            await conn.execute("DELETE FROM wishlist WHERE id = ANY($1::int[])", extra)


async def add_wish(user_id: int, title: str, cat: str, description: str = "", link: str = "", photo: str = "", year: str = "", genre: str = ""):
    partner = await get_partner_info(user_id)
    partner_id = partner["user_id"] if partner else None
    year = (year or "").strip()[:4]
    genre = (genre or "").strip()[:80]
    title = (title or "").strip()
    link = (link or "").strip()
    description = description or ""
    photo = photo or ""
    ident = movie_identity(link) if cat == "посмотреть" else ""
    async with pool.acquire() as conn:
        if cat == "посмотреть" and ident:
            await conn.execute("""
                INSERT INTO wishlist (user_id, partner_id, title, cat, description, link, photo, created_at, year, genre, movie_key)
                VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11)
                ON CONFLICT (user_id, movie_key) WHERE cat = 'посмотреть' AND movie_key <> ''
                DO UPDATE SET
                    title = EXCLUDED.title,
                    description = CASE WHEN EXCLUDED.description <> '' THEN EXCLUDED.description ELSE wishlist.description END,
                    link = CASE WHEN EXCLUDED.link <> '' THEN EXCLUDED.link ELSE wishlist.link END,
                    photo = CASE WHEN EXCLUDED.photo <> '' THEN EXCLUDED.photo ELSE wishlist.photo END,
                    year = CASE WHEN EXCLUDED.year <> '' THEN EXCLUDED.year ELSE wishlist.year END,
                    genre = CASE WHEN EXCLUDED.genre <> '' THEN EXCLUDED.genre ELSE wishlist.genre END
            """, user_id, partner_id, title, cat, description, link, photo, datetime.now().isoformat(), year, genre, ident)
            return True
        if cat == "посмотреть" and link:
            existing = await conn.fetchrow("""
                SELECT id FROM wishlist
                WHERE user_id = $1 AND cat = 'посмотреть' AND link = $2
                ORDER BY id LIMIT 1
            """, user_id, link)
        elif cat == "посмотреть":
            existing = await conn.fetchrow("""
                SELECT id FROM wishlist
                WHERE user_id = $1 AND cat = 'посмотреть'
                  AND lower(replace(title, 'ё', 'е')) = lower(replace($2, 'ё', 'е'))
                  AND COALESCE(link, '') = ''
                ORDER BY id LIMIT 1
            """, user_id, title)
        else:
            existing = None
        if existing:
            await conn.execute("""
                UPDATE wishlist
                SET title = $2,
                    description = CASE WHEN $3 <> '' THEN $3 ELSE description END,
                    link = CASE WHEN $4 <> '' THEN $4 ELSE link END,
                    photo = CASE WHEN $5 <> '' THEN $5 ELSE photo END,
                    year = CASE WHEN $6 <> '' THEN $6 ELSE year END,
                    genre = CASE WHEN $7 <> '' THEN $7 ELSE genre END
                WHERE id = $1
            """, existing["id"], title, description, link, photo, year, genre)
            return True
        await conn.execute("""
            INSERT INTO wishlist (user_id, partner_id, title, cat, description, link, photo, created_at, year, genre, movie_key)
            VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11)
        """, user_id, partner_id, title, cat, description, link, photo, datetime.now().isoformat(), year, genre, ident)
    return True

async def get_wishes(user_id: int):
    async with pool.acquire() as conn:
        rows = await conn.fetch("""
            SELECT user_id, title, cat, description, link, photo, COALESCE(status, 'будем смотреть') as status,
                   COALESCE(year, '') as year, COALESCE(genre, '') as genre
            FROM wishlist
            WHERE """ + _visible_clause() + """
            ORDER BY id DESC
        """, user_id)
        return [(r["user_id"], r["title"], r["cat"], r["description"], r["link"], r["photo"], r["status"], r["year"], r["genre"]) for r in rows]

async def set_wish_status(user_id: int, title: str, status: str, link: str = ""):
    ident = movie_identity(link)
    async with pool.acquire() as conn:
        if ident:
            result = await conn.execute("""
                UPDATE wishlist SET status = $1
                WHERE user_id = $2 AND cat = 'посмотреть' AND movie_key = $3
            """, status, int(user_id), ident)
            if not result.endswith(" 0"):
                return True
        if (link or "").strip():
            result = await conn.execute("""
                UPDATE wishlist SET status = $1
                WHERE user_id = $2 AND cat = 'посмотреть' AND link = $3
            """, status, int(user_id), link.strip())
            if not result.endswith(" 0"):
                return True
        await conn.execute("""
            UPDATE wishlist SET status = $1 WHERE user_id = $2 AND title = $3
        """, status, int(user_id), title)
    return True

async def set_wish_facts(user_id: int, title: str, year: str = "", genre: str = ""):
    year = (year or "").strip()[:4]
    genre = (genre or "").strip()[:80]
    async with pool.acquire() as conn:
        await conn.execute("""
            UPDATE wishlist
            SET year = CASE WHEN $3 <> '' THEN $3 ELSE COALESCE(year, '') END,
                genre = CASE WHEN $4 <> '' THEN $4 ELSE COALESCE(genre, '') END
            WHERE user_id = $1 AND title = $2
        """, int(user_id), title, year, genre)
    return True

async def delete_wish(user_id: int, title: str, link: str = ""):
    ident = movie_identity(link)
    async with pool.acquire() as conn:
        if ident:
            result = await conn.execute("""
                DELETE FROM wishlist WHERE user_id = $1 AND movie_key = $2
            """, int(user_id), ident)
            if not result.endswith(" 0"):
                return True
        if (link or "").strip():
            result = await conn.execute("""
                DELETE FROM wishlist WHERE user_id = $1 AND link = $2
            """, int(user_id), link.strip())
            if not result.endswith(" 0"):
                return True
        await conn.execute("""
            DELETE FROM wishlist WHERE user_id = $1 AND title = $2
        """, int(user_id), title)
    return True

async def add_date(user_id: int, title: str, cat: str, description: str = "", link: str = "", photo: str = ""):
    partner = await get_partner_info(user_id)
    partner_id = partner["user_id"] if partner else None
    title = title.replace("\x00", "").strip()[:300]
    description = (description or "").replace("\x00", "")[:500]
    link = (link or "").replace("\x00", "")[:500]
    photo = (photo or "").replace("\x00", "")[:500]
    async with pool.acquire() as conn:
        await _ensure_saved_dates(conn)
        existing = await conn.fetchrow("""
            SELECT id FROM saved_dates
            WHERE title = $1 AND (user_id = $2 OR ($3::bigint IS NOT NULL AND (user_id = $3 OR partner_id = $3)))
        """, title, user_id, partner_id)
        if existing:
            return False
        await conn.execute("""
            INSERT INTO saved_dates (user_id, partner_id, title, cat, description, link, photo, status, created_at)
            VALUES ($1, $2, $3, $4, $5, $6, $7, 'хотим', $8)
        """, user_id, partner_id, title, cat, description, link, photo, datetime.now().isoformat())
    return True

async def get_dates(user_id: int):
    async with pool.acquire() as conn:
        rows = await conn.fetch("""
            SELECT user_id, title, cat, description, link, photo, COALESCE(status, 'хотим') AS status
            FROM saved_dates
            WHERE """ + _visible_clause() + """
            ORDER BY id DESC
        """, user_id)
        return [(r["user_id"], r["title"], r["cat"], r["description"], r["link"], r["photo"], r["status"]) for r in rows]

async def set_date_status(user_id: int, title: str, status: str):
    async with pool.acquire() as conn:
        await conn.execute("""
            UPDATE saved_dates SET status = $1
            WHERE title = $2 AND (user_id = $3 OR partner_id = $3)
        """, status, title, user_id)
    return True

async def delete_date(user_id: int, title: str):
    async with pool.acquire() as conn:
        await conn.execute("""
            DELETE FROM saved_dates
            WHERE title = $1 AND (user_id = $2 OR partner_id = $2)
        """, title, user_id)
    return True

async def add_home_item(user_id: int, kind: str, sub: str, title: str, place: str = "", note: str = "", who: str = "both"):
    partner = await get_partner_info(user_id)
    partner_id = partner["user_id"] if partner else None
    if partner_id and who == "partner":
        assignee = str(partner_id)
    elif partner_id and who == "both":
        assignee = "both"
    else:
        assignee = str(user_id)
    async with pool.acquire() as conn:
        row = await conn.fetchrow("""
            INSERT INTO home_items (user_id, partner_id, kind, sub, title, place, note, assignee, done, created_at)
            VALUES ($1, $2, $3, $4, $5, $6, $7, $8, 0, $9)
            RETURNING id
        """, user_id, partner_id, kind, sub, title, place, note, assignee, datetime.now().isoformat())
        return row["id"]

async def get_home_items(user_id: int):
    async with pool.acquire() as conn:
        rows = await conn.fetch("""
            SELECT id, user_id, kind, COALESCE(sub, '') AS sub, title,
                   COALESCE(place, '') AS place, COALESCE(note, '') AS note,
                   COALESCE(assignee, 'both') AS assignee, COALESCE(done, 0) AS done,
                   COALESCE(qty, 1) AS qty
            FROM home_items
            WHERE """ + _visible_clause() + """
            ORDER BY id DESC
        """, user_id)
        return [dict(r) for r in rows]

async def set_home_qty(user_id: int, item_id: int, qty: int):
    qty = max(1, min(25, int(qty)))
    async with pool.acquire() as conn:
        await conn.execute("""
            UPDATE home_items SET qty = $1
            WHERE id = $2 AND (user_id = $3 OR partner_id = $3)
        """, qty, item_id, user_id)
    return True

async def set_home_done(user_id: int, item_id: int, done: int):
    async with pool.acquire() as conn:
        await conn.execute("""
            UPDATE home_items SET done = $1
            WHERE id = $2 AND (user_id = $3 OR partner_id = $3)
        """, done, item_id, user_id)
    return True

async def delete_done_home_items(user_id: int, kind: str, sub: str = ""):
    async with pool.acquire() as conn:
        if kind == "покупки":
            await conn.execute(
                """
                DELETE FROM home_items
                WHERE kind = $2
                  AND COALESCE(NULLIF(sub, ''), 'продукты') = $3
                  AND COALESCE(done, 0) = 1
                  AND """ + _visible_clause(),
                user_id, kind, sub or "продукты",
            )
        else:
            await conn.execute(
                """
                DELETE FROM home_items
                WHERE kind = $2
                  AND COALESCE(done, 0) = 1
                  AND """ + _visible_clause(),
                user_id, kind,
            )
    return True

async def delete_home_item(user_id: int, item_id: int):
    async with pool.acquire() as conn:
        await conn.execute("""
            DELETE FROM home_items
            WHERE id = $1 AND (user_id = $2 OR partner_id = $2)
        """, item_id, user_id)
    return True

async def set_mood(user_id: int, mood: str, date: str = None):
    if not date:
        date = datetime.now().strftime("%Y-%m-%d")
    async with pool.acquire() as conn:
        await conn.execute("""
            INSERT INTO moods (user_id, mood, updated_at) VALUES ($1, $2, $3)
            ON CONFLICT (user_id) DO UPDATE SET mood = $2, updated_at = $3
        """, user_id, mood, date)

async def get_today_moods(user_id: int):
    today = datetime.now().strftime("%Y-%m-%d")
    async with pool.acquire() as conn:
        mine_row = await conn.fetchrow("SELECT mood, updated_at FROM moods WHERE user_id = $1", user_id)
        mine = mine_row["mood"] if mine_row and mine_row["updated_at"] == today else None
        user = await conn.fetchrow("SELECT partner_id FROM users WHERE user_id = $1", user_id)
        partner = None
        if user and user["partner_id"]:
            partner_row = await conn.fetchrow("SELECT mood, updated_at FROM moods WHERE user_id = $1", user["partner_id"])
            if partner_row and partner_row["updated_at"] == today:
                partner = partner_row["mood"]
        return mine, partner

async def cleanup_old_events():
    today = datetime.now().strftime("%Y-%m-%d")
    async with pool.acquire() as conn:
        await conn.execute("DELETE FROM events WHERE date < $1", today)

async def get_due_reminders():
    from datetime import datetime, timezone, timedelta
    # Сервер в UTC, пользователь в GMT+3
    now_utc = datetime.now(timezone.utc)
    now_local = now_utc + timedelta(hours=3)
    now_str = now_local.strftime("%Y-%m-%dT%H:%M")
    print(f"Now local (GMT+3): {now_str}")
    
    async with pool.acquire() as conn:
        rows = await conn.fetch("""
            SELECT id, event_title, user_id, partner_id, target, custom_text, remind_at
            FROM reminders WHERE sent = 0
        """)
        due = []
        for r in rows:
            remind_at = (r["remind_at"] or "")[:16].replace(" ", "T")
            print(f"Check: {remind_at} <= {now_str}")
            if remind_at and remind_at <= now_str:
                due.append((r["id"], r["event_title"], r["user_id"], r["partner_id"], r["target"], r["custom_text"]))
        return due

async def mark_reminder_sent(reminder_id: int):
    async with pool.acquire() as conn:
        await conn.execute("UPDATE reminders SET sent = 1 WHERE id = $1", reminder_id)
