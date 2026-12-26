# meta source: https://raw.githubusercontent.com/Wersixx/Wers1xx/main/WersMusic.py
# meta developer: @Wers1xx

import asyncio
import re
import time

from .. import loader, utils

SESSION_TTL = 600  # сколько живёт форма с треками, сек

# Служебные кнопки: сравниваются ЦЕЛИКОМ, а не как часть названия
SERVICE_WORDS = {
    "назад", "вперед", "вперёд", "отмена", "закрыть", "меню", "главное меню",
    "главная", "back", "next", "cancel", "close",
}

TRIGGER = re.compile(r"^\s*верс(?:[\s,:]+|$)(.*)", re.IGNORECASE | re.DOTALL)


@loader.tds
class WersMusicMod(loader.Module):
    """Поиск и скачивание музыки через @WersModule_Musicbot + Шазам по видео"""

    strings = {
        "name": "WersMusic",
        "searching": "<emoji document_id=5231012545799666522>🔍</emoji> <b>Ищу: {}</b>",
        "shazaming": "<emoji document_id=5231012545799666522>🔍</emoji> <b>Распознаю трек из медиа...</b>",
        "no_args": "<emoji document_id=5210952531676504517>❌</emoji> <b>Укажите название песни или ответьте на видео/аудио</b>\n\n<b>Пример:</b> <code>.wm название песни</code>\nили реплай на видео + <code>.wm</code>",
        "bot_not_found": "<emoji document_id=5210952531676504517>❌</emoji> <b>Бот не найден</b>",
        "no_results": "<emoji document_id=5210952531676504517>❌</emoji> <b>Ничего не найдено</b>",
        "select_track": "🎵 <b>Выберите трек:</b> {}",
        "downloading": "<emoji document_id=6030828743004524170>📥</emoji> <b>Скачиваю...</b>",
        "error": "<emoji document_id=5210952531676504517>❌</emoji> <b>Ошибка:</b> {}",
        "expired": "❌ Сессия истекла",
        "sub_required": "‼️ <b>Для использования модуля необходимо подписаться на каналы бота:</b>",
        "sub_owner": "‼️ <b>Бот просит подписку. Владелец модуля должен один раз выполнить</b> <code>.wm</code>",
        "ignore_warning": "Если проигнорировать подписку на ресурсы то вы не сможете использовать модуль!",
        "ignored_text": "<emoji document_id=5210952531676504517>❌</emoji> <b>Подписка проигнорирована. Модуль отменен.</b>",
        "bad_id": "❌ <b>Укажите ID или ответьте на сообщение пользователя</b>",
        "added": "✅ <b>Доступ выдан:</b> <code>{}</code>\nПусть пишет: <code>Верс название песни</code>",
        "removed": "🗑 <b>Доступ забран:</b> <code>{}</code>",
        "not_in_list": "❌ <b>Этого пользователя нет в списке</b>",
        "list": "👥 <b>Доступ к WersMusic:</b>\n{}",
        "list_empty": "👥 <b>Список доступа пуст</b>",
    }

    async def client_ready(self, client, db):
        self.client = client
        self.bot = "WersModule_Musicbot"
        self.me = (await client.get_me()).id
        self.cache = {}
        self.lock = asyncio.Lock()  # с ботом работаем строго по одному запросу

    # ───────────────────────── доступ ─────────────────────────

    def _allowed(self):
        return list(self.get("allowed", []))

    def _can_use(self, user_id) -> bool:
        return user_id == self.me or user_id in self._allowed()

    async def _target_id(self, message):
        args = utils.get_args_raw(message).strip()
        if args.isdigit():
            return int(args)
        if not args:
            reply = await message.get_reply_message()
            if reply:
                return reply.sender_id
        return None

    @loader.command()
    async def wmadd(self, message):
        """<id/реплай> - Выдать доступ к модулю"""
        uid = await self._target_id(message)
        if not uid:
            await utils.answer(message, self.strings["bad_id"])
            return
        allowed = self._allowed()
        if uid not in allowed:
            allowed.append(uid)
            self.set("allowed", allowed)
        await utils.answer(message, self.strings["added"].format(uid))

    @loader.command()
    async def wmdel(self, message):
        """<id/реплай> - Забрать доступ"""
        uid = await self._target_id(message)
        if not uid:
            await utils.answer(message, self.strings["bad_id"])
            return
        allowed = self._allowed()
        if uid not in allowed:
            await utils.answer(message, self.strings["not_in_list"])
            return
        allowed.remove(uid)
        self.set("allowed", allowed)
        await utils.answer(message, self.strings["removed"].format(uid))

    @loader.command()
    async def wmlist(self, message):
        """Список пользователей с доступом"""
        allowed = self._allowed()
        if not allowed:
            await utils.answer(message, self.strings["list_empty"])
            return
        text = "\n".join(f"• <code>{uid}</code>" for uid in allowed)
        await utils.answer(message, self.strings["list"].format(text))

    @loader.watcher(only_messages=True)
    async def watcher(self, message):
        match = TRIGGER.match(message.raw_text or "")
        if not match or not self._can_use(message.sender_id):
            return
        await self._request(message, match.group(1).strip(), silent_if_empty=True)

    @loader.command()
    async def wm(self, message):
        """<название> - Найти и скачать музыку / реплай на видео = Шазам"""
        await self._request(message, utils.get_args_raw(message))

    # ───────────────────────── разбор сообщений бота ─────────────────────────

    @staticmethod
    def _is_audio(msg) -> bool:
        if not msg.media:
            return False
        if msg.audio:
            return True
        doc = msg.document
        return bool(doc and doc.mime_type and "audio" in doc.mime_type)

    @staticmethod
    def _buttons(msg):
        return [btn for row in (msg.buttons or []) for btn in row]

    @staticmethod
    def _clean(text: str) -> str:
        """Убирает эмодзи и знаки по краям: '❌ Отмена' -> 'отмена'"""
        return re.sub(r"^[\W_]+|[\W_]+$", "", text.strip().lower())

    def _is_more(self, text: str) -> bool:
        t = self._clean(text)
        return "больше трек" in t or t in ("больше", "ещё", "еще")

    def _is_track(self, btn) -> bool:
        # Трек — это только callback-кнопка (ссылки и 🔍 отсекаются сразу)
        if not getattr(btn, "data", None):
            return False
        text = (btn.text or "").strip()
        clean = self._clean(text)
        if not clean or text.startswith("➕") or self._is_more(text):
            return False
        if re.fullmatch(r"\d+\s*/\s*\d+", clean):  # счётчик страниц
            return False
        return clean not in SERVICE_WORDS

    def _is_sub_request(self, msg) -> bool:
        buttons = self._buttons(msg)
        if not any(getattr(b, "url", None) for b in buttons):
            return False
        everything = " ".join([msg.raw_text or ""] + [b.text or "" for b in buttons])
        if "подпис" not in everything.lower():
            return False
        tracks = [
            b for b in buttons
            if self._is_track(b)
            and not any(w in b.text.lower() for w in ("подпис", "провер", "спасибо"))
        ]
        return not tracks

    def _parse(self, messages, known):
        """Собирает треки и кнопку 'Больше треков' из сообщений бота"""
        tracks, more, seen = [], None, set(known)
        for msg in messages:
            for btn in self._buttons(msg):
                if getattr(btn, "data", None) and self._is_more(btn.text or ""):
                    more = (btn, msg)
                elif self._is_track(btn) and btn.data not in seen:
                    seen.add(btn.data)
                    tracks.append({"title": btn.text.strip(), "btn": btn})
        return tracks, more

    async def _wait(self, bot, after_id, *, want, timeout, known=(), edited=None):
        """
        Ждёт ответ бота. want: набор из "audio", "tracks".
        edited: сообщение, которое бот может отредактировать вместо отправки нового.
        Возвращает (тип, данные)
        """
        deadline = time.time() + timeout
        last_sig, stable_since = None, 0
        found = (None, None)

        while time.time() < deadline:
            await asyncio.sleep(0.5)
            fresh = await self.client.get_messages(bot, limit=20, min_id=after_id)
            fresh = sorted((m for m in fresh if not m.out), key=lambda m: m.id)

            if "audio" in want:
                for msg in fresh:
                    if self._is_audio(msg):
                        return "audio", msg

            for msg in fresh:
                if self._is_sub_request(msg):
                    return "sub", msg

            if edited is not None:
                current = await self.client.get_messages(bot, ids=edited.id)
                # учитываем старое сообщение, только если в нём появились новые треки
                if current and self._parse([current], known)[0]:
                    fresh.insert(0, current)

            tracks, more = self._parse(fresh, known)
            if not tracks:
                continue

            # Бот может дописывать кнопки редактированием — ждём, пока список устоится
            sig = tuple(t["btn"].data for t in tracks)
            if sig != last_sig:
                last_sig, stable_since = sig, time.time()
            found = ("tracks", (tracks, more))
            # если ждём аудио (Шазам), даём боту больше времени до показа кнопок
            pause = 10 if "audio" in want else 2
            if "tracks" in want and time.time() - stable_since >= pause:
                return found

        return found if "tracks" in want else (None, None)

    # ───────────────────────── основной запрос ─────────────────────────

    def _purge(self):
        now = time.time()
        for sid in [k for k, s in self.cache.items() if now - s["ts"] > SESSION_TTL]:
            self.cache.pop(sid, None)

    async def _cleanup(self, bot):
        """Удаляет диалог с ботом, только если не осталось открытых форм"""
        self._purge()
        if self.cache:
            return
        try:
            await self.client.delete_dialog(bot)
        except Exception:
            pass

    async def _request(self, message, args, silent_if_empty=False):
        reply = await message.get_reply_message()
        media = None
        if reply and (
            reply.video or reply.audio or reply.voice or reply.video_note
            or (reply.document and reply.document.mime_type
                and reply.document.mime_type.split("/")[0] in ("video", "audio"))
        ):
            media = reply.media

        # "Верс текст" реплаем на чужое медиа — это поиск по тексту, а не Шазам
        if silent_if_empty and args:
            media = None

        if not args and not media:
            if not silent_if_empty:
                await utils.answer(message, self.strings["no_args"])
            return

        text = (
            self.strings["shazaming"] if media
            else self.strings["searching"].format(utils.escape_html(args))
        )
        # своё сообщение редактируем, на чужое отвечаем
        status = await (utils.answer(message, text) if message.out else message.reply(text))

        ctx = {
            "chat": message.chat_id,
            "reply_to": reply.id if reply else (None if message.out else message.id),
            "args": args,
            "media": media,
            "owner": message.sender_id == self.me,
        }

        try:
            bot = await self.client.get_entity(self.bot)
        except Exception:
            await utils.answer(status, self.strings["bot_not_found"])
            return

        async with self.lock:
            try:
                await self._search(bot, status, ctx)
            except Exception as e:
                await utils.answer(status, self.strings["error"].format(utils.escape_html(str(e))))
                await self._cleanup(bot)

    async def _search(self, bot, status, ctx):
        """status — обычное сообщение или inline-форма (после подписки)"""
        if ctx["media"]:
            sent = await self.client.send_file(bot, ctx["media"])
            kind, data = await self._wait(bot, sent.id, want=("audio", "tracks"), timeout=90)
        else:
            sent = await self.client.send_message(bot, ctx["args"])
            kind, data = await self._wait(bot, sent.id, want=("audio", "tracks"), timeout=40)

        if kind == "audio":
            await self._send_track(ctx, data)
            await status.delete()
            await self._cleanup(bot)
        elif kind == "tracks":
            await self._open_tracks(bot, status, ctx, *data)
        elif kind == "sub":
            await self._open_sub(bot, status, ctx, data)
        else:
            await utils.answer(status, self.strings["no_results"])
            await self._cleanup(bot)

    async def _send_track(self, ctx, audio_msg):
        await self.client.send_file(ctx["chat"], audio_msg.media, reply_to=ctx["reply_to"])

    async def _show(self, target, text, markup):
        """Открывает новую форму или редактирует уже открытую"""
        if hasattr(target, "unit_id"):
            await target.edit(text=text, reply_markup=markup)
            return
        await self.inline.form(
            text=text,
            message=target,
            reply_markup=markup,
            ttl=SESSION_TTL,
            disable_security=True,  # права проверяем сами в обработчиках
        )

    # ───────────────────────── форма с треками ─────────────────────────

    def _new_session(self, data):
        self._purge()
        sid = utils.rand(12)
        self.cache[sid] = {"ts": time.time(), "busy": False, **data}
        return sid

    async def _open_tracks(self, bot, status, ctx, tracks, more):
        sid = self._new_session(
            {"bot": bot, "ctx": ctx, "pages": [tracks], "page": 0, **self._more(more)}
        )
        await self._show(status, *self._render(sid))

    @staticmethod
    def _more(more):
        button, msg = more or (None, None)
        return {"more": button, "more_msg": msg}

    def _btn(self, text, handler, *args):
        return {"text": text, "callback": handler, "args": args}

    def _render(self, sid):
        s = self.cache[sid]
        page, total = s["page"], len(s["pages"])
        offset = sum(len(p) for p in s["pages"][:page])

        markup = [
            [self._btn(f"{offset + i + 1}. {t['title'][:60]}", self._cb_track, sid, page, i)]
            for i, t in enumerate(s["pages"][page])
        ]
        if total > 1:
            markup.append([
                self._btn("◀️", self._cb_page, sid, (page - 1) % total),
                self._btn(f"{page + 1}/{total}", self._cb_page, sid, page),
                self._btn("▶️", self._cb_page, sid, (page + 1) % total),
            ])
        if s["more"]:
            markup.append([self._btn("➕ Больше треков", self._cb_more, sid)])
        markup.append([self._btn("❌ Отмена", self._cb_cancel, sid)])

        query = utils.escape_html(s["ctx"]["args"])
        return self.strings["select_track"].format(query), markup

    async def _session(self, call, sid, owner_only=False):
        uid = call.from_user.id
        if not self._can_use(uid) or (owner_only and uid != self.me):
            await call.answer("⛔ Нет доступа", alert=True)
            return None
        self._purge()
        s = self.cache.get(sid)
        if not s:
            await call.answer(self.strings["expired"], alert=True)
            return None
        if s["busy"]:
            await call.answer("⏳ Подождите...")
            return None
        return s

    async def _cb_page(self, call, sid, page):
        s = await self._session(call, sid)
        if not s:
            return
        if page == s["page"]:
            await call.answer()
            return
        s["page"] = page
        await self._show(call, *self._render(sid))

    async def _cb_more(self, call, sid):
        s = await self._session(call, sid)
        if not s or not s["more"]:
            return
        s["busy"] = True
        await call.answer("🔄 Загружаю ещё треки...")
        try:
            async with self.lock:
                button, bot = s["more"], s["bot"]
                last = await self.client.get_messages(bot, limit=1)
                after_id = last[0].id if last else 0
                known = [t["btn"].data for p in s["pages"] for t in p]
                source = s["more_msg"]
                await self._click(button)
                kind, data = await self._wait(
                    bot, after_id, want=("tracks",), timeout=30,
                    known=known, edited=source,
                )
            s["ts"] = time.time()
            if kind == "tracks":
                tracks, more = data
                s.update(self._more(more))
                s["pages"].append(tracks)
                s["page"] = len(s["pages"]) - 1
            else:
                s["more"] = None
            if sid in self.cache:  # пока грузили, могли нажать "Отмена"
                await self._show(call, *self._render(sid))
        finally:
            s["busy"] = False

    async def _click(self, button):
        try:
            await button.click()
        except Exception as e:
            # боты часто не отвечают на callback вовремя, но сообщение всё равно присылают
            if "timeout" not in type(e).__name__.lower():
                raise

    async def _cb_track(self, call, sid, page, idx):
        s = await self._session(call, sid)
        if not s:
            return
        s["busy"] = True
        await call.answer("✅ Выбрано")
        bot, ctx = s["bot"], s["ctx"]
        try:
            await call.edit(text=self.strings["downloading"])
            async with self.lock:
                last = await self.client.get_messages(bot, limit=1)
                after_id = last[0].id if last else 0
                await self._click(s["pages"][page][idx]["btn"])
                kind, data = await self._wait(bot, after_id, want=("audio",), timeout=60)
                if kind == "audio":
                    await self._send_track(ctx, data)
            if kind == "audio":
                await call.delete()
            else:
                reason = "бот просит подписку" if kind == "sub" else "Файл не найден"
                await call.edit(text=self.strings["error"].format(reason))
        except Exception as e:
            await call.edit(text=self.strings["error"].format(utils.escape_html(str(e))))
        finally:
            self.cache.pop(sid, None)
            async with self.lock:
                await self._cleanup(bot)

    async def _cb_cancel(self, call, sid):
        uid = call.from_user.id
        if not self._can_use(uid):
            await call.answer("⛔ Нет доступа", alert=True)
            return
        s = self.cache.pop(sid, None)
        await call.answer("🔴 Отмена")
        await call.delete()
        if s:
            async with self.lock:
                await self._cleanup(s["bot"])

    # ───────────────────────── подписка (только владелец) ─────────────────────────

    async def _open_sub(self, bot, status, ctx, msg):
        if not ctx["owner"]:
            await utils.answer(status, self.strings["sub_owner"])
            await self._cleanup(bot)
            return

        links = [b for b in self._buttons(msg) if getattr(b, "url", None)]
        sid = self._new_session({"bot": bot, "ctx": ctx, "links": links})
        markup = [[{"text": f"📢 {b.text}", "url": b.url}] for b in links]
        markup.append([
            self._btn("✅ Подписаться", self._cb_sub, sid),
            self._btn("❌ Игнор", self._cb_ignore, sid),
        ])
        await self._show(status, self.strings["sub_required"], markup)

    async def _cb_sub(self, call, sid):
        s = await self._session(call, sid, owner_only=True)
        if not s:
            return
        s["busy"] = True
        await call.answer("🔄 Проверяем подписки...")

        from hikkaritl.tl.functions.channels import JoinChannelRequest
        from hikkaritl.tl.functions.messages import ImportChatInviteRequest

        for btn in s["links"]:
            if "t.me/" not in btn.url:
                continue
            path = btn.url.split("t.me/")[-1].split("?")[0].strip("/")
            try:
                if path.startswith("+") or path.startswith("joinchat/"):
                    invite = path.split("/")[-1].lstrip("+")
                    await self.client(ImportChatInviteRequest(invite))
                else:
                    await self.client(JoinChannelRequest(path.split("/")[0]))
                await asyncio.sleep(0.5)
            except Exception:
                pass

        self.cache.pop(sid, None)
        async with self.lock:
            try:
                await self._search(s["bot"], call, s["ctx"])
            except Exception as e:
                await call.edit(text=self.strings["error"].format(utils.escape_html(str(e))))
                await self._cleanup(s["bot"])

    async def _cb_ignore(self, call, sid):
        if not await self._session(call, sid, owner_only=True):
            return
        await call.edit(
            text=self.strings["ignore_warning"],
            reply_markup=[[
                self._btn("Подтвердить", self._cb_ignore_confirm, sid),
                self._btn("Отменить", self._cb_cancel, sid),
            ]],
        )

    async def _cb_ignore_confirm(self, call, sid):
        s = await self._session(call, sid, owner_only=True)
        if not s:
            return
        self.cache.pop(sid, None)
        await call.answer("❌ Отменено")
        await call.edit(text=self.strings["ignored_text"])
        async with self.lock:
            await self._cleanup(s["bot"])
