import os
import re
import random
import asyncio
import urllib.parse
import aiohttp
from aiohttp import web
from aiogram import Bot, Dispatcher, types
from aiogram.filters import Command
from aiogram.types import WebAppInfo, InlineKeyboardMarkup, InlineKeyboardButton
from dotenv import load_dotenv
import database as db

load_dotenv()

BOT_TOKEN = os.getenv("BOT_TOKEN")
WEBAPP_URL = os.getenv("WEBAPP_URL", "http://localhost:8080")
PORT = int(os.getenv("PORT", 8080))

# Optional override. Create a free key at https://www.themoviedb.org/settings/api
# When unset, the key already used by this app is kept so generation works
# without extra setup. If TMDB is unreachable, movies come from Russian Wikipedia.
TMDB_API_KEY = os.getenv("TMDB_API_KEY", "").strip()
_BUNDLED_TMDB_API_KEY = "3fd2be6f0c70a2a598f084ddfb75487c"

TMDB_GENRES_RU = {
    28: "боевик",
    12: "приключения",
    16: "мультфильм",
    35: "комедия",
    80: "криминал",
    99: "документальный",
    18: "драма",
    10751: "семейный",
    14: "фэнтези",
    36: "история",
    27: "ужасы",
    10402: "музыка",
    9648: "детектив",
    10749: "мелодрама",
    878: "фантастика",
    10770: "телевизионный фильм",
    53: "триллер",
    10752: "военный",
    37: "вестерн",
}

VIBE_BY_GENRE = {
    "фантастика": "Масштаб",
    "боевик": "Драйв",
    "приключения": "Дорога",
    "мультфильм": "Уют",
    "комедия": "Лёгкость",
    "криминал": "Нуар",
    "документальный": "Факты",
    "драма": "Глубина",
    "семейный": "Вместе",
    "фэнтези": "Сказка",
    "история": "Эпоха",
    "ужасы": "Жуть",
    "музыка": "Ритм",
    "детектив": "Загадка",
    "мелодрама": "Тепло",
    "триллер": "Напряжение",
    "военный": "Эпос",
    "вестерн": "Прерия",
    "телевизионный фильм": "Вечер",
}


def runtime_label(minutes):
    try:
        minutes = int(minutes)
    except (TypeError, ValueError):
        return ""
    if minutes <= 0:
        return ""
    hours, mins = divmod(minutes, 60)
    if hours and mins:
        return f"{hours} ч {mins} мин"
    if hours:
        return f"{hours} ч"
    return f"{mins} мин"


def vibe_for(genre):
    first = (genre or "").split(",")[0].strip().lower()
    return VIBE_BY_GENRE.get(first, "")

WIKI_USER_AGENT = "CoupleDiary/1.0 (Telegram mini app movie suggestions)"
WIKI_LETTERS = "АБВГДЕЖЗИКЛМНОПРСТУФХЦЧШЭЮ"


def tmdb_api_key():
    return TMDB_API_KEY or _BUNDLED_TMDB_API_KEY


def _redact(text):
    key = tmdb_api_key()
    if key and text:
        return str(text).replace(key, "***")
    return str(text)


def _movie_from_tmdb(movie):
    genres = [TMDB_GENRES_RU[gid] for gid in (movie.get("genre_ids") or []) if gid in TMDB_GENRES_RU]
    poster = None
    if movie.get("poster_path"):
        poster = "https://image.tmdb.org/t/p/w500" + movie["poster_path"]
    movie_id = movie.get("id")
    rating = movie.get("vote_average")
    genre = ", ".join(genres[:2]) if genres else "Фильм"
    return {
        "title": movie.get("title") or movie.get("original_title") or "Без названия",
        "year": (movie.get("release_date") or "")[:4],
        "rating": round(float(rating), 1) if rating else None,
        "runtime": None,
        "runtime_label": "",
        "desc": (movie.get("overview") or "")[:360],
        "poster": poster,
        "genre": genre,
        "vibe": vibe_for(genre),
        "type": "Фильм",
        "source": "tmdb",
        "link": f"https://www.themoviedb.org/movie/{movie_id}" if movie_id else "",
    }


async def _tmdb_movie_by_id(session, movie_id):
    key = tmdb_api_key()
    if not key or not movie_id:
        return None
    timeout = aiohttp.ClientTimeout(total=10)
    try:
        async with session.get(
            f"https://api.themoviedb.org/3/movie/{movie_id}",
            params={"api_key": key, "language": "ru-RU"},
            timeout=timeout,
        ) as resp:
            if resp.status != 200:
                return None
            movie = await resp.json()
    except Exception as e:
        print(f"TMDB details failed: {_redact(e)}")
        return None
    names = [item.get("name") for item in (movie.get("genres") or []) if item.get("name")]
    genre = ", ".join(names[:2]) if names else "Фильм"
    poster = None
    if movie.get("poster_path"):
        poster = "https://image.tmdb.org/t/p/w500" + movie["poster_path"]
    rating = movie.get("vote_average")
    movie_id = movie.get("id")
    return {
        "title": movie.get("title") or movie.get("original_title") or "",
        "year": (movie.get("release_date") or "")[:4],
        "rating": round(float(rating), 1) if rating else None,
        "runtime": movie.get("runtime") or None,
        "runtime_label": runtime_label(movie.get("runtime")),
        "desc": (movie.get("overview") or "")[:360],
        "poster": poster,
        "genre": genre,
        "vibe": vibe_for(genre),
        "type": "Фильм",
        "source": "tmdb",
        "link": f"https://www.themoviedb.org/movie/{movie_id}" if movie_id else "",
    }


async def _discover_tmdb_movie(session):
    key = tmdb_api_key()
    if not key:
        return None
    timeout = aiohttp.ClientTimeout(total=10)
    for _ in range(2):
        page = random.randint(1, 40)
        params = {
            "api_key": key,
            "language": "ru-RU",
            "sort_by": "popularity.desc",
            "include_adult": "false",
            "vote_count.gte": "50",
            "page": str(page),
        }
        try:
            async with session.get(
                "https://api.themoviedb.org/3/discover/movie",
                params=params,
                timeout=timeout,
            ) as resp:
                if resp.status != 200:
                    print(f"TMDB status: {resp.status}")
                    return None
                data = await resp.json()
        except Exception as e:
            print(f"TMDB request failed: {_redact(e)}")
            return None
        results = [
            item for item in (data.get("results") or [])
            if not item.get("adult") and (item.get("title") or item.get("original_title"))
        ]
        if results:
            chosen = random.choice(results)
            movie = _movie_from_tmdb(chosen)
            details = await _tmdb_movie_by_id(session, chosen.get("id"))
            if details:
                for key, value in details.items():
                    if value not in (None, "", []):
                        movie[key] = value
            return movie
    return None


def _wiki_year(text, fallback):
    years = re.findall(r"(?:19|20)\d{2}", text or "")
    return years[0] if years else str(fallback)


def _clean_wiki_title(title):
    cleaned = re.sub(
        r"\s*\((?:фильм|мультфильм|кинофильм)(?:,\s*\d{4})?\)\s*$",
        "",
        title or "",
        flags=re.IGNORECASE,
    )
    return cleaned.strip() or title


async def _discover_wikipedia_movie(session):
    timeout = aiohttp.ClientTimeout(total=10)
    headers = {"User-Agent": WIKI_USER_AGENT, "Api-User-Agent": WIKI_USER_AGENT}
    for _ in range(3):
        year = random.randint(1990, 2025)
        params = {
            "action": "query",
            "list": "categorymembers",
            "cmtitle": f"Категория:Фильмы_{year}_года",
            "cmtype": "page",
            "cmlimit": "20",
            "cmsort": "sortkey",
            "cmstartsortkeyprefix": random.choice(WIKI_LETTERS),
            "format": "json",
        }
        try:
            async with session.get(
                "https://ru.wikipedia.org/w/api.php",
                params=params,
                headers=headers,
                timeout=timeout,
            ) as resp:
                if resp.status != 200:
                    continue
                data = await resp.json(content_type=None)
        except Exception as e:
            print(f"Wikipedia list failed: {e}")
            continue
        members = (data.get("query") or {}).get("categorymembers") or []
        titles = [
            item["title"] for item in members
            if item.get("title") and "значения" not in item["title"].lower()
        ]
        if not titles:
            continue
        page_title = random.choice(titles)
        summary_url = (
            "https://ru.wikipedia.org/api/rest_v1/page/summary/"
            + urllib.parse.quote(page_title.replace(" ", "_"), safe="")
        )
        try:
            async with session.get(summary_url, headers=headers, timeout=timeout) as resp:
                if resp.status != 200:
                    continue
                summary = await resp.json(content_type=None)
        except Exception as e:
            print(f"Wikipedia summary failed: {e}")
            continue
        if summary.get("type") == "disambiguation":
            continue
        extract = (summary.get("extract") or "").strip()
        short = (summary.get("description") or "").strip()
        raw_title = summary.get("title") or page_title
        link = ((summary.get("content_urls") or {}).get("desktop") or {}).get("page") or ""
        return {
            "title": _clean_wiki_title(raw_title),
            "year": _wiki_year(f"{raw_title} {short} {extract}", year),
            "rating": None,
            "desc": (extract or short)[:280],
            "poster": ((summary.get("thumbnail") or {}).get("source")) or None,
            "genre": "Фильм",
            "vibe": "Вечер",
            "runtime": None,
            "runtime_label": "",
            "type": "Фильм",
            "source": "wikipedia",
            "link": link,
        }
    return None

bot = Bot(token=BOT_TOKEN)
dp = Dispatcher()

@dp.message(Command("start"))
async def cmd_start(message: types.Message):
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="Открыть приложение", web_app=WebAppInfo(url=WEBAPP_URL))]
    ])
    await message.answer(
        "Добро пожаловать в Couple Dairy!\n\n"
        "Это ваше общее приложение — календарь.\n"
        "Нажми кнопку ниже.",
        reply_markup=kb
    )

@dp.message(Command("testremind"))
async def cmd_testremind(message: types.Message):
    await message.answer("Тестовое напоминание:\n\n<b>Проверка</b>\nНе забудьте о событии", parse_mode="HTML")

async def handle_index(request):
    response = web.FileResponse("index.html")
    response.headers['Cache-Control'] = 'no-cache, no-store, must-revalidate'
    response.headers['Pragma'] = 'no-cache'
    response.headers['Expires'] = '0'
    return response

async def api_me(request):
    user_id = int(request.query.get("user_id", 0))
    name = request.query.get("name")
    username = request.query.get("username")
    photo = request.query.get("photo")
    
    await db.get_or_create_user(user_id, name, username, photo)
    partner = await db.get_partner_info(user_id)
    
    return web.json_response({
        "user_id": user_id,
        "partner": {
            "id": partner["user_id"],
            "name": partner["name"],
            "username": partner["username"],
            "photo": partner["photo_url"]
        } if partner else None
    })

async def api_link(request):
    data = await request.json()
    user_id = data.get("user_id")
    code = data.get("code")
    partner_row = await db.get_user_by_code(code)
    if not partner_row:
        return web.json_response({"ok": False, "error": "Код не найден"})
    partner_id = partner_row["user_id"]
    ok, msg = await db.link_partners(user_id, partner_id)
    if not ok:
        return web.json_response({"ok": False, "error": msg})
    return web.json_response({
        "ok": True,
        "partner": {
            "id": partner_id,
            "name": partner_row["name"],
            "username": partner_row["username"],
            "photo": partner_row["photo_url"]
        }
    })

async def api_unlink(request):
    data = await request.json()
    user_id = data.get("user_id")
    ok, msg = await db.unlink_partners(user_id)
    return web.json_response({"ok": ok, "error": msg if not ok else None})

async def api_add_event(request):
    data = await request.json()
    await db.add_event(data.get("user_id"), data.get("title"), data.get("date"), data.get("description", ""))
    return web.json_response({"ok": True})

async def api_delete_event(request):
    data = await request.json()
    await db.delete_event(data.get("user_id"), data.get("title"), data.get("date"))
    return web.json_response({"ok": True})

async def api_set_mood(request):
    data = await request.json()
    await db.set_mood(data.get("user_id"), data.get("mood"), data.get("date"))
    return web.json_response({"ok": True})

async def api_set_wish_status(request):
    data = await request.json()
    await db.set_wish_status(data.get("user_id"), data.get("title"), data.get("status"), data.get("link") or "")
    return web.json_response({"ok": True})

async def api_set_wish_facts(request):
    data = await request.json()
    await db.set_wish_facts(data.get("user_id"), data.get("title") or "", data.get("year") or "", data.get("genre") or "")
    return web.json_response({"ok": True})

async def api_delete_wish(request):
    data = await request.json()
    await db.delete_wish(data.get("user_id"), data.get("title"), data.get("link") or "")
    return web.json_response({"ok": True})

async def api_add_wish(request):
    data = await request.json()
    await db.add_wish(
        data.get("user_id"), data.get("title"), data.get("cat"),
        data.get("description", ""), data.get("link", ""), data.get("photo", ""),
        data.get("year") or "", data.get("genre") or "",
    )
    return web.json_response({"ok": True})

async def api_get_wishes(request):
    user_id = int(request.query.get("user_id", 0))
    wishes = await db.get_wishes(user_id)
    return web.json_response([{
        "user_id": w[0], "title": w[1], "cat": w[2], "desc": w[3], "link": w[4],
        "photo": w[5], "status": w[6], "year": w[7], "genre": w[8],
    } for w in wishes])

async def api_get_mood(request):
    user_id = int(request.query.get("user_id", 0))
    mine, partner = await db.get_today_moods(user_id)
    return web.json_response({"mine": mine, "partner": partner, "mood": partner})

async def api_get_events(request):
    user_id = int(request.query.get("user_id", 0))
    events = await db.get_events(user_id)
    return web.json_response([{"title": e[0], "date": e[1], "description": e[2]} for e in events])

async def api_random_movie(request):
    try:
        async with aiohttp.ClientSession() as session:
            movie = await _discover_tmdb_movie(session)
            if not movie:
                print("TMDB unavailable, falling back to Wikipedia")
                movie = await _discover_wikipedia_movie(session)
        if not movie or not movie.get("title"):
            return web.json_response({"error": "Не удалось получить фильм"}, status=502)
        return web.json_response(movie)
    except Exception as e:
        print(f"Random movie error: {_redact(e)}")
        return web.json_response({"error": "Не удалось получить фильм"}, status=502)

def _norm_title(text):
    text = (text or "").lower().replace("ё", "е")
    text = re.sub(r"[^a-zа-я0-9]+", " ", text)
    return " ".join(text.split())


def _title_score(query, *candidates):
    q = _norm_title(query)
    if not q:
        return 0
    best = 0
    for raw in candidates:
        c = _norm_title(raw)
        if not c:
            continue
        if c == q:
            best = max(best, 100)
        elif c.startswith(q) or q.startswith(c):
            best = max(best, 80)
        elif q in c or c in q:
            best = max(best, 50)
    return best


def _tmdb_ref_from_link(link):
    movie = re.search(r"/movie/(\d+)", link or "")
    if movie:
        return "movie", movie.group(1)
    tv = re.search(r"/tv/(\d+)", link or "")
    if tv:
        return "tv", tv.group(1)
    return "", ""


async def _tmdb_tv_by_id(session, tv_id):
    key = tmdb_api_key()
    if not key or not tv_id:
        return None
    timeout = aiohttp.ClientTimeout(total=10)
    try:
        async with session.get(
            f"https://api.themoviedb.org/3/tv/{tv_id}",
            params={"api_key": key, "language": "ru-RU"},
            timeout=timeout,
        ) as resp:
            if resp.status != 200:
                return None
            show = await resp.json()
    except Exception as e:
        print(f"TMDB tv details failed: {_redact(e)}")
        return None
    names = [item.get("name") for item in (show.get("genres") or []) if item.get("name")]
    genre = ", ".join(names[:2]) if names else "Сериал"
    poster = None
    if show.get("poster_path"):
        poster = "https://image.tmdb.org/t/p/w500" + show["poster_path"]
    rating = show.get("vote_average")
    runtimes = show.get("episode_run_time") or []
    runtime = runtimes[0] if runtimes else None
    show_id = show.get("id")
    return {
        "title": show.get("name") or show.get("original_name") or "",
        "year": (show.get("first_air_date") or "")[:4],
        "rating": round(float(rating), 1) if rating else None,
        "runtime": runtime,
        "runtime_label": runtime_label(runtime),
        "desc": (show.get("overview") or "")[:360],
        "poster": poster,
        "genre": genre,
        "vibe": vibe_for(genre),
        "type": "Сериал",
        "source": "tmdb",
        "link": f"https://www.themoviedb.org/tv/{show_id}" if show_id else "",
    }


async def _tmdb_by_title(session, title):
    key = tmdb_api_key()
    if not key or not (title or "").strip():
        return None
    timeout = aiohttp.ClientTimeout(total=10)
    best = None
    for kind, path, title_key, original_key in (
        ("movie", "search/movie", "title", "original_title"),
        ("tv", "search/tv", "name", "original_name"),
    ):
        try:
            async with session.get(
                f"https://api.themoviedb.org/3/{path}",
                params={
                    "api_key": key,
                    "query": title,
                    "language": "ru-RU",
                    "include_adult": "false",
                },
                timeout=timeout,
            ) as resp:
                if resp.status != 200:
                    continue
                data = await resp.json()
        except Exception as e:
            print(f"TMDB search failed: {_redact(e)}")
            continue
        for item in (data.get("results") or [])[:6]:
            if item.get("adult") or not item.get("id"):
                continue
            score = _title_score(title, item.get(title_key), item.get(original_key))
            popularity = float(item.get("popularity") or 0)
            if best is None or score > best[0] or (score == best[0] and popularity > best[1]):
                best = (score, popularity, kind, item.get("id"))
    if not best or best[0] < 80:
        return None
    if best[2] == "tv":
        return await _tmdb_tv_by_id(session, best[3])
    return await _tmdb_movie_by_id(session, best[3])


async def api_movie_info(request):
    link = request.query.get("link", "")
    title = request.query.get("title", "")
    kind, ref = _tmdb_ref_from_link(link)
    if not ref and request.query.get("id"):
        kind, ref = "movie", request.query.get("id")
    try:
        async with aiohttp.ClientSession() as session:
            if ref and kind == "tv":
                details = await _tmdb_tv_by_id(session, ref)
            elif ref:
                details = await _tmdb_movie_by_id(session, ref)
            else:
                details = await _tmdb_by_title(session, title)
            return web.json_response(details or {})
    except Exception as e:
        print(f"Movie info error: {_redact(e)}")
        return web.json_response({})

_IMAGE_HOSTS = {"image.tmdb.org", "upload.wikimedia.org"}

async def api_image(request):
    raw = request.query.get("url", "")
    parsed = urllib.parse.urlparse(raw)
    if parsed.scheme != "https" or (parsed.hostname or "") not in _IMAGE_HOSTS:
        return web.Response(status=400)
    try:
        async with aiohttp.ClientSession() as session:
            async with session.get(
                raw,
                allow_redirects=False,
                timeout=aiohttp.ClientTimeout(total=12),
                headers={"User-Agent": WIKI_USER_AGENT},
            ) as resp:
                if resp.status != 200:
                    return web.Response(status=404)
                body = await resp.read()
                if len(body) > 4_000_000:
                    return web.Response(status=413)
                kind = (resp.headers.get("Content-Type") or "image/jpeg").split(";")[0].strip()
                if not kind.startswith("image/"):
                    kind = "image/jpeg"
                return web.Response(body=body, content_type=kind, headers={"Cache-Control": "public, max-age=86400"})
    except Exception as e:
        print("image proxy error:", _redact(e))
        return web.Response(status=502)

async def api_movie_poster(request):
    title = request.query.get("title", "")
    mtype = request.query.get("type", "movie")
    if not title:
        return web.json_response({"poster": None})
    key = tmdb_api_key()
    if not key:
        return web.json_response({"poster": None})
    endpoint = "tv" if mtype in ("Сериал", "Аниме") else "movie"
    timeout = aiohttp.ClientTimeout(total=10)
    try:
        async with aiohttp.ClientSession() as session:
            for language in ("ru-RU", "en-US"):
                async with session.get(
                    f"https://api.themoviedb.org/3/search/{endpoint}",
                    params={"api_key": key, "query": title, "language": language},
                    timeout=timeout,
                ) as resp:
                    if resp.status != 200:
                        continue
                    data = await resp.json()
                    results = data.get("results") or []
                    if results and results[0].get("poster_path"):
                        poster = "https://image.tmdb.org/t/p/w500" + results[0]["poster_path"]
                        return web.json_response({"poster": poster})
    except Exception as e:
        print("TMDB poster error:", _redact(e))
    return web.json_response({"poster": None})

# Curated couple dates. Bored API returns chores and hobbies, not dates.
DATE_IDEAS = {
    "общение": [
        ("Ужин без телефонов", "Экраны в другой комнате, разговор только вдвоём"),
        ("Прогулка и один вопрос", "Спросите то, о чём давно не говорили"),
        ("Письма друг другу", "Короткое письмо и чтение вслух"),
        ("Кофе и планы на месяц", "Час в кафе: что хотите сделать вместе"),
        ("Вечер старых фото", "Листайте снимки и рассказывайте истории"),
        ("Настольная игра", "Одна партия без спешки"),
        ("Медленный завтрак", "Утро дома и разговор ни о чём срочном"),
        ("Ночная прогулка", "Тихие улицы и всё, что не успели сказать днём"),
    ],
    "отдых": [
        ("Пикник в парке", "Плед, фрукты и час без дел"),
        ("Спа-вечер дома", "Маски, тёплый душ и тихая музыка"),
        ("Закат на набережной", "Сесть и смотреть, как темнеет"),
        ("Кино под пледом", "Один фильм, который давно откладывали"),
        ("Завтрак не дома", "Кафе без спешки"),
        ("День без плана", "Парк, книга или диван — решить на месте"),
        ("Чай у окна", "Тёплый напиток и ничего срочного"),
        ("Полдня за городом", "Лес или вода, без плотного маршрута"),
    ],
    "еда": [
        ("Паста на двоих", "Один соус и два фартука"),
        ("Завтрак на балконе", "Яичница, кофе и медленное утро"),
        ("Три десерта", "Купить разные и выбрать любимый"),
        ("Ужин при свечах", "Простое блюдо и накрытый стол"),
        ("Пицца своими руками", "Тесто и начинка, кто что любит"),
        ("Новый рецепт", "Одно блюдо, которого ещё не готовили"),
        ("Завтрак в постель", "Поднос, чай и никуда не спешить"),
        ("Уличная еда", "Одна точка, которую давно хотели попробовать"),
    ],
    "актив": [
        ("Велопрогулка", "Неспешный круг по парку или набережной"),
        ("Каток", "Час на льду и горячий напиток после"),
        ("Новый район пешком", "Дойти туда, где ещё не были"),
        ("Растяжка дома", "Двадцать минут на коврике"),
        ("Боулинг", "Одна партия без серьёзного счёта"),
        ("Бассейн", "Дорожки и потом тёплый душ"),
        ("Короткая тропа", "Пара часов на природе и термос"),
        ("Танцы на кухне", "Один плейлист и никакой публики"),
    ],
    "творчество": [
        ("Рисуем друг друга", "Десять минут и карандаш"),
        ("Общий плейлист", "По десять песен, которые хотите услышать вместе"),
        ("Фотопрогулка", "Десять кадров только друг о друге"),
        ("Печенье своими руками", "Мука, форма и что получится"),
        ("Коллаж из фото", "Одна страница воспоминаний за вечер"),
        ("Рассказ по предложению", "По очереди по одной фразе"),
        ("Открытки дома", "Бумага, ножницы и пара конвертов"),
        ("Минута на камеру", "Короткое видео о вашем обычном вечере"),
    ],
}
async def api_date_idea(request):
    cat = request.query.get("cat", "all")
    if cat not in DATE_IDEAS:
        cat = "all"
    if cat == "all":
        pool = [(key, title, text) for key, ideas in DATE_IDEAS.items() for title, text in ideas]
    else:
        pool = [(cat, title, text) for title, text in DATE_IDEAS[cat]]
    seen = {part.strip() for part in (request.query.get("skip") or "").split("|") if part.strip()}
    last = (request.query.get("last") or "").strip()
    fresh = [item for item in pool if item[1] not in seen]
    if not fresh:
        fresh = [item for item in pool if item[1] != last] or pool
    chosen, title, description = random.choice(fresh)
    return web.json_response({
        "ok": True,
        "title": title,
        "type": chosen,
        "description": description,
        "link": "",
        "photo": "",
        "source": "каталог",
        "cat": chosen,
    })


async def api_get_home(request):
    try:
        user_id = int(request.query.get("user_id", 0))
        rows = await db.get_home_items(user_id)
        return web.json_response([
            {
                "id": row["id"],
                "user_id": row["user_id"],
                "kind": row["kind"],
                "sub": row["sub"],
                "title": row["title"],
                "place": row["place"],
                "note": row["note"],
                "assignee": row["assignee"],
                "done": bool(row["done"]),
                "qty": int(row["qty"] or 1),
            }
            for row in rows
        ])
    except Exception as e:
        print("home list error:", _redact(e))
        return web.json_response({"ok": False, "error": "db"}, status=500)


async def api_add_home(request):
    try:
        data = await request.json()
        user_id = int(data.get("user_id") or 0)
        title = (data.get("title") or "").strip()[:80]
        kind = (data.get("kind") or "").strip()
        sub = (data.get("sub") or "").strip()
        who = (data.get("who") or "both").strip()
        if not title:
            return web.json_response({"ok": False, "error": "title"}, status=400)
        if kind not in ("покупки", "дела", "рецепты"):
            return web.json_response({"ok": False, "error": "kind"}, status=400)
        if kind == "покупки" and sub not in ("продукты", "другие"):
            sub = "продукты"
        if kind != "покупки":
            sub = ""
        if who not in ("both", "me", "partner"):
            who = "both"
        place = (data.get("place") or "").strip()[:40]
        note = (data.get("note") or "").strip()[:200]
        item_id = await db.add_home_item(user_id, kind, sub, title, place, note, who)
        return web.json_response({"ok": True, "id": item_id})
    except Exception as e:
        print("home save error:", _redact(e))
        return web.json_response({"ok": False, "error": "db"}, status=500)


async def api_set_home_done(request):
    try:
        data = await request.json()
        item_id = int(data.get("id") or 0)
        if not item_id:
            return web.json_response({"ok": False, "error": "id"}, status=400)
        await db.set_home_done(int(data.get("user_id") or 0), item_id, 1 if data.get("done") else 0)
        return web.json_response({"ok": True})
    except Exception as e:
        print("home done error:", _redact(e))
        return web.json_response({"ok": False, "error": "db"}, status=500)


async def api_set_home_qty(request):
    try:
        data = await request.json()
        item_id = int(data.get("id") or 0)
        if not item_id:
            return web.json_response({"ok": False, "error": "id"}, status=400)
        await db.set_home_qty(int(data.get("user_id") or 0), item_id, int(data.get("qty") or 1))
        return web.json_response({"ok": True})
    except Exception as e:
        print("home qty error:", _redact(e))
        return web.json_response({"ok": False, "error": "db"}, status=500)


async def api_clear_done_home(request):
    try:
        data = await request.json()
        kind = (data.get("kind") or "").strip()
        if kind not in ("покупки", "дела", "рецепты"):
            return web.json_response({"ok": False, "error": "kind"}, status=400)
        sub = (data.get("sub") or "").strip()
        if kind == "покупки" and sub not in ("продукты", "другие"):
            sub = "продукты"
        if kind != "покупки":
            sub = ""
        await db.delete_done_home_items(int(data.get("user_id") or 0), kind, sub)
        return web.json_response({"ok": True})
    except Exception as e:
        print("home clear error:", _redact(e))
        return web.json_response({"ok": False, "error": "db"}, status=500)


async def api_delete_home(request):
    try:
        data = await request.json()
        item_id = int(data.get("id") or 0)
        if not item_id:
            return web.json_response({"ok": False, "error": "id"}, status=400)
        await db.delete_home_item(int(data.get("user_id") or 0), item_id)
        return web.json_response({"ok": True})
    except Exception as e:
        print("home delete error:", _redact(e))
        return web.json_response({"ok": False, "error": "db"}, status=500)


async def api_get_dates(request):
    try:
        user_id = int(request.query.get("user_id", 0))
        rows = await db.get_dates(user_id)
        return web.json_response([
            {"user_id": row[0], "title": row[1], "cat": row[2], "description": row[3], "link": row[4], "photo": row[5], "status": row[6]}
            for row in rows
        ])
    except Exception as e:
        print("dates list error:", _redact(e))
        return web.json_response({"ok": False, "error": "db"}, status=500)


async def api_add_date(request):
    try:
        data = await request.json()
        user_id = int(data.get("user_id") or 0)
        title = (data.get("title") or "").strip()
        if not title:
            return web.json_response({"ok": False, "error": "title"}, status=400)
        created = await db.add_date(
            user_id,
            title,
            (data.get("cat") or "").strip(),
            data.get("description") or "",
            data.get("link") or "",
            data.get("photo") or "",
        )
        return web.json_response({"ok": True, "already": not created})
    except Exception as e:
        print("date save error:", _redact(e))
        return web.json_response({"ok": False, "error": "db", "detail": type(e).__name__}, status=500)


async def api_set_date_status(request):
    try:
        data = await request.json()
        status = data.get("status")
        title = (data.get("title") or "").strip()
        if status not in ("хотим", "сходили") or not title:
            return web.json_response({"ok": False, "error": "bad"}, status=400)
        await db.set_date_status(int(data.get("user_id") or 0), title, status)
        return web.json_response({"ok": True})
    except Exception as e:
        print("date status error:", _redact(e))
        return web.json_response({"ok": False, "error": "db"}, status=500)


async def api_delete_date(request):
    try:
        data = await request.json()
        title = (data.get("title") or "").strip()
        if not title:
            return web.json_response({"ok": False, "error": "title"}, status=400)
        await db.delete_date(int(data.get("user_id") or 0), title)
        return web.json_response({"ok": True})
    except Exception as e:
        print("date delete error:", _redact(e))
        return web.json_response({"ok": False, "error": "db"}, status=500)

async def api_add_reminder(request):
    try:
        data = await request.json()
        print(">>> NEW REMINDER:", data)
        await db.add_reminder(
            data.get("title"),
            data.get("event_date"),
            data.get("remind_at"),
            int(data.get("user_id") or 0),
            data.get("partner_id"),
            data.get("target"),
            data.get("text", "")
        )
        print(">>> Reminder saved")
        return web.json_response({"ok": True})
    except Exception as e:
        print(">>> Reminder error:", e)
        return web.json_response({"ok": False, "error": str(e)})

async def check_reminders():
    print("=== Reminder checker started ===")
    while True:
        try:
            try:
                await db.cleanup_old_events()
            except:
                pass
            reminders = await db.get_due_reminders()
            print(f"Due reminders: {len(reminders)}")
            print(f"Due reminders: {len(reminders)}")
            for r in reminders:
                rid, title, uid, pid, target, custom = r
                text = f"{custom or 'Не забудьте о вашем событии'}\n\n<b>{title}</b>"
                print(f"Sending {rid} to {uid}/{pid}")
                try:
                    if target in ("me", "both") and uid:
                        await bot.send_message(int(uid), text, parse_mode="HTML")
                    if target in ("partner", "both") and pid:
                        await bot.send_message(int(pid), text, parse_mode="HTML")
                    await db.mark_reminder_sent(rid)
                    print(f"Sent {rid}")
                except Exception as e:
                    print(f"Send fail: {e}")
        except Exception as e:
            print("Checker error:", e)
        await asyncio.sleep(15)

async def start_web_server():
    app = web.Application()
    app.router.add_get("/", handle_index)
    app.router.add_get("/api/me", api_me)
    app.router.add_post("/api/link", api_link)
    app.router.add_post("/api/unlink", api_unlink)
    app.router.add_post("/api/event", api_add_event)
    app.router.add_post("/api/event/delete", api_delete_event)
    app.router.add_post("/api/reminder", api_add_reminder)
    app.router.add_post("/api/wish/status", api_set_wish_status)
    app.router.add_post("/api/wish/facts", api_set_wish_facts)
    app.router.add_post("/api/wish/delete", api_delete_wish)
    app.router.add_post("/api/wish", api_add_wish)
    app.router.add_get("/api/wishes", api_get_wishes)
    app.router.add_post("/api/mood", api_set_mood)
    app.router.add_get("/api/mood", api_get_mood)
    app.router.add_get("/api/random-movie", api_random_movie)
    app.router.add_get("/api/movie-info", api_movie_info)
    app.router.add_get("/api/poster", api_movie_poster)
    app.router.add_get("/api/image", api_image)
    app.router.add_get("/api/date-idea", api_date_idea)
    app.router.add_get("/api/home", api_get_home)
    app.router.add_post("/api/home", api_add_home)
    app.router.add_post("/api/home/done", api_set_home_done)
    app.router.add_post("/api/home/qty", api_set_home_qty)
    app.router.add_post("/api/home/delete", api_delete_home)
    app.router.add_post("/api/home/clear-done", api_clear_done_home)
    app.router.add_get("/api/dates", api_get_dates)
    app.router.add_post("/api/dates", api_add_date)
    app.router.add_post("/api/dates/status", api_set_date_status)
    app.router.add_post("/api/dates/delete", api_delete_date)
    app.router.add_get("/api/events", api_get_events)
    
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "0.0.0.0", PORT)
    await site.start()
    print(f"Web server started on port {PORT}")

async def main():
    await db.init_db()
    await start_web_server()
    asyncio.create_task(check_reminders())
    await dp.start_polling(bot)

if __name__ == "__main__":
    asyncio.run(main())
