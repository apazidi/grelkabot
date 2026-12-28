"""Interactive, offline run through the real Python handler with fake Telegram accounts."""
import argparse
from pathlib import Path
from tempfile import TemporaryDirectory

from simulation import Chat


def show(c, uid, label):
    print(f"\n──── {label} ────")
    print(c.messages(uid)[-1]["text"])


def demo(auto=False, batch=False):
    def ask(question, default):
        print(f"\n{question}\n  {default}")
        if auto:
            return default
        while True:
            result = input("Enter — взять пример, или напиши свой текст > ").strip() or default
            if not result.startswith("/"):
                return result
            print("В демо нужен обычный текст без команды в начале.")

    with TemporaryDirectory() as root:
        c = Chat(Path(root) / "demo.db", mode="batch" if batch else "instant")
        try:
            for uid in range(1, 4):
                c.post(uid, "/start")
            show(c, 1, "Грелка · тест без сети · автор")
            story = ask("Что отправим читателям?", "Сегодня сам запустил своего первого бота. Работает!")
            c.share(1, story[:900])
            show(c, 2, "Первый читатель · @user2")
            reply = ask("Что ответим от имени первого читателя?", "Поздравляю! А я помню, как ты его начинал.")
            c.post(2, data=c.button(2, "написать"))
            c.post(2, reply[:150])
            show(c, 1, "Что видит автор после первого ответа")
            print("\nПерезапускаю движок. Второй читатель отправит котика.")
            c.restart()
            event = c.post(3, data=c.button(3, "котик"))
            c.bot.handle(event)
            c.flush()
            show(c, 1, "Что видит автор после второго ответа")
            feedback = [p["text"] for p in c.messages(1) if "Тебе написали" in p["text"] or
                        "Енотик принёс ответ" in p["text"]]
            if len(feedback) != (1 if batch else 2) or reply[:150] not in feedback[0] or "🐱" not in feedback[-1]:
                raise RuntimeError("Неверная доставка")
            c.post(1, "/myfeedback")
            show(c, 1, "/myfeedback")
            print("\nПроверка пройдена. Оба ответа у автора, повтор события обработан без дубля.")
        finally:
            c.bot.close()


if __name__ == "__main__":
    cli = argparse.ArgumentParser()
    cli.add_argument("--auto", action="store_true")
    cli.add_argument("--batch", action="store_true")
    args = cli.parse_args()
    try:
        demo(args.auto, args.batch)
    except (KeyboardInterrupt, EOFError):
        print("\nДемо остановлено.")
