# -*- coding: utf-8 -*-
"""
Artem | Web Developer — бот-визитка (aiogram 3)
Запуск: python bot.py
Конфиг: переменные окружения BOT_TOKEN / ADMIN_ID, иначе config.json рядом с файлом.
База:   artem_web.db рядом с ботом (или путь в переменной DB_PATH).
"""
import asyncio
import html
import json
import os
import sqlite3
import time

from aiogram import Bot, Dispatcher, F, Router
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters import Command, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import (BotCommand, BotCommandScopeChat, CallbackQuery, FSInputFile,
                           InlineKeyboardButton, InlineKeyboardMarkup, Message)

# ───────────────────────── Конфиг ─────────────────────────
def load_config():
    """BOT_TOKEN и ADMIN_ID: сначала переменные окружения, затем config.json рядом с ботом."""
    token = os.getenv("BOT_TOKEN", "")
    admin = os.getenv("ADMIN_ID", "")
    cfg_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "config.json")
    if os.path.exists(cfg_path):
        try:
            with open(cfg_path, encoding="utf-8") as f:
                cfg = json.load(f)
            token = token or str(cfg.get("bot_token", ""))
            admin = admin or str(cfg.get("admin_id", "") or "")
        except Exception:
            pass
    try:
        admin_id = int(admin or 0)
    except ValueError:
        admin_id = 0
    return token, admin_id

BOT_TOKEN, ADMIN_ID = load_config()
DB_PATH = os.getenv("DB_PATH", os.path.join(os.path.dirname(os.path.abspath(__file__)), "artem_web.db"))

# ───────────────────────── База данных ─────────────────────────
def _conn():
    c = sqlite3.connect(DB_PATH)
    c.row_factory = sqlite3.Row
    return c

def run(q, args=()):
    c = _conn()
    try:
        cur = c.execute(q, args); c.commit(); return cur.lastrowid
    finally:
        c.close()

def one(q, args=()):
    c = _conn()
    try:
        r = c.execute(q, args).fetchone()
        return dict(r) if r else None
    finally:
        c.close()

def rows(q, args=()):
    c = _conn()
    try:
        return [dict(r) for r in c.execute(q, args).fetchall()]
    finally:
        c.close()

def init_db():
    c = _conn()
    try:
        c.executescript("""
        CREATE TABLE IF NOT EXISTS services(
            id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT, price TEXT, descr TEXT);
        CREATE TABLE IF NOT EXISTS works(
            id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT, descr TEXT, url TEXT, photo TEXT);
        CREATE TABLE IF NOT EXISTS leads(
            id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER, username TEXT,
            name TEXT, business TEXT, city TEXT, task TEXT, created INTEGER,
            status TEXT DEFAULT 'new');
        CREATE TABLE IF NOT EXISTS users(user_id INTEGER PRIMARY KEY, first_seen INTEGER);
        CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT);
        """)
        c.commit()
    finally:
        c.close()

def sget(key, default=""):
    r = one("SELECT value FROM settings WHERE key=?", (key,))
    return r["value"] if r else default

def sset(key, value):
    run("INSERT INTO settings(key,value) VALUES(?,?) "
        "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, str(value)))

def brief_on():
    return sget("brief_enabled", "1") == "1"

def seed():
    if not rows("SELECT id FROM services LIMIT 1"):
        for s in [
            ("Сайт-визитка", "от 15 000 ₽",
             "1–3 экрана: услуги, цены, работы, контакты, карта. Срок от 5 дней."),
            ("Лендинг", "от 25 000 ₽",
             "Продающая страница под одну услугу: оффер, кейсы, форма заявки. Срок 7–10 дней."),
            ("Сайт-каталог", "от 40 000 ₽",
             "Каталог услуг и работ, фильтры, заявки. Срок от 14 дней."),
        ]:
            run("INSERT INTO services(name,price,descr) VALUES(?,?,?)", s)
    for k, v in {
        "welcome": "Привет! Я Артём — делаю сайты для малого бизнеса.\n\n"
                   "Здесь можно посмотреть услуги и цены, примеры работ "
                   "и оставить заявку — отвечу в течение пары часов.",
        "process": "1. Бриф — коротко о бизнесе и задаче.\n"
                   "2. Макет — показываю дизайн, вносим правки.\n"
                   "3. Разработка — вёрстка, формы, мобильная версия.\n"
                   "4. Запуск — домен, хостинг, аналитика.\n\n"
                   "Предоплата 50%, остаток после приёмки.",
        "contact_url": "https://t.me/artemweb",
        "brief_enabled": "1",
    }.items():
        run("INSERT OR IGNORE INTO settings(key,value) VALUES(?,?)", (k, v))

# ───────────────────────── Хелперы ─────────────────────────
ST = {"new": "🆕 новая", "work": "💬 в работе", "done": "✅ закрыта", "no": "⛔ отказ"}
TEXTS = {"welcome": "Приветствие", "process": "Этапы работы", "contact_url": "Ссылка «Написать мне»"}

def esc(x):
    return html.escape(str(x))

def block(text):
    return esc(text)

def clip(text, limit=64):
    """Подпись кнопки под лимиты Telegram: считаем в байтах UTF-8, режем аккуратно."""
    text = str(text)
    b = text.encode("utf-8")
    if len(b) <= limit:
        return text
    return b[:limit - 3].decode("utf-8", "ignore") + "…"

def btn(text, data=None, url=None):
    return InlineKeyboardButton(text=text, callback_data=data, url=url)

def kb(*r):
    return InlineKeyboardMarkup(inline_keyboard=list(r))

async def show_text(cb, text, markup=None):
    try:
        await cb.message.edit_text(text, reply_markup=markup)
    except TelegramBadRequest as e:
        if "message is not modified" in str(e):
            return
        try:
            await cb.message.delete()
        except TelegramBadRequest:
            pass
        await cb.message.answer(text, reply_markup=markup)

CANCEL_A = kb([btn("✖️ Отмена", "a:cancel")])
CANCEL_P = kb([btn("✖️ Отмена", "p:cancel")])
BACK_MENU = kb([btn("← В меню", "p:menu")])
BACK_BRIEF = kb([btn("📝 Оставить заявку", "p:brief")], [btn("← В меню", "p:menu")])

def public_menu():
    r = [[btn("💰 Услуги и цены", "p:prices")],
         [btn("🗂 Примеры работ", "p:works:0")],
         [btn("🧭 Этапы работы", "p:process")]]
    if brief_on():
        r.append([btn("📝 Оставить заявку", "p:brief")])
    cu = sget("contact_url")
    if cu.startswith(("http://", "https://")):
        r.append([btn("✉️ Написать мне", url=cu)])
    return kb(*r)

def panel_text():
    u = one("SELECT COUNT(*) AS c FROM users")["c"]
    tot = one("SELECT COUNT(*) AS c FROM leads")["c"]
    new = one("SELECT COUNT(*) AS c FROM leads WHERE status='new'")["c"]
    wrk = one("SELECT COUNT(*) AS c FROM leads WHERE status='work'")["c"]
    done = one("SELECT COUNT(*) AS c FROM leads WHERE status='done'")["c"]
    sv = one("SELECT COUNT(*) AS c FROM services")["c"]
    wk = one("SELECT COUNT(*) AS c FROM works")["c"]
    return ("<b>Панель управления</b>\n\n"
            f"Пользователей: {u}\n"
            f"Заявок: {tot} · новых: {new} · в работе: {wrk} · закрыто: {done}\n"
            f"Услуг: {sv} · работ: {wk}\n"
            f"Приём заявок: {'включён 🟢' if brief_on() else 'выключен 🔴'}")

def panel_kb():
    return kb(
        [btn("🛠 Услуги", "a:svc"), btn("🗂 Работы", "a:wrk")],
        [btn("✏️ Тексты", "a:txt"), btn("📥 Заявки", "a:leads")],
        [btn("🟢 Приём: вкл — выключить" if brief_on() else "🔴 Приём: выкл — включить", "a:toggle")],
        [btn("📊 Статистика", "a:stats")])

def services_kb():
    r = [[btn(clip(f'{s["name"]} — {s["price"]}'), f'a:svc:{s["id"]}')]
         for s in rows("SELECT * FROM services ORDER BY id")]
    r.append([btn("➕ Добавить услугу", "a:svc:add")])
    r.append([btn("← Панель", "a:panel")])
    return kb(*r)

def works_kb():
    r = [[btn(clip(w["title"]), f'a:wrk:{w["id"]}')]
         for w in rows("SELECT * FROM works ORDER BY id DESC")]
    r.append([btn("➕ Добавить работу", "a:wrk:add")])
    r.append([btn("← Панель", "a:panel")])
    return kb(*r)

def texts_kb():
    r = [[btn(title, f"a:txt:{key}")] for key, title in TEXTS.items()]
    r.append([btn("← Панель", "a:panel")])
    return kb(*r)

def lead_text(l):
    when = time.strftime("%d.%m.%Y %H:%M", time.gmtime(l["created"] + 3 * 3600)) + " МСК"
    uname = f'@{l["username"]}' if l["username"] else "без username"
    return (f'<b>Заявка #{l["id"]}</b> · {ST.get(l["status"], l["status"])}\n\n'
            f'Имя: {esc(l["name"])}\nБизнес: {esc(l["business"])}\nГород: {esc(l["city"])}\n'
            f'Задача: {esc(l["task"])}\n\n'
            f'Контакт: {esc(uname)} · <a href="tg://user?id={l["user_id"]}">открыть чат</a>\n'
            f'Создана: {when}')

def lead_kb(i):
    return kb(
        [btn("💬 В работу", f"a:lead:st:{i}:work"), btn("✅ Закрыта", f"a:lead:st:{i}:done")],
        [btn("⛔ Отказ", f"a:lead:st:{i}:no"), btn("🆕 Новая", f"a:lead:st:{i}:new")],
        [btn("← Заявки", "a:leads")])

# ───────────────────────── Состояния и мастер ─────────────────────────
class W(StatesGroup):
    step = State()

class Brief(StatesGroup):
    name = State()
    business = State()
    city = State()
    task = State()

class Restore(StatesGroup):
    wait = State()

async def start_wizard(cb, state, title, steps, done, target=None):
    await state.set_state(W.step)
    await state.update_data(steps=steps, i=0, answers={}, done=done, target=target)
    await show_text(cb, f"<b>{esc(title)}</b>\n\n{steps[0][1]}", CANCEL_A)

async def wizard_answer(m, state):
    d = await state.get_data()
    steps = d.get("steps") or []
    if not steps or d.get("i", 0) >= len(steps):
        await state.clear()
        return await m.answer("Что-то пошло не так. Начните заново: /admin")
    key, _, kind = steps[d["i"]]
    t = (m.text or "").strip()
    if kind == "text":
        if not t:
            return await m.answer("Пусто. Напишите текстом.")
        val = t[:1000]
    elif kind in ("url", "url_opt"):
        if kind == "url_opt" and t == "-":
            val = ""
        elif t.startswith(("http://", "https://")):
            val = t[:1000]
        else:
            return await m.answer("Нужна ссылка вида https://… (или '-' чтобы пропустить).")
    elif kind == "photo_opt":
        if m.photo:
            val = m.photo[-1].file_id
        elif t == "-":
            val = ""
        else:
            return await m.answer("Пришлите фото или '-' чтобы пропустить.")
    else:
        val = t[:1000]
    d["answers"][key] = val
    d["i"] += 1
    if d["i"] < len(steps):
        await state.update_data(**d)
        return await m.answer(steps[d["i"]][1], reply_markup=CANCEL_A)
    await state.clear()
    await COMMIT[d["done"]](m, d["answers"], d.get("target"))

# ───────────────────────── Админ-роутер ─────────────────────────
adm = Router()
adm.message.filter(F.from_user.id == ADMIN_ID)
adm.callback_query.filter(F.from_user.id == ADMIN_ID)

@adm.message(Command("admin"))
async def admin_cmd(m: Message, state: FSMContext):
    await state.clear(); await m.answer(panel_text(), reply_markup=panel_kb())

@adm.message(Command("cancel"))
async def admin_cancel(m: Message, state: FSMContext):
    await state.clear(); await m.answer("Отменено.", reply_markup=panel_kb())

@adm.message(Command("export"))
async def export_db(m: Message):
    await m.answer_document(FSInputFile(DB_PATH), caption="Бэкап базы artem_web.db")

@adm.message(Command("restore"))
async def restore_cmd(m: Message, state: FSMContext):
    await state.set_state(Restore.wait)
    await m.answer("Пришлите файл artem_web.db документом (отмена — /cancel).")

@adm.message(Restore.wait, F.document)
async def restore_file(m: Message, state: FSMContext):
    doc = m.document
    if not (doc.file_name or "").endswith(".db"):
        return await m.answer("Нужен файл с расширением .db. Отмена — /cancel.")
    tmp = DB_PATH + ".tmp"
    await m.bot.download(doc, destination=tmp)
    try:
        c = sqlite3.connect(tmp); c.execute("SELECT key FROM settings LIMIT 1"); c.close()
    except Exception:
        os.remove(tmp)
        return await m.answer("Файл не похож на базу бота. Отмена — /cancel.")
    os.replace(tmp, DB_PATH)
    await state.clear()
    await m.answer("База восстановлена.", reply_markup=panel_kb())

@adm.message(Restore.wait)
async def restore_hint(m: Message):
    await m.answer("Пришлите .db файл именно документом (скрепка → Файл). Отмена — /cancel.")

@adm.message(W.step)
async def wiz(m: Message, state: FSMContext):
    await wizard_answer(m, state)

@adm.callback_query(F.data == "a:panel")
async def a_panel(cb: CallbackQuery, state: FSMContext):
    await state.clear(); await cb.answer(); await show_text(cb, panel_text(), panel_kb())

@adm.callback_query(F.data == "a:cancel")
async def a_cancel(cb: CallbackQuery, state: FSMContext):
    await state.clear(); await cb.answer(); await show_text(cb, panel_text(), panel_kb())

# Услуги
@adm.callback_query(F.data == "a:svc")
async def a_svc(cb: CallbackQuery):
    await cb.answer(); await show_text(cb, "<b>Услуги</b>\n\nНажмите на услугу, чтобы изменить.", services_kb())

@adm.callback_query(F.data == "a:svc:add")
async def a_svc_add(cb: CallbackQuery, state: FSMContext):
    await cb.answer()
    await start_wizard(cb, state, "Новая услуга",
        [("name", "Название услуги?", "text"), ("price", "Цена (например: от 15 000 ₽)?", "text"),
         ("descr", "Короткое описание — что входит?", "text")], "svc_add")

@adm.callback_query(F.data.regexp(r"^a:svc:\d+$"))
async def a_svc_card(cb: CallbackQuery):
    await cb.answer()
    i = int(cb.data.split(":")[2]); s = one("SELECT * FROM services WHERE id=?", (i,))
    if not s:
        return await show_text(cb, "Услуга не найдена.", services_kb())
    await show_text(cb, f'<b>{esc(s["name"])}</b>\n{esc(s["price"])}\n\n{esc(s["descr"])}',
        kb([btn("Название", f"a:svc:e:{i}:name"), btn("Цена", f"a:svc:e:{i}:price")],
           [btn("Описание", f"a:svc:e:{i}:descr")], [btn("Удалить", f"a:svc:d:{i}")],
           [btn("← Услуги", "a:svc")]))

@adm.callback_query(F.data.regexp(r"^a:svc:e:\d+:\w+$"))
async def a_svc_edit(cb: CallbackQuery, state: FSMContext):
    await cb.answer()
    parts = cb.data.split(":")                      # a:svc:e:<id>:<field> — 5 частей
    i, field = int(parts[3]), parts[4]
    if field not in ("name", "price", "descr"):
        return await show_text(cb, "Неизвестное поле.", services_kb())
    q = {"name": "Новое название?", "price": "Новая цена?", "descr": "Новое описание?"}[field]
    await start_wizard(cb, state, "Изменить услугу", [(field, q, "text")], "svc_edit", i)

@adm.callback_query(F.data.regexp(r"^a:svc:d:\d+$"))
async def a_svc_del(cb: CallbackQuery):
    await cb.answer(); i = int(cb.data.split(":")[2])
    s = one("SELECT * FROM services WHERE id=?", (i,))
    if not s:
        return await show_text(cb, "Услуга не найдена.", services_kb())
    await show_text(cb, f'Удалить услугу «{esc(s["name"])}»?',
        kb([btn("Да, удалить", f"a:svc:dk:{i}")], [btn("Нет", f"a:svc:{i}")]))

@adm.callback_query(F.data.regexp(r"^a:svc:dk:\d+$"))
async def a_svc_delok(cb: CallbackQuery):
    await cb.answer(); run("DELETE FROM services WHERE id=?", (int(cb.data.split(":")[2]),))
    await show_text(cb, "Удалено.", services_kb())

# Работы
@adm.callback_query(F.data == "a:wrk")
async def a_wrk(cb: CallbackQuery):
    await cb.answer(); await show_text(cb, "<b>Работы</b>\n\nНажмите на работу, чтобы изменить.", works_kb())

@adm.callback_query(F.data == "a:wrk:add")
async def a_wrk_add(cb: CallbackQuery, state: FSMContext):
    await cb.answer()
    await start_wizard(cb, state, "Новая работа",
        [("title", "Название работы?", "text"), ("descr", "Описание (задача, что сделано, срок)?", "text"),
         ("url", "Ссылка на сайт? ('-' если нет)", "url_opt"),
         ("photo", "Пришлите фото/скриншот ('-' если нет)", "photo_opt")], "wrk_add")

@adm.callback_query(F.data.regexp(r"^a:wrk:\d+$"))
async def a_wrk_card(cb: CallbackQuery):
    await cb.answer()
    i = int(cb.data.split(":")[2]); w = one("SELECT * FROM works WHERE id=?", (i,))
    if not w:
        return await show_text(cb, "Работа не найдена.", works_kb())
    await show_text(cb, f'<b>{esc(w["title"])}</b>\n\n{esc(w["descr"])}\n\n'
        f'Ссылка: {esc(w["url"] or "—")}\nФото: {"есть" if w["photo"] else "нет"}',
        kb([btn("Название", f"a:wrk:e:{i}:title"), btn("Описание", f"a:wrk:e:{i}:descr")],
           [btn("Ссылка", f"a:wrk:e:{i}:url"), btn("Фото", f"a:wrk:e:{i}:photo")],
           [btn("Удалить", f"a:wrk:d:{i}")], [btn("← Работы", "a:wrk")]))

@adm.callback_query(F.data.regexp(r"^a:wrk:e:\d+:\w+$"))
async def a_wrk_edit(cb: CallbackQuery, state: FSMContext):
    await cb.answer()
    parts = cb.data.split(":")                      # a:wrk:e:<id>:<field> — 5 частей
    i, field = int(parts[3]), parts[4]
    step = {"title": ("title", "Новое название?", "text"),
            "descr": ("descr", "Новое описание?", "text"),
            "url": ("url", "Новая ссылка? ('-' чтобы убрать)", "url_opt"),
            "photo": ("photo", "Пришлите новое фото ('-' чтобы убрать)", "photo_opt")}.get(field)
    if not step:
        return await show_text(cb, "Неизвестное поле.", works_kb())
    await start_wizard(cb, state, "Изменить работу", [step], "wrk_edit", i)

@adm.callback_query(F.data.regexp(r"^a:wrk:d:\d+$"))
async def a_wrk_del(cb: CallbackQuery):
    await cb.answer(); i = int(cb.data.split(":")[2])
    w = one("SELECT * FROM works WHERE id=?", (i,))
    if not w:
        return await show_text(cb, "Работа не найдена.", works_kb())
    await show_text(cb, f'Удалить работу «{esc(w["title"])}»?',
        kb([btn("Да, удалить", f"a:wrk:dk:{i}")], [btn("Нет", f"a:wrk:{i}")]))

@adm.callback_query(F.data.regexp(r"^a:wrk:dk:\d+$"))
async def a_wrk_delok(cb: CallbackQuery):
    await cb.answer(); run("DELETE FROM works WHERE id=?", (int(cb.data.split(":")[2]),))
    await show_text(cb, "Удалено.", works_kb())

# Тексты
@adm.callback_query(F.data == "a:txt")
async def a_txt(cb: CallbackQuery):
    await cb.answer(); await show_text(cb, "<b>Тексты</b>\n\nЧто изменить?", texts_kb())

@adm.callback_query(F.data.regexp(r"^a:txt:\w+$"))
async def a_txt_edit(cb: CallbackQuery, state: FSMContext):
    await cb.answer(); key = cb.data.split(":")[2]
    if key not in TEXTS:
        return await show_text(cb, "Неизвестный текст.", texts_kb())
    kind = "url" if key == "contact_url" else "text"
    await start_wizard(cb, state, TEXTS[key],
        [("text", f"Текущий текст:\n\n{esc(sget(key))}\n\nПришлите новый:", kind)], "txt_edit", key)

# Заявки
@adm.callback_query(F.data == "a:leads")
async def a_leads(cb: CallbackQuery):
    await cb.answer()
    ls = rows("SELECT * FROM leads ORDER BY id DESC LIMIT 10")
    if not ls:
        return await show_text(cb, "<b>Заявки</b>\n\nПока пусто.", kb([btn("← Панель", "a:panel")]))
    r = [[btn(clip(f'[{ST.get(l["status"], l["status"])}] {l["name"]} · {l["city"]}'), f'a:lead:{l["id"]}')] for l in ls]
    r.append([btn("← Панель", "a:panel")])
    await show_text(cb, "<b>Заявки</b> · последние 10", kb(*r))

@adm.callback_query(F.data.regexp(r"^a:lead:\d+$"))
async def a_lead(cb: CallbackQuery):
    await cb.answer(); i = int(cb.data.split(":")[2])
    l = one("SELECT * FROM leads WHERE id=?", (i,))
    if not l:
        return await show_text(cb, "Заявка не найдена.", kb([btn("← Заявки", "a:leads")]))
    await show_text(cb, lead_text(l), lead_kb(i))

@adm.callback_query(F.data.regexp(r"^a:lead:st:\d+:\w+$"))
async def a_lead_st(cb: CallbackQuery):
    _, _, _, i, st = cb.data.split(":"); i = int(i)
    if st not in ST:
        return await cb.answer("Неизвестный статус")
    run("UPDATE leads SET status=? WHERE id=?", (st, i))
    await cb.answer("Статус обновлён")
    l = one("SELECT * FROM leads WHERE id=?", (i,))
    await show_text(cb, lead_text(l), lead_kb(i))

# Статистика и тумблер
@adm.callback_query(F.data == "a:stats")
async def a_stats(cb: CallbackQuery):
    await cb.answer(); await show_text(cb, panel_text(), kb([btn("← Панель", "a:panel")]))

@adm.callback_query(F.data == "a:toggle")
async def a_toggle(cb: CallbackQuery):
    sset("brief_enabled", "0" if brief_on() else "1")
    await cb.answer("Приём заявок: " + ("вкл" if brief_on() else "выкл"))
    await show_text(cb, panel_text(), panel_kb())

# Коммиты мастера
async def c_svc_add(m, a, t):
    run("INSERT INTO services(name,price,descr) VALUES(?,?,?)", (a["name"], a["price"], a["descr"]))
    await m.answer("Услуга добавлена.", reply_markup=services_kb())

async def c_svc_edit(m, a, t):
    for k, v in a.items():
        run(f"UPDATE services SET {k}=? WHERE id=?", (v, t))
    await m.answer("Сохранено.", reply_markup=services_kb())

async def c_wrk_add(m, a, t):
    run("INSERT INTO works(title,descr,url,photo) VALUES(?,?,?,?)",
        (a["title"], a["descr"], a["url"], a["photo"]))
    await m.answer("Работа добавлена.", reply_markup=works_kb())

async def c_wrk_edit(m, a, t):
    for k, v in a.items():
        run(f"UPDATE works SET {k}=? WHERE id=?", (v, t))
    await m.answer("Сохранено.", reply_markup=works_kb())

async def c_txt_edit(m, a, t):
    sset(t, a["text"]); await m.answer("Сохранено.", reply_markup=texts_kb())

COMMIT = {"svc_add": c_svc_add, "svc_edit": c_svc_edit, "wrk_add": c_wrk_add,
          "wrk_edit": c_wrk_edit, "txt_edit": c_txt_edit}

# ───────────────────────── Публичный роутер ─────────────────────────
pub = Router()

@pub.message(CommandStart())
async def start(m: Message, state: FSMContext):
    await state.clear()
    run("INSERT OR IGNORE INTO users(user_id,first_seen) VALUES(?,?)", (m.from_user.id, int(time.time())))
    await m.answer(block(sget("welcome")), reply_markup=public_menu())

@pub.message(Command("id"))
async def my_id(m: Message):
    await m.answer(f"Ваш ID: <code>{m.from_user.id}</code>")

@pub.message(Command("cancel"))
async def cancel(m: Message, state: FSMContext):
    await state.clear(); await m.answer("Отменено.", reply_markup=public_menu())

@pub.callback_query(F.data == "p:menu")
async def p_menu(cb: CallbackQuery, state: FSMContext):
    await state.clear(); await cb.answer()
    await show_text(cb, block(sget("welcome")), public_menu())

@pub.callback_query(F.data == "p:prices")
async def p_prices(cb: CallbackQuery, state: FSMContext):
    await state.clear(); await cb.answer()
    sv = rows("SELECT * FROM services ORDER BY id")
    parts, total = [], 0
    for s in sv:
        b = (f'<b>{esc(clip(s["name"], 120))}</b> — {esc(clip(s["price"], 60))}\n'
             f'{esc(clip(s["descr"], 500))}')
        if total + len(b) > 3400:
            parts.append("…остальное — в личном чате")
            break
        parts.append(b); total += len(b) + 2
    body = "\n\n".join(parts) or "Услуги скоро будут добавлены."
    await show_text(cb, "<b>Услуги и цены</b>\n\n" + body, BACK_BRIEF if brief_on() else BACK_MENU)

@pub.callback_query(F.data.startswith("p:works"))
async def p_works(cb: CallbackQuery, state: FSMContext):
    await state.clear(); await cb.answer()
    parts = cb.data.split(":")
    page = int(parts[2]) if len(parts) > 2 else 0
    ws = rows("SELECT * FROM works ORDER BY id DESC")
    if not ws:
        return await show_text(cb, "<b>Примеры работ</b>\n\nГотовлю демо-концепты для детейлинга "
            "и автосервисов. Напишите мне — пришлю свежие макеты лично.", BACK_MENU)
    per = 6; pages = (len(ws) + per - 1) // per; page = max(0, min(page, pages - 1))
    chunk = ws[page * per:(page + 1) * per]
    r = [[btn(clip(w["title"], 48), f"p:work:{w['id']}")] for w in chunk]
    nav = []
    if page > 0: nav.append(btn("←", f"p:works:{page-1}"))
    if page < pages - 1: nav.append(btn("→", f"p:works:{page+1}"))
    if nav: r.append(nav)
    r.append([btn("← В меню", "p:menu")])
    await show_text(cb, f"<b>Примеры работ</b> · стр. {page+1}/{pages}", kb(*r))

@pub.callback_query(F.data.regexp(r"^p:work:\d+$"))
async def p_work(cb: CallbackQuery, state: FSMContext):
    await state.clear(); await cb.answer()
    w = one("SELECT * FROM works WHERE id=?", (int(cb.data.split(":")[2]),))
    if not w:
        return await show_text(cb, "Работа не найдена.", BACK_MENU)
    r = []
    if w["url"]: r.append([btn("Открыть сайт", url=w["url"])])
    r.append([btn("← К работам", "p:works:0")])
    text = f'<b>{esc(w["title"])}</b>\n\n{esc(w["descr"])}'
    if w["photo"]:
        try:
            await cb.message.delete()
        except TelegramBadRequest:
            pass
        await cb.message.answer_photo(w["photo"], caption=text, reply_markup=kb(*r))
    else:
        await show_text(cb, text, kb(*r))

@pub.callback_query(F.data == "p:process")
async def p_process(cb: CallbackQuery, state: FSMContext):
    await state.clear(); await cb.answer()
    await show_text(cb, block(sget("process")), BACK_BRIEF if brief_on() else BACK_MENU)

@pub.callback_query(F.data == "p:brief")
async def p_brief(cb: CallbackQuery, state: FSMContext):
    await cb.answer()
    if not brief_on():
        return await show_text(cb, "Приём заявок временно закрыт.", BACK_MENU)
    await state.set_state(Brief.name)
    await show_text(cb, "<b>Заявка</b>\n\nЧетыре коротких вопроса. Отмена — /cancel.\n\n1/4 · Как вас зовут?", CANCEL_P)

@pub.callback_query(F.data == "p:cancel")
async def p_cancel(cb: CallbackQuery, state: FSMContext):
    await state.clear(); await cb.answer()
    await show_text(cb, "Заявка отменена.", public_menu())

BQ = ["2/4 · Чем занимается бизнес? (ниша, название)", "3/4 · Город?", "4/4 · Что нужно сделать? (пара предложений)"]

async def need_text(m):
    if not m.text:
        await m.answer("Пожалуйста, ответьте текстом.")
        return False
    return True

@pub.message(Brief.name)
async def b1(m: Message, state: FSMContext):
    if not await need_text(m): return
    await state.update_data(name=m.text.strip()[:100]); await state.set_state(Brief.business)
    await m.answer(BQ[0], reply_markup=CANCEL_P)

@pub.message(Brief.business)
async def b2(m: Message, state: FSMContext):
    if not await need_text(m): return
    await state.update_data(business=m.text.strip()[:200]); await state.set_state(Brief.city)
    await m.answer(BQ[1], reply_markup=CANCEL_P)

@pub.message(Brief.city)
async def b3(m: Message, state: FSMContext):
    if not await need_text(m): return
    await state.update_data(city=m.text.strip()[:100]); await state.set_state(Brief.task)
    await m.answer(BQ[2], reply_markup=CANCEL_P)

@pub.message(Brief.task)
async def b4(m: Message, state: FSMContext):
    if not await need_text(m): return
    d = await state.update_data(task=m.text.strip()[:1000]); await state.clear()
    u = m.from_user
    i = run("INSERT INTO leads(user_id,username,name,business,city,task,created) VALUES(?,?,?,?,?,?,?)",
            (u.id, u.username, d["name"], d["business"], d["city"], d["task"], int(time.time())))
    await m.answer("<b>Готово.</b>\n\nЗаявка у меня. Отвечу в течение пары часов в личном чате.",
                   reply_markup=public_menu())
    if ADMIN_ID:
        l = one("SELECT * FROM leads WHERE id=?", (i,))
        await m.bot.send_message(ADMIN_ID, lead_text(l), reply_markup=lead_kb(i))

@pub.message()
async def fallback(m: Message):
    await m.answer("Я бот-визитка, работаю через меню.", reply_markup=public_menu())

@pub.callback_query()
async def dead_cb(cb: CallbackQuery):
    await cb.answer()

# ───────────────────────── Запуск ─────────────────────────
async def main():
    init_db(); seed()
    bot = Bot(BOT_TOKEN, default=DefaultBotProperties(parse_mode=ParseMode.HTML, link_preview_is_disabled=True))
    dp = Dispatcher(storage=MemoryStorage())
    dp.include_router(adm); dp.include_router(pub)
    await bot.set_my_commands([BotCommand(command="start", description="Открыть меню"),
                               BotCommand(command="cancel", description="Отменить")])
    if ADMIN_ID:
        await bot.set_my_commands([BotCommand(command="start", description="Открыть меню"),
                                   BotCommand(command="admin", description="Панель управления"),
                                   BotCommand(command="export", description="Скачать бэкап базы"),
                                   BotCommand(command="restore", description="Восстановить базу"),
                                   BotCommand(command="cancel", description="Отменить"),
                                   BotCommand(command="id", description="Мой ID")],
                                  scope=BotCommandScopeChat(chat_id=ADMIN_ID))
    await bot.delete_webhook(drop_pending_updates=True)
    await dp.start_polling(bot)

if __name__ == "__main__":
    if not BOT_TOKEN:
        raise SystemExit("Укажите BOT_TOKEN: переменная окружения или config.json рядом с bot.py.")
    if not ADMIN_ID:
        print("Внимание: ADMIN_ID не задан — панель управления недоступна.")
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass