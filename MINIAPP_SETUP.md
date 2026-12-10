# NetXStream Player mini app - setup (Hinglish)

Link ka raasta: `https://desibaddie.online/<token>` -> Telegram me mini app (`netxstream.online/tg`) -> button
**Send all files in Telegram** -> bot Database channel se saari files user ko forward karta hai.

## 1. Secret banao
VPS pe: `openssl rand -hex 32` -> ye text bot ke `.env` me `MINIAPP_SECRET` aur Player ke `.env` me `TG_SECRET` dono jagah SAME daalo.

## 2. BotFather me mini app
1. @BotFather -> `/newapp` -> apna file bot chuno
2. Title, description, photo do (GIF skip kar sakte ho)
3. **Web App URL:** `https://netxstream.online/tg`
4. **Short name:** `files` (kuch bhi, bas yaad rakho)

## 3. Bot ka .env (desibaddie.online wala server)
```
DOMAIN=desibaddie.online
MINIAPP_SHORTNAME=files
MINIAPP_SECRET=<step 1 ka text>
```
Phir `docker compose up -d --build`. (desibaddie.online ka A record VPS IP pe hona chahiye.)

## 4. Player ka .env (netxstream.online wala server)
```
TG_BOT_API=https://desibaddie.online
TG_SECRET=<step 1 ka text>
```
Phir `docker compose up -d --build`.

## 5. Test
Bot se koi link banao -> `https://desibaddie.online/<token>` phone pe kholo -> Telegram me mini app khulega -> button dabao -> files chat me aa jayengi.

## Samajhne ki baatein
- User ne bot kabhi start nahi kiya ho to mini app "Start the bot" button dikhata hai (Telegram bot ko khud chat shuru karne nahi deta).
- Force-subscribe pehle jaisa: join nahi kiya to join screen bot chat me aati hai.
- `MINIAPP_SHORTNAME` khaali rakho to links pehle jaisa seedha bot chat me khulenge.
- Channel-bot (Autoposter ka alag bot) wale links purane tarike se hi khulte hain.
- Bot ka mini app API (`/api/miniapp/*`) bina secret ke 404 deta hai.
- Tests: `python3 tests/test_miniapp.py` (bot).
