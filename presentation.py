"""Telegram messages and inline keyboards. No database or transport calls."""
import re
from datetime import datetime, timezone


def button(text, action):
    return {"text": text, "callback_data": action}


MENU = [[button("✍️ Поделиться", "share"), button("💌 Мои отзывы", "mine")]]
QUICK = {"sun": "☀️ Лови лучик добра!", "cat": "🐱 Котик тобой гордится!",
         "yay": "🙌 Радуюсь вместе с тобой!"}
HELP = ("🦝 Грелка · ботик-енотик\n\n"
        "Можно похвастаться, пожаловаться или попросить поддержки. До 10 случайных "
        "участников увидят текст без твоего имени. Дополнительная рассылка возможна только по твоему выбору. "
        "Люди сами решают, отвечать ли.\n\n"
        "/share — поделиться историей\n/myfeedback — мои истории и ответы\n"
        "/cancel — отменить ввод\n/stop — приостановить получение историй\n"
        "/start — участвовать снова\n/delete — удалить данные\n\n"
        "Пропуск не виден автору. Не указывай контакты или чужие личные данные. "
        "Личные детали могут тебя выдать. Автоматической модерации нет.")


def signature_of(source):
    name = source.get("username", "")
    if re.fullmatch(r"[A-Za-z0-9_]{1,32}", name):
        return "@" + name
    first = " ".join(source.get("first_name", "").split()) or "Участник"
    return first[:32].replace("@", "＠")


def units(s):
    return len(s.encode('utf-16-le')) // 2


def brief(text, n=100):
    text = " ".join(text.split())
    return text if len(text) <= n else text[:n].rstrip() + "…"


def interval(seconds):
    if seconds % 3600 == 0:
        return f"{seconds // 3600} ч"
    if seconds % 60 == 0:
        return f"{seconds // 60} мин"
    return f"{seconds} с"


def mode_note(mode):
    if mode == "instant":
        return ("Ответ сразу придёт автору с подписью. Перед ответом покажу, как ты будешь подписан. "
                "Ник или имя беру при /start.")
    return "В этом режиме бот соберёт ответы без подписей и отправит их одной подборкой."


NOTICES = {
    "long_story": "Сократи историю до 2 000 знаков и пришли снова.",
    "long_reply": "Сократи ответ до 300 знаков и пришли ещё раз.",
    "cooldown": "Дождись окончания паузы и попробуй снова.",
    "no_history": "Историй пока нет. Начни с /share.",
    "inactive": "Для участия нажми /start. Условия — /help.",
    "no_profile": "В базе нет твоего профиля.",
    "stale_confirmation": "Это подтверждение уже не действует.",
    "bad_button": "Эта кнопка не действует. Помощь — /help.",
    "stale_draft": "Этот черновик уже закрыт.",
    "pending_draft": "Подтверди отправку кнопкой выше или нажми /cancel.",
    "pending_delete": "Подтверди удаление кнопкой или нажми /cancel.",
    "empty": "Подойдёт сообщение с текстом. Отменить ввод — /cancel.",
    "busy": "Заверши текущий ввод или нажми /cancel, затем выбери действие ещё раз.",
    "unverified": "Не могу подтвердить, к какой истории относится ответ. Ничего не отправлено. "
                  "Нажми «Написать» под нужной историей и пришли текст обычным сообщением. "
                  "Отменить текущий ввод можно командой /cancel.",
    "stop": "Новые истории на паузе. Ответы на твои истории всё ещё могут прийти. "
            "Вернуться — /start. Удалить данные — /delete.",
    "erase": "Данные удалены. Чтобы начать заново, нажми /start.",
    "keep": "Данные сохранены.",
    "writing": "Чем хочется поделиться? Напиши до 2 000 знаков. История уйдёт без подписи. "
               "Перед рассылкой покажу текст. Отмена — /cancel.",
    "no_readers": "Пока нет других участников. Черновик сохранён на сутки. "
                  "Когда кто-нибудь нажмёт /start, повтори отправку с кнопки выше.",
    "unavailable": "Эта история уже закрыта или ответ недоступен.",
    "quick_only": "Для этой истории можно выбрать только реакцию.",
    "skip": "Пропустили. Автор этого не увидит.",
    "thanks": "Спасибо! Держи печеньку 🥠",
}
MENU_NOTICES = {
    "cancel_input": "Ввод отменён.",
    "cancel": "Черновик удалён.",
    "idle": "Чтобы поделиться историей, нажми /share. "
            "Чтобы ответить, выбери «Написать» под конкретной историей.",
    "unknown": "Такой команды нет. Посмотри /help.",
}


def welcome(mode):
    return ("🦝 Привет! Я Грелка, ботик-енотик.\n\n"
            "Хочешь похвастаться, пожаловаться или просто попросить поддержки? "
            "До 10 случайных участников получат твою историю без имени.\n\n"
            + mode_note(mode) + "\n\nТебе тоже могут прийти истории. "
            "Пауза — /stop. Подробнее — /help.")


def confirm_delete(request):
    return ("Удалить профиль, истории и ответы из базы бота? Уже отправленные сообщения останутся в чатах.",
            [[button("Удалить мои данные", f"erase:{request}"), button("Отмена", f"keep:{request}")]])


def preview(sid, text, allow_extra):
    keys = [[button("Отправить · слова и реакции", f"send:{sid}")],
            [button("Только добрые кнопки", f"safe:{sid}")]]
    note = ""
    if allow_extra:
        keys.append([button("Отправить · ещё 10 при тишине", f"extra:{sid}")])
        note = ("\n\n«Ещё 10» разрешает один раз показать текст ещё 10 людям, "
                "если за 5 минут никто не ответит. Доступны слова и реакции.")
    keys.append([button("Отмена", f"cancel:{sid}")])
    return ("Проверь текст. До 10 случайных участников увидят его без твоего имени."
            "\n\n" + text + note, keys)


def published(sid, count, mode, window):
    delivery = ("Каждый ответ пришлю сразу с подписью." if mode == "instant" else
                f"Пришлю подборку, когда все ответят или пройдёт {interval(window)}.")
    return (f"📨 История №{sid} в очереди на отправку. Участников выбрано — {count}. "
            + delivery + " А пока держи плюшевое сердечко ❤️")


def invitation_keys(sid, quick_only):
    keys = [[button("☀️ Лучик", f"sun:{sid}"), button("🐱 Котик", f"cat:{sid}"),
             button("🙌 Ура!", f"yay:{sid}")]]
    if not quick_only:
        keys.append([button("💬 Написать пару слов", f"write:{sid}")])
    keys.append([button("Пропустить", f"skip:{sid}")])
    return keys


def invitation_text(story, signature):
    note = (f"Автор увидит твою подпись — {signature}." if story["mode"] == "instant"
            else "Ответ уйдёт без подписи.")
    end = datetime.fromtimestamp(story["deadline"], timezone.utc)
    return (f"🦝 История №{story['id']}\n\n{story['body']}\n\n"
            f"Поддержишь? Ответить можно до {end:%d.%m.%Y %H:%M:%S} UTC. {note}")


def prompt(row):
    note = (f"Автор сразу получит ответ с подписью {row['signature']}." if row["mode"] == "instant"
            else "Ответ уйдёт в подборку без подписи.")
    return (f"Пара добрых слов к истории №{row['id']}\n«{brief(row['body'])}»\n\n"
            "Напиши до 300 знаков. Без критики и непрошеных советов. "
            + note + " Отмена — /cancel.")


def instant(row, feedback):
    return (f"🦝 Енотик принёс ответ на историю №{row['id']}\n"
            f"«{brief(row['body'])}»\n\n{feedback}\n\n"
            f"От кого — {row['signature']}\nВсе ответы — /myfeedback")


def render(story, answers):
    lines = [feedback + ("  ·  " + name if story["mode"] == "instant" else "")
             for feedback, name in answers]
    head = f"История №{story['id']} · «{brief(story['body'])}»"
    if not lines:
        return head + ("\n\nСобираю ответы." if story["state"] == "open" else "\n\nОтветов пока нет.")
    return f"💌 Тебе написали\n{head}\n\n" + "\n\n".join("• " + line for line in lines)


def history_pages(sid, text):
    while units(text) > 4000:
        end = text.rfind("\n\n• ", 0, 2500)
        end = end if end > 0 else 1800
        yield text[:end]
        text = f"История №{sid} · продолжение\n" + text[end:].lstrip()
    yield text


def stats(counts):
    return "Участников · {}\nОткрытых историй · {}\nОтветов · {}\nВ очереди · {}".format(*counts)


def cooldown(wait):
    return f"Следующую историю можно отправить через {interval(wait)}."
