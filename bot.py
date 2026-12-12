"""
Artem | Web — витрина + панель управления.
Хостинг: Bothost, long polling. Точка входа: bot.py
Зависимости: requirements.txt · Конфиг: переменные окружения или .env
База: artem_web.db (создаётся сама; бэкап = копия этого файла)
"""
import asyncio, html, logging, os, sqlite3, time

from aiogram import Bot, Dispatcher, F, Router
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters import Command, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import (BotCommand, BotCommandScopeChat, CallbackQuery,
                           InlineKeyboardButton, InlineKeyboardMarkup, Message)


def load_env(path=".env"):
    """Читает .env рядом с bot.py (KEY=VALUE). Переменные панели имеют приоритет."""
    if not os.path.exists(path):
        return
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


load_env()
logging.basicConfig(level=logging.INFO,
                    format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("artem-web")

BOT_TOKEN = os.getenv("BOT_TOKEN", "9094355661:AAEes7MquGgVdZC7nXHKWY-lSEW2Afo8LS4").strip()
ADMIN_ID = int(os.getenv("ADMIN_ID", "8789527273").strip() or "0")
DB_PATH = os.getenv("DB_PATH", "artem_web.db").strip() or "artem_web.db"

# ───────────────────────── База данных ─────────────────────────
def rows(sql, args=()):
    con = sqlite3.connect(DB_PATH); con.row_factory = sqlite3.Row
    try: return con.execute(sql, args).fetchall()
    finally: con.close()

def one(sql, args=()):
    r = rows(sql, args); return r[0] if r else None

def run(sql, args=()):
    con = sqlite3.connect(DB_PATH)
    try:
        cur = con.execute(sql, args); con.commit(); return cur.lastrowid
    finally: con.close()

def init_db():
    con = sqlite3.connect(DB_PATH)
    con.executescript("""
    CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT);
    CREATE TABLE IF NOT EXISTS services(id INTEGER PRIMARY KEY, name TEXT, price TEXT, descr TEXT);
    CREATE TABLE IF NOT EXISTS works(id INTEGER PRIMARY KEY, title TEXT, descr TEXT, url TEXT, photo TEXT);
    CREATE TABLE IF NOT EXISTS leads(id INTEGER PRIMARY KEY, user_id INTEGER, username TEXT,
        name TEXT, business TEXT, city TEXT, task TEXT, status TEXT DEFAULT 'new', created INTEGER);
    CREATE TABLE IF NOT EXISTS users(user_id INTEGER PRIMARY KEY, first_seen INTEGER);
    """); con.commit(); con.close()

def sget(k, d=""):
    r = one("SELECT value FROM settings WHERE key=?", (k,)); return r["value"] if r else d

def sset(k, v):
    run("INSERT INTO settings(key,value) VALUES(?,?) "
        "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (k, v))

def seed():
    if not sget("welcome"):
        sset("welcome", "Artem | Web\nСайты для малого бизнеса под ключ.\n\n"
             "Я Артём, веб-разработчик. Делаю сайты, которые приводят клиентов "
             "из Яндекс Карт и поиска: визитки, лендинги, каталоги услуг.\n\nВыберите раздел.")
        sset("process", "Как я работаю\n\n1. Бриф — 10–15 минут переписки о бизнесе.\n"
             "2. Прототип — структура страниц, согласуем.\n"
             "3. Дизайн и разработка — 5–10 дней.\n"
             "4. Запуск — домен, хостинг, проверка форм.\n\n"
             "Предоплата 50%, остаток — после запуска.\nДве недели правок бесплатно.")
        sset("contact_url", "https://t.me/artem_build")
        sset("brief_enabled", "1")
    if not one("SELECT COUNT(*) c FROM services")["c"]:
        for n, p, d in [("Сайт-визитка", "от 15 000 ₽", "Одностраничный сайт: услуги, фото, контакты, форма заявки."),
                        ("Лендинг с квизом", "от 25 000 ₽", "Продающая страница с расчётом стоимости и захватом заявок."),
                        ("Каталог услуг", "от 40 000 ₽", "Многостраничный сайт с услугами, ценами и примерами работ.")]:
            run("INSERT INTO services(name,price,descr) VALUES(?,?,?)", (n, p, d))

def esc(s): return html.escape(str(s or ""))

def block(text):
    """Первая строка — жирный заголовок, остальное как есть."""
    lines = str(text).split("\n")
    out = f"<b>{esc(lines[0])}</b>"
    if len(lines) > 1: out += "\n" + esc("\n".join(lines[1:]))
    return out

# ───────────────────────── Клавиатуры ─────────────────────────
def btn(t, d=None, url=None):
    return InlineKeyboardButton(text=t, callback_data=d, url=url)

def kb(*rows_): return InlineKeyboardMarkup(inline_keyboard=list(rows_))

def brief_on(): return sget("brief_enabled", "1") == "1"

def public_menu():
    r = [[btn("Услуги и цены", "p:prices")], [btn("Примеры работ", "p:works:0")],
         [btn("Как я работаю", "p:process")]]
    if brief_on(): r.append([btn("Оставить заявку", "p:brief")])
    r.append([btn("Связаться со мной", url=sget("contact_url"))])
    return kb(*r)

BACK_MENU = kb([btn("← В меню", "p:menu")])
BACK_BRIEF = kb([btn("Оставить заявку", "p:brief")], [btn("← В меню", "p:menu")])
CANCEL_P = kb([btn("Отмена", "p:cancel")])
CANCEL_A = kb([btn("Отмена", "a:cancel")])

def panel_kb():
    return kb([btn("Услуги", "a:svc")], [btn("Работы", "a:wrk")],
              [btn("Тексты", "a:txt")], [btn("Заявки", "a:leads")],
              [btn("Статистика", "a:stats")],
              [btn("Приём заявок: " + ("вкл" if brief_on() else "выкл"), "a:toggle")],
              [btn("← В меню", "p:menu")])

def services_kb():
    r = [[btn(f'{s["name"]} — {s["price"]}'[:60], f'a:svc:{s["id"]}')]
         for s in rows("SELECT * FROM services ORDER BY id")]
    r += [[btn("Добавить услугу", "a:svc:add")], [btn("← Панель", "a:panel")]]
    return kb(*r)

def works_kb():
    r = [[btn(w["title"][:40], f'a:wrk:{w["id"]}')]
         for w in rows("SELECT * FROM works ORDER BY id")]
    r += [[btn("Добавить работу", "a:wrk:add")], [btn("← Панель", "a:panel")]]
    return kb(*r)

TEXTS = {"welcome": "Приветствие", "process": "Как я работаю", "contact_url": "Ссылка контакта"}
def texts_kb():
    r = [[btn(v, f"a:txt:{k}")] for k, v in TEXTS.items()]
    r.append([btn("← Панель", "a:panel")]); return kb(*r)

ST = {"new": "новая", "work": "в работе", "done": "готово", "reject": "отклонена"}
def lead_kb(i):
    return kb([btn("В работу", f"a:lead:st:{i}:work"), btn("Готово", f"a:lead:st:{i}:done")],
              [btn("Отклонить", f"a:lead:st:{i}:reject"), btn("← Заявки", "a:leads")])

def lead_text(l):
    when = time.strftime("%d.%m.%Y %H:%M", time.localtime(l["created"]))
    return (f'<b>Заявка #{l["id"]}</b> · {ST.get(l["status"], l["status"])} · {when}\n\n'
            f'Имя: {esc(l["name"])}\nБизнес: {esc(l["business"])}\n'
            f'Город: {esc(l["city"])}\nЗадача: {esc(l["task"])}\n\n'
            f'Клиент: <a href="tg://user?id={l["user_id"]}">{esc(l["name"])}</a>'
            f' · @{esc(l["username"] or "—")} · id <code>{l["user_id"]}</code>')

def panel_text():
    c = lambda t: one(f"SELECT COUNT(*) c FROM {t}")["c"]
    new = one("SELECT COUNT(*) c FROM leads WHERE status='new'")["c"]
    return (f"<b>Панель управления</b>\n\nУслуги: {c('services')} · Работы: {c('works')}\n"
            f"Заявки: {c('leads')} (новых: {new}) · Пользователи: {c('users')}")

# ───────────────────────── Универсальный мастер форм ─────────────────────────
class W(StatesGroup): step = State()
class Brief(StatesGroup):
    name = State(); business = State(); city = State(); task = State()

async def safe_edit(cb, text, markup):
    try: await cb.message.edit_text(text, reply_markup=markup)
    except TelegramBadRequest: pass

async def show_text(cb, text, markup):
    """Надёжный показ текста: если текущее сообщение — фото, заменяем его."""
    if getattr(cb.message, "photo", None):
        try: await cb.message.delete()
        except TelegramBadRequest: pass
        await cb.message.answer(text, reply_markup=markup)
    else:
        await safe_edit(cb, text, markup)

async def start_wizard(cb, state, title, steps, done, target=None):
    await state.set_state(W.step)
    await state.update_data(title=title, steps=steps, i=0, answers={}, done=done, target=target)
    await show_text(cb, f"<b>{esc(title)}</b>\n\n{steps[0][1]}", CANCEL_A)

async def wizard_answer(m: Message, state: FSMContext):
    d = await state.get_data()
    key, question, kind = d["steps"][d["i"]]
    val = None
    if kind in ("text", "url", "url_opt"):
        t = (m.text or "").strip()
        if kind == "url_opt" and t == "-": val = ""
        elif kind in ("url", "url_opt") and not t.startswith(("http://", "https://")):
            return await m.answer("Нужна ссылка вида https://… (или '-' чтобы пропустить).")
        elif not t: return await m.answer("Пусто. Напишите текстом.")
        else: val = t[:1000]
    elif kind == "photo_opt":
        if m.photo: val = m.photo[-1].file_id
        elif (m.text or "").strip() == "-": val = ""
        else: return await m.answer("Пришлите фото или '-' чтобы пропустить.")
    d["answers"][key] = val
    d["i"] += 1
    if d["i"] < len(d["steps"]):
        await state.update_data(**d)
        return await m.answer(d["steps"][d["i"]][1], reply_markup=CANCEL_A)
    await state.clear()
    await COMMIT[d["done"]](m, d["answers"], d.get("target"))

# ───────────────────────── Админ-роутер ─────────────────────────
adm = Router()
adm.message.filter(F.from_user.id == ADMIN_ID)
adm.callback_query.filter(F.from_user.id == ADMIN_ID)

@adm.message(Command("admin"))
async def admin_cmd(m: Message, state: FSMContext):
    await state.clear(); await m.answer(panel_text(), reply_markup=panel_kb())

# Команды во время заполнения форм — чтобы /cancel, /start, /id не «съедались» мастером
@adm.message(Command("start", "cancel", "id"))
async def adm_cmds(m: Message, state: FSMContext):
    await state.clear()
    cmd = m.text.split()[0].split("@")[0].lower()
    if cmd == "/id":
        return await m.answer(f"Ваш ID: <code>{m.from_user.id}</code>")
    if cmd == "/start":
        return await m.answer(block(sget("welcome")), reply_markup=public_menu())
    await m.answer("Отменено.", reply_markup=panel_kb())

@adm.message(W.step)
async def wiz(m: Message, state: FSMContext): await wizard_answer(m, state)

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
    if not s: return await show_text(cb, "Услуга не найдена.", services_kb())
    await show_text(cb, f'<b>{esc(s["name"])}</b>\n{esc(s["price"])}\n\n{esc(s["descr"])}',
        kb([btn("Название", f"a:svc:e:{i}:name"), btn("Цена", f"a:svc:e:{i}:price")],
           [btn("Описание", f"a:svc:e:{i}:descr")], [btn("Удалить", f"a:svc:d:{i}")],
           [btn("← Услуги", "a:svc")]))

@adm.callback_query(F.data.regexp(r"^a:svc:e:\d+:\w+$"))
async def a_svc_edit(cb: CallbackQuery, state: FSMContext):
    await cb.answer()
    _, _, i, field = cb.data.split(":"); i = int(i)
    q = {"name": "Новое название?", "price": "Новая цена?", "descr": "Новое описание?"}[field]
    await start_wizard(cb, state, "Изменить услугу", [(field, q, "text")], "svc_edit", i)

@adm.callback_query(F.data.regexp(r"^a:svc:d:\d+$"))
async def a_svc_del(cb: CallbackQuery):
    await cb.answer(); i = int(cb.data.split(":")[2])
    s = one("SELECT * FROM services WHERE id=?", (i,))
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
    if not w: return await show_text(cb, "Работа не найдена.", works_kb())
    await show_text(cb, f'<b>{esc(w["title"])}</b>\n\n{esc(w["descr"])}\n\n'
        f'Ссылка: {esc(w["url"] or "—")}\nФото: {"есть" if w["photo"] else "нет"}',
        kb([btn("Название", f"a:wrk:e:{i}:title"), btn("Описание", f"a:wrk:e:{i}:descr")],
           [btn("Ссылка", f"a:wrk:e:{i}:url"), btn("Фото", f"a:wrk:e:{i}:photo")],
           [btn("Удалить", f"a:wrk:d:{i}")], [btn("← Работы", "a:wrk")]))

@adm.callback_query(F.data.regexp(r"^a:wrk:e:\d+:\w+$"))
async def a_wrk_edit(cb: CallbackQuery, state: FSMContext):
    await cb.answer()
    _, _, i, field = cb.data.split(":"); i = int(i)
    step = {"title": ("title", "Новое название?", "text"),
            "descr": ("descr", "Новое описание?", "text"),
            "url": ("url", "Новая ссылка? ('-' чтобы убрать)", "url_opt"),
            "photo": ("photo", "Пришлите новое фото ('-' чтобы убрать)", "photo_opt")}[field]
    await start_wizard(cb, state, "Изменить работу", [step], "wrk_edit", i)

@adm.callback_query(F.data.regexp(r"^a:wrk:d:\d+$"))
async def a_wrk_del(cb: CallbackQuery):
    await cb.answer(); i = int(cb.data.split(":")[2])
    w = one("SELECT * FROM works WHERE id=?", (i,))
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
    kind = "url" if key == "contact_url" else "text"
    await start_wizard(cb, state, TEXTS[key],
        [("text", f"Текущий текст:\n\n{sget(key)}\n\nПришлите новый:", kind)], "txt_edit", key)

# Заявки
@adm.callback_query(F.data == "a:leads")
async def a_leads(cb: CallbackQuery):
    await cb.answer()
    ls = rows("SELECT * FROM leads ORDER BY id DESC LIMIT 10")
    if not ls: return await show_text(cb, "<b>Заявки</b>\n\nПока пусто.", kb([btn("← Панель", "a:panel")]))
    r = [[btn(f'[{ST[l["status"]]}] {l["name"]} · {l["city"]}'[:60], f'a:lead:{l["id"]}')] for l in ls]
    r.append([btn("← Панель", "a:panel")])
    await show_text(cb, "<b>Заявки</b> · последние 10", kb(*r))

@adm.callback_query(F.data.regexp(r"^a:lead:\d+$"))
async def a_lead(cb: CallbackQuery):
    await cb.answer(); i = int(cb.data.split(":")[2])
    l = one("SELECT * FROM leads WHERE id=?", (i,))
    if not l: return await show_text(cb, "Заявка не найдена.", kb([btn("← Заявки", "a:leads")]))
    await show_text(cb, lead_text(l), lead_kb(i))

@adm.callback_query(F.data.regexp(r"^a:lead:st:\d+:\w+$"))
async def a_lead_st(cb: CallbackQuery):
    _, _, _, i, st = cb.data.split(":"); i = int(i)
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
    for k, v in a.items(): run(f"UPDATE services SET {k}=? WHERE id=?", (v, t))
    await m.answer("Сохранено.", reply_markup=services_kb())

async def c_wrk_add(m, a, t):
    run("INSERT INTO works(title,descr,url,photo) VALUES(?,?,?,?)",
        (a["title"], a["descr"], a["url"], a["photo"]))
    await m.answer("Работа добавлена.", reply_markup=works_kb())

async def c_wrk_edit(m, a, t):
    for k, v in a.items(): run(f"UPDATE works SET {k}=? WHERE id=?", (v, t))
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
async def my_id(m: Message): await m.answer(f"Ваш ID: <code>{m.from_user.id}</code>")

@pub.message(Command("cancel"))
async def cancel(m: Message, state: FSMContext):
    await state.clear(); await m.answer("Отменено.", reply_markup=public_menu())

@pub.callback_query(F.data == "p:menu")
async def p_menu(cb: CallbackQuery, state: FSMContext):
    await state.clear(); await cb.answer()
    await show_text(cb, block(sget("welcome")), public_menu())

@pub.callback_query(F.data == "p:prices")
async def p_prices(cb: CallbackQuery):
    await cb.answer()
    sv = rows("SELECT * FROM services ORDER BY id")
    body = "\n\n".join(f'<b>{esc(s["name"])}</b> — {esc(s["price"])}\n{esc(s["descr"])}' for s in sv) \
           or "Услуги скоро будут добавлены."
    await show_text(cb, "<b>Услуги и цены</b>\n\n" + body, BACK_BRIEF if brief_on() else BACK_MENU)

@pub.callback_query(F.data.startswith("p:works"))
async def p_works(cb: CallbackQuery):
    await cb.answer()
    parts = cb.data.split(":")
    page = int(parts[2])
