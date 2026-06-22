# -*- coding: utf-8 -*-
"""
Telegram-бот для продажи аватарок, баннеров и логотипов.
Библиотека: python-telegram-bot (v20+, async).
Хостинг: Railway.

Скрытая админ-команда: /admin (не выводится в списке команд бота,
запрашивает секретный код из переменной окружения ADMIN_SECRET).
"""

import json
import logging
import os
from pathlib import Path

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.constants import ParseMode
from telegram.ext import (
    Application,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)

# --------------------------------------------------------------------------- #
#                               НАСТРОЙКИ / ENV                               #
# --------------------------------------------------------------------------- #

BOT_TOKEN = os.environ["BOT_TOKEN"]                      # токен от @BotFather
ADMIN_SECRET = os.environ.get("ADMIN_SECRET", "67524267")  # секретный код входа
ADMIN_CHAT_ID = int(os.environ["ADMIN_CHAT_ID"])          # твой telegram chat_id (числом)

CARD_NUMBER = os.environ.get("CARD_NUMBER", "+79103552521")
CARD_BANK = os.environ.get("CARD_BANK", "Сбербанк")

DATA_FILE = Path(__file__).parent / "orders.json"

logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    level=logging.INFO,
)
log = logging.getLogger(__name__)

# Цены: prepay — предоплата (для проверки добросовестности),
# total — полная стоимость, remain = total - prepay списывается после "Хорошо".
PRICES = {
    "avatar": {"title": "Аватарку", "title_acc": "аватарку", "emoji": "🖼", "prepay": 30, "total": 120},
    "banner": {"title": "Баннер", "title_acc": "баннер", "emoji": "🎨", "prepay": 30, "total": 80},
    "logo":   {"title": "Логотип", "title_acc": "логотип", "emoji": "✨", "prepay": 30, "total": 120},
}

# --------------------------------------------------------------------------- #
#                         ХРАНИЛИЩЕ ЗАКАЗОВ (JSON-файл)                      #
# --------------------------------------------------------------------------- #

def load_orders() -> dict:
    if DATA_FILE.exists():
        try:
            return json.loads(DATA_FILE.read_text(encoding="utf-8"))
        except Exception:
            log.exception("Не удалось прочитать orders.json")
    return {"next_id": 1, "orders": {}}


def save_orders(db: dict) -> None:
    DATA_FILE.write_text(json.dumps(db, ensure_ascii=False, indent=2), encoding="utf-8")


DB = load_orders()


def new_order(user_id: int, username: str, product: str, content_type: str, content) -> int:
    order_id = DB["next_id"]
    DB["next_id"] += 1
    DB["orders"][str(order_id)] = {
        "id": order_id,
        "user_id": user_id,
        "username": username or "без username",
        "product": product,
        "status": "waiting_prepay",   # ждём скрин предоплаты
        "content_type": content_type,  # "photo" / "text"
        "content": content,            # file_id или текст
        "revisions": [],
    }
    save_orders(DB)
    return order_id


def get_order(order_id) -> dict:
    return DB["orders"].get(str(order_id))


def update_order(order_id, **fields):
    DB["orders"][str(order_id)].update(fields)
    save_orders(DB)


def orders_list(filter_status=None):
    items = list(DB["orders"].values())
    if filter_status:
        items = [o for o in items if o["status"] in filter_status]
    return sorted(items, key=lambda o: o["id"], reverse=True)


# --------------------------------------------------------------------------- #
#                              КЛИЕНТСКИЕ КНОПКИ                             #
# --------------------------------------------------------------------------- #

def main_menu_kb():
    rows = [
        [InlineKeyboardButton(f"{p['emoji']} Купить {p['title_acc']} (от {p['total']} ₽)", callback_data=f"buy_{key}")]
        for key, p in PRICES.items()
    ]
    rows.append([InlineKeyboardButton("ℹ️ Цены и условия", callback_data="prices")])
    return InlineKeyboardMarkup(rows)


def choose_content_kb(product):
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("📷 Дать свой пример (фото)", callback_data=f"give_photo_{product}")],
        [InlineKeyboardButton("📝 Описать словами", callback_data=f"give_text_{product}")],
        [InlineKeyboardButton("🔙 Назад", callback_data="back_main")],
    ])


def feedback_kb(order_id):
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("✅ Хорошо, беру", callback_data=f"good_{order_id}")],
        [InlineKeyboardButton("✏️ Доработать", callback_data=f"revise_{order_id}")],
    ])


def back_main_kb():
    return InlineKeyboardMarkup([[InlineKeyboardButton("🔙 В меню", callback_data="back_main")]])


# --------------------------------------------------------------------------- #
#                                АДМИН-КНОПКИ                                #
# --------------------------------------------------------------------------- #

def admin_menu_kb():
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("📋 Все заказы", callback_data="adm_list_all")],
        [InlineKeyboardButton("⏳ Требуют действия", callback_data="adm_list_pending")],
        [InlineKeyboardButton("🚪 Выйти из админки", callback_data="adm_logout")],
    ])


def admin_order_kb(order):
    rows = []
    status = order["status"]
    oid = order["id"]
    if status == "waiting_prepay_review":
        rows.append([InlineKeyboardButton("✅ Подтвердить предоплату", callback_data=f"adm_confirm_prepay_{oid}")])
        rows.append([InlineKeyboardButton("❌ Отклонить скрин", callback_data=f"adm_reject_prepay_{oid}")])
    if status in ("in_progress", "revision_requested"):
        rows.append([InlineKeyboardButton("🖼 Отправить вариант работы", callback_data=f"adm_sendwork_{oid}")])
    if status == "waiting_final_review":
        rows.append([InlineKeyboardButton("✅ Подтвердить финал. оплату", callback_data=f"adm_confirm_final_{oid}")])
        rows.append([InlineKeyboardButton("❌ Отклонить скрин", callback_data=f"adm_reject_final_{oid}")])
    rows.append([InlineKeyboardButton("💬 Написать пользователю", callback_data=f"adm_msg_{oid}")])
    rows.append([InlineKeyboardButton("🔙 К списку заказов", callback_data="adm_list_all")])
    return InlineKeyboardMarkup(rows)


STATUS_LABEL = {
    "waiting_prepay": "⏳ ждём скрин предоплаты",
    "waiting_prepay_review": "🔎 скрин предоплаты на проверке",
    "in_progress": "🛠 в работе",
    "waiting_feedback": "👀 ждём реакции клиента",
    "revision_requested": "✏️ запрошена доработка",
    "waiting_final_payment": "💳 ждём финальную оплату",
    "waiting_final_review": "🔎 финальный скрин на проверке",
    "completed": "✅ завершён",
}


def order_caption(order):
    p = PRICES[order["product"]]
    return (
        f"Заказ #{order['id']} {p['emoji']} {p['title']}\n"
        f"Клиент: @{order['username']} (id {order['user_id']})\n"
        f"Статус: {STATUS_LABEL.get(order['status'], order['status'])}"
    )


# --------------------------------------------------------------------------- #
#                                  /start                                    #
# --------------------------------------------------------------------------- #

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    context.user_data.clear()
    text = (
        "👋 Привет! Здесь можно заказать стильную <b>аватарку</b>, <b>баннер</b> "
        "или <b>логотип</b>.\n\n"
        "Выбирай, что хочешь заказать 👇"
    )
    await update.message.reply_text(text, reply_markup=main_menu_kb(), parse_mode=ParseMode.HTML)


async def prices_text():
    lines = ["💰 <b>Цены и условия:</b>\n"]
    for p in PRICES.values():
        lines.append(f"{p['emoji']} {p['title']} — от {p['total']} ₽ (предоплата {p['prepay']} ₽)")
    lines.append(
        "\nПредоплата нужна, чтобы подтвердить, что заказ настоящий 🙂\n"
        "Остаток оплачивается после того, как вам понравится результат."
    )
    return "\n".join(lines)


# --------------------------------------------------------------------------- #
#                          СКРЫТАЯ КОМАНДА /admin                           #
# --------------------------------------------------------------------------- #

async def admin_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    context.user_data["awaiting"] = "admin_code"
    await update.message.reply_text("🔐 Введите секретный код доступа:")


async def admin_panel(update_or_query, context):
    text = "🛠 <b>Админ-панель</b>\nВыберите действие:"
    if hasattr(update_or_query, "message") and update_or_query.message:
        await update_or_query.message.reply_text(text, reply_markup=admin_menu_kb(), parse_mode=ParseMode.HTML)
    else:
        await update_or_query.edit_message_text(text, reply_markup=admin_menu_kb(), parse_mode=ParseMode.HTML)


# --------------------------------------------------------------------------- #
#                         ОБРАБОТКА ТЕКСТОВЫХ СООБЩЕНИЙ                      #
# --------------------------------------------------------------------------- #

async def text_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    awaiting = context.user_data.get("awaiting")
    user = update.effective_user
    msg = update.message

    # --- ввод секретного админ-кода ---
    if awaiting == "admin_code":
        context.user_data["awaiting"] = None
        if msg.text.strip() == ADMIN_SECRET:
            context.user_data["is_admin"] = True
            await msg.reply_text("✅ Доступ разрешён.")
            await admin_panel(update, context)
        else:
            await msg.reply_text("❌ Неверный код.")
        return

    # --- клиент описывает словами, что хочет ---
    if awaiting and awaiting.startswith("give_text_"):
        product = awaiting.replace("give_text_", "")
        order_id = new_order(user.id, user.username, product, "text", msg.text)
        context.user_data["awaiting"] = None
        await send_prepay_request(update, context, order_id)
        await notify_admin_new_order(context, order_id)
        return

    # --- клиент пишет, что нужно доработать ---
    if awaiting and awaiting.startswith("revise_text_"):
        order_id = int(awaiting.replace("revise_text_", ""))
        order = get_order(order_id)
        order["revisions"].append(msg.text)
        update_order(order_id, status="revision_requested", revisions=order["revisions"])
        context.user_data["awaiting"] = None
        await msg.reply_text("✏️ Передал мастеру замечания, скоро пришлю новый вариант!", reply_markup=back_main_kb())
        p = PRICES[order["product"]]
        await context.bot.send_message(
            ADMIN_CHAT_ID,
            f"✏️ Клиент @{order['username']} попросил доработать заказ #{order_id} "
            f"({p['title']}):\n\n«{msg.text}»",
            reply_markup=admin_order_kb(order),
        )
        return

    # --- АДМИН: свободное сообщение клиенту ---
    if awaiting and awaiting.startswith("adm_msg_") and context.user_data.get("is_admin"):
        order_id = int(awaiting.replace("adm_msg_", ""))
        order = get_order(order_id)
        context.user_data["awaiting"] = None
        await context.bot.send_message(
            order["user_id"],
            f"💬 Сообщение от мастера по заказу #{order_id}:\n\n{msg.text}",
        )
        await msg.reply_text("✅ Отправлено клиенту.", reply_markup=admin_menu_kb())
        return

    # ничего не ждём — подскажем меню
    await msg.reply_text("Нажмите /start, чтобы открыть меню 🙂")


# --------------------------------------------------------------------------- #
#                          ОБРАБОТКА ФОТО (скрины/примеры)                  #
# --------------------------------------------------------------------------- #

async def photo_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    awaiting = context.user_data.get("awaiting")
    user = update.effective_user
    msg = update.message
    file_id = msg.photo[-1].file_id

    # --- клиент даёт свой пример-фото при заказе ---
    if awaiting and awaiting.startswith("give_photo_"):
        product = awaiting.replace("give_photo_", "")
        order_id = new_order(user.id, user.username, product, "photo", file_id)
        context.user_data["awaiting"] = None
        await send_prepay_request(update, context, order_id)
        await notify_admin_new_order(context, order_id)
        return

    # --- клиент шлёт скрин предоплаты ---
    if awaiting == "prepay_screenshot":
        order_id = context.user_data.get("order_id")
        order = get_order(order_id)
        update_order(order_id, status="waiting_prepay_review")
        context.user_data["awaiting"] = None
        await msg.reply_text("📨 Скрин отправлен на проверку, скоро подтвердим оплату!", reply_markup=back_main_kb())
        p = PRICES[order["product"]]
        await context.bot.send_photo(
            ADMIN_CHAT_ID,
            file_id,
            caption=f"💳 Скрин ПРЕДОПЛАТЫ ({p['prepay']} ₽) по заказу #{order_id}\n" + order_caption(get_order(order_id)),
            reply_markup=admin_order_kb(get_order(order_id)),
        )
        return

    # --- клиент шлёт скрин финальной оплаты ---
    if awaiting == "final_screenshot":
        order_id = context.user_data.get("order_id")
        update_order(order_id, status="waiting_final_review")
        context.user_data["awaiting"] = None
        await msg.reply_text("📨 Скрин отправлен на проверку. Спасибо!", reply_markup=back_main_kb())
        order = get_order(order_id)
        p = PRICES[order["product"]]
        remain = p["total"] - p["prepay"]
        await context.bot.send_photo(
            ADMIN_CHAT_ID,
            file_id,
            caption=f"💳 Скрин ФИНАЛЬНОЙ оплаты ({remain} ₽) по заказу #{order_id}\n" + order_caption(order),
            reply_markup=admin_order_kb(order),
        )
        return

    # --- АДМИН шлёт вариант работы клиенту ---
    if awaiting and awaiting.startswith("adm_sendwork_") and context.user_data.get("is_admin"):
        order_id = int(awaiting.replace("adm_sendwork_", ""))
        order = get_order(order_id)
        update_order(order_id, status="waiting_feedback")
        context.user_data["awaiting"] = None
        p = PRICES[order["product"]]
        await context.bot.send_photo(
            order["user_id"],
            file_id,
            caption=f"🎉 Готов вариант вашего заказа «{p['title']}»! Что скажете?",
            reply_markup=feedback_kb(order_id),
        )
        await msg.reply_text("✅ Отправлено клиенту, ждём реакцию.", reply_markup=admin_menu_kb())
        return

    await msg.reply_text("Нажмите /start, чтобы открыть меню 🙂")


# --------------------------------------------------------------------------- #
#                       ВСПОМОГАТЕЛЬНЫЕ ОТПРАВКИ КЛИЕНТУ                    #
# --------------------------------------------------------------------------- #

async def send_prepay_request(update: Update, context, order_id):
    order = get_order(order_id)
    p = PRICES[order["product"]]
    context.user_data["awaiting"] = "prepay_screenshot"
    context.user_data["order_id"] = order_id
    text = (
        f"✅ Заявка на {p['title_acc']} #{order_id} принята!\n\n"
        f"Чтобы подтвердить серьёзность заказа, переведите предоплату "
        f"<b>{p['prepay']} ₽</b> на карту:\n\n"
        f"💳 <b>{CARD_NUMBER}</b> ({CARD_BANK})\n\n"
        f"После оплаты пришлите сюда скриншот перевода 📸"
    )
    await update.effective_message.reply_text(text, parse_mode=ParseMode.HTML)


async def notify_admin_new_order(context, order_id):
    order = get_order(order_id)
    p = PRICES[order["product"]]
    text = f"🆕 Новый заказ #{order_id} — {p['title']}\nКлиент: @{order['username']} (id {order['user_id']})\n"
    if order["content_type"] == "text":
        text += f"Описание: {order['content']}"
        await context.bot.send_message(ADMIN_CHAT_ID, text, reply_markup=admin_order_kb(order))
    else:
        await context.bot.send_photo(
            ADMIN_CHAT_ID, order["content"], caption=text + "(клиент прислал пример-фото)",
            reply_markup=admin_order_kb(order),
        )


# --------------------------------------------------------------------------- #
#                              CALLBACK-КНОПКИ                               #
# --------------------------------------------------------------------------- #

async def callback_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    data = q.data
    await q.answer()

    # ---------- ГЛАВНОЕ МЕНЮ ----------
    if data == "back_main":
        context.user_data["awaiting"] = None
        await q.edit_message_text(
            "👋 Главное меню. Что хотите заказать?", reply_markup=main_menu_kb()
        )
        return

    if data == "prices":
        await q.edit_message_text(await prices_text(), reply_markup=back_main_kb(), parse_mode=ParseMode.HTML)
        return

    if data.startswith("buy_"):
        product = data.replace("buy_", "")
        p = PRICES[product]
        await q.edit_message_text(
            f"{p['emoji']} Отлично! Как хотите оформить заказ на {p['title_acc']}?",
            reply_markup=choose_content_kb(product),
        )
        return

    if data.startswith("give_photo_"):
        product = data.replace("give_photo_", "")
        context.user_data["awaiting"] = f"give_photo_{product}"
        await q.edit_message_text("📷 Пришлите фото-пример того, что хотите получить.")
        return

    if data.startswith("give_text_"):
        product = data.replace("give_text_", "")
        context.user_data["awaiting"] = f"give_text_{product}"
        await q.edit_message_text("📝 Опишите словами, что вы хотите видеть.")
        return

    # ---------- РЕАКЦИЯ КЛИЕНТА НА ГОТОВУЮ РАБОТУ ----------
    if data.startswith("good_"):
        order_id = int(data.replace("good_", ""))
        order = get_order(order_id)
        p = PRICES[order["product"]]
        remain = p["total"] - p["prepay"]
        update_order(order_id, status="waiting_final_payment")
        context.user_data["awaiting"] = "final_screenshot"
        context.user_data["order_id"] = order_id
        await q.edit_message_caption(
            caption=(
                f"🥳 Отлично! Осталось оплатить остаток — <b>{remain} ₽</b>\n\n"
                f"💳 {CARD_NUMBER} ({CARD_BANK})\n\n"
                f"После оплаты пришлите скрин 📸"
            ),
            parse_mode=ParseMode.HTML,
        )
        await context.bot.send_message(
            ADMIN_CHAT_ID,
            f"✅ Клиент @{order['username']} принял работу по заказу #{order_id}. Ждём финальную оплату.",
        )
        return

    if data.startswith("revise_"):
        order_id = int(data.replace("revise_", ""))
        context.user_data["awaiting"] = f"revise_text_{order_id}"
        await q.edit_message_caption(caption="✏️ Напишите, что нужно доработать.")
        return

    # ---------- АДМИН-ЛОГИКА ----------
    if data.startswith("adm_") and not context.user_data.get("is_admin"):
        await q.answer("Нет доступа", show_alert=True)
        return

    if data == "adm_logout":
        context.user_data["is_admin"] = False
        await q.edit_message_text("🚪 Вы вышли из админ-панели.")
        return

    if data == "adm_list_all" or data == "adm_list_pending":
        pending = {
            "waiting_prepay_review", "in_progress", "revision_requested", "waiting_final_review",
        }
        items = orders_list(pending if data == "adm_list_pending" else None)
        if not items:
            await q.edit_message_text("Заказов нет.", reply_markup=admin_menu_kb())
            return
        rows = [
            [InlineKeyboardButton(
                f"#{o['id']} {PRICES[o['product']]['emoji']} {o['username']} — {STATUS_LABEL.get(o['status'])}",
                callback_data=f"adm_open_{o['id']}",
            )]
            for o in items
        ]
        rows.append([InlineKeyboardButton("🔙 Назад", callback_data="adm_menu")])
        await q.edit_message_text("📋 Список заказов:", reply_markup=InlineKeyboardMarkup(rows))
        return

    if data == "adm_menu":
        await q.edit_message_text("🛠 Админ-панель", reply_markup=admin_menu_kb())
        return

    if data.startswith("adm_open_"):
        order_id = int(data.replace("adm_open_", ""))
        order = get_order(order_id)
        await q.edit_message_text(order_caption(order), reply_markup=admin_order_kb(order))
        return

    if data.startswith("adm_confirm_prepay_"):
        order_id = int(data.replace("adm_confirm_prepay_", ""))
        order = get_order(order_id)
        update_order(order_id, status="in_progress")
        await context.bot.send_message(
            order["user_id"], "✅ Предоплата подтверждена! Приступаем к работе 🎨"
        )
        await q.edit_message_caption(caption=f"✅ Предоплата по заказу #{order_id} подтверждена.")
        return

    if data.startswith("adm_reject_prepay_"):
        order_id = int(data.replace("adm_reject_prepay_", ""))
        order = get_order(order_id)
        update_order(order_id, status="waiting_prepay")
        await context.bot.send_message(
            order["user_id"], "❌ Скрин оплаты не подошёл, пришлите корректный, пожалуйста."
        )
        await q.edit_message_caption(caption=f"❌ Скрин предоплаты #{order_id} отклонён.")
        return

    if data.startswith("adm_confirm_final_"):
        order_id = int(data.replace("adm_confirm_final_", ""))
        order = get_order(order_id)
        update_order(order_id, status="completed")
        await context.bot.send_message(
            order["user_id"], "🎉 Оплата получена! Спасибо за заказ, обращайтесь ещё 😊"
        )
        await q.edit_message_caption(caption=f"✅ Заказ #{order_id} завершён.")
        return

    if data.startswith("adm_reject_final_"):
        order_id = int(data.replace("adm_reject_final_", ""))
        order = get_order(order_id)
        update_order(order_id, status="waiting_final_payment")
        await context.bot.send_message(
            order["user_id"], "❌ Скрин оплаты не подошёл, пришлите корректный, пожалуйста."
        )
        await q.edit_message_caption(caption=f"❌ Финальный скрин #{order_id} отклонён.")
        return

    if data.startswith("adm_sendwork_"):
        order_id = data.replace("adm_sendwork_", "")
        context.user_data["awaiting"] = f"adm_sendwork_{order_id}"
        await q.edit_message_text(f"🖼 Пришлите фото-вариант работы для заказа #{order_id}.")
        return

    if data.startswith("adm_msg_"):
        order_id = data.replace("adm_msg_", "")
        context.user_data["awaiting"] = f"adm_msg_{order_id}"
        await q.edit_message_text(f"💬 Напишите сообщение клиенту по заказу #{order_id}.")
        return


# --------------------------------------------------------------------------- #
#                                  ЗАПУСК                                    #
# --------------------------------------------------------------------------- #

def main():
    app = Application.builder().token(BOT_TOKEN).build()

    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("admin", admin_cmd))  # скрытая команда, не публикуется в меню бота
    app.add_handler(CallbackQueryHandler(callback_handler))
    app.add_handler(MessageHandler(filters.PHOTO, photo_handler))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, text_handler))

    log.info("Бот запущен...")
    app.run_polling(allowed_updates=Update.ALL_TYPES)


if __name__ == "__main__":
    main()
