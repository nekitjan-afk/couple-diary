# Couple Dairy — Telegram Mini App для пар

Приложение внутри Telegram с общим календарём и воспоминаниями.

## Что умеет сейчас
- Общий календарь (события видны обоим)
- Раздел «Воспоминания» (название, дата, место)
- Красивый интерфейс Mini App

## Как запустить

### 1. Создай бота
Напиши [@BotFather](https://t.me/BotFather) → `/newbot` → получи токен.

### 2. Установи зависимости
```bash
cd couple-app
python -m venv venv
source venv/bin/activate          # Windows: venv\Scripts\activate
pip install -r requirements.txt
```

### 3. Настрой .env
Скопируй `.env.example` в `.env` и вставь свой токен:
```
BOT_TOKEN=123456:ABC-DEF...
WEBAPP_URL=http://localhost:8080
TMDB_API_KEY=
```

`TMDB_API_KEY` необязателен. Случайный фильм в виш-листе («Смотреть» → «Случайный») запрашивается у [The Movie Database](https://www.themoviedb.org/) (`/discover/movie`). Свой бесплатный ключ можно создать на https://www.themoviedb.org/settings/api и положить в `TMDB_API_KEY`. Если переменная пустая, используется ключ, который уже был в приложении. Если TMDB не отвечает, фильм берётся из категорий фильмов русской Википедии — для этого ключ не нужен. Локальный массив фильмов больше не используется.

Вкладка «Дом» — общие покупки, дела и рецепты. Покупки делятся на «Продукты» и «Другие покупки». Пункт можно отметить сделанным и назначить на себя, партнёра или обоих. Список виден обоим.

Случайное свидание берётся из каталога обычных идей на русском: общение, отдых, еда, активный отдых и творчество. «Все» смешивает эти разделы. Кнопка «Сохранить» кладёт идею в список под генератором, общий с партнёром.

### 4. Запусти
```bash
python bot.py
```

### 5. Открой бота в Telegram
Напиши `/start` — появится кнопка «Открыть приложение».

## Важно про Mini App
Для полноценной работы Mini App нужен **HTTPS**.  
Локально можно тестировать через:
- [ngrok](https://ngrok.com/) (`ngrok http 8080`)
- или [Cloudflare Tunnel](https://developers.cloudflare.com/cloudflare-one/connections/connect-apps/)

После получения публичного HTTPS-адреса впиши его в `WEBAPP_URL` в файле `.env`.

## Приложение Android и iPhone

Оболочка Capacitor открывает тот же адрес, который бот уже раздаёт. Бот не копируется во второе приложение. Публичного адреса в репозитории нет: на Railway он задан переменной `WEBAPP_URL`. В оболочку кладётся тот же адрес.

Нужен Node.js 22 или новее.

```bash
cp native.url.example native.url
```

Открой `native.url` и оставь одну строку без кавычек: тот самый `https://…`, что стоит в `WEBAPP_URL`. Затем:

```bash
npm install
npx cap sync
```

`npx cap sync` записывает адрес в проекты Android и iPhone. Если адрес изменился, команду нужно выполнить снова. Пока файла `native.url` нет, оболочка показывает короткую страницу с этой же подсказкой.

### Android: apk и aab

Открой папку `android` в Android Studio.

- APK: Build → Build Bundle(s) / APK(s) → Build APK(s)
- AAB: Build → Build Bundle(s) / APK(s) → Build Bundle(s)

Если Android SDK уже установлен, отладочный apk собирается так:

```bash
cd android
./gradlew assembleDebug
```

Файл будет в `android/app/build/outputs/apk/debug/app-debug.apk`. Релизный пакет: `./gradlew bundleRelease` (подпись настраивается в Android Studio). Аккаунт Google Play здесь не создаётся, сборка в магазин не отправляется.

### iPhone: ipa

ipa собирается только на Mac в Xcode. На Linux этого архива нет.

```bash
open ios/App/App.xcodeproj
```

Xcode подключает локальный пакет `ios/App/CapApp-SPM`. Дальше выбери свою команду подписи и Product → Archive. ipa забирается из Organizer. Аккаунт Apple Developer здесь не создаётся, в App Store ничего не отправляется.

Страница внутри оболочки — та же, что открывает кнопка бота. Человека она по-прежнему узнаёт по Telegram, отдельного входа в оболочке нет.

## Что дальше
- Доделать систему связки пар (сейчас упрощённо)
- Реализовать загрузку фото в воспоминания
- Добавить уведомления
- Улучшить дизайн

## Структура
- `bot.py` — бот + веб-сервер
- `database.py` — база данных (SQLite)
- `index.html` — интерфейс Mini App, его отдаёт бот
- `android/`, `ios/`, `www/` — оболочка Android и iPhone. Она открывает адрес из `native.url`
