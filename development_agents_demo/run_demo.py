import json
import urllib.request
from pathlib import Path
from datetime import datetime

ROOT = Path(__file__).resolve().parent
GENERATED = ROOT / "generated"
JOURNAL = ROOT / "journal.md"

MODEL = "qwen3:8b"
API = "http://127.0.0.1:11434/api/chat"

TASK = (
    "Предложить небольшое улучшение MusicMAI, "
    "не меняя существующий код приложения. "
    "Описать улучшение, его пользу пользователю "
    "и критерии проверки."
)


def log(title, content):
    with JOURNAL.open("a", encoding="utf-8") as f:
        f.write(f"\n## {title}\n\n{content}\n")


def ask(role, prompt):
    print(f"\n[{role}] Работаю...")

    payload = {
        "model": MODEL,
        "messages": [
            {"role": "user", "content": prompt}
        ],
        "stream": False,
        "think": False,
        "options": {
            "num_ctx": 1024,
            "num_predict": 120,
            "temperature": 0.2
        }
    }

    request = urllib.request.Request(
        API,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"}
    )

    with urllib.request.urlopen(request, timeout=600) as response:
        result = json.loads(response.read().decode("utf-8"))

    return result["message"].get("content", "").strip()


def main():
    GENERATED.mkdir(exist_ok=True)

    JOURNAL.write_text(
        "# Журнал агентской цепочки MusicMAI\n\n"
        f"Дата запуска: {datetime.now().isoformat()}\n"
        f"Модель: {MODEL}\n"
        f"Задача: {TASK}\n",
        encoding="utf-8"
    )

    # 1. Аналитик
    analysis = ask(
        "Analyst",
        "Ты аналитик MusicMAI. Составь краткое задание: "
        "проблема, предлагаемое улучшение и критерии проверки. "
        + TASK
    )

    print(analysis)
    log("1. Analyst — постановка задачи", analysis)

    # 2. Разработчик
    proposal = ask(
        "Developer",
        "Ты разработчик MusicMAI. На основе задания аналитика "
        "подготовь Markdown-документ с предложением улучшения. "
        "Укажи название, проблему, решение, пользу пользователю "
        "и критерии проверки. Не меняй существующий код.\n\n"
        "Задание аналитика:\n" + analysis
    )

    if not proposal:
        raise RuntimeError("Developer вернул пустой результат.")

    target = GENERATED / "improvement_proposal.md"
    target.write_text(proposal, encoding="utf-8")

    print(f"\nФайл создан: {target}")
    log(
        "2. Developer — создание файла",
        f"Файл: {target}\n"
        f"Размер: {target.stat().st_size} байт\n\n"
        + proposal
    )

    # 3. Тестировщик
    exists = target.exists()
    content = target.read_text(encoding="utf-8")
    size = target.stat().st_size

    checks = (
        f"Файл существует: {exists}\n"
        f"Файл непустой: {size > 0}\n"
        f"Размер: {size} байт"
    )

    test_result = ask(
        "Tester",
        "Ты тестировщик. Проверь документ разработчика. "
        "Оцени, есть ли проблема, решение, польза и критерии проверки. "
        "Не утверждай, что выполнял проверки кода.\n\n"
        + checks + "\n\nДокумент:\n" + content
    )

    print(test_result)
    log("3. Tester — проверка результата", checks + "\n\n" + test_result)

    if not exists or size == 0:
        raise RuntimeError("Проверка файла не пройдена.")

    # 4. Ревьюер
    review = ask(
        "Reviewer",
        "Ты ревьюер. Кратко оцени результат. "
        "Назови два достоинства, один недостаток "
        "и напиши итог: ПРИНЯТО или НЕ ПРИНЯТО.\n\n"
        "Задание:\n" + analysis[:1000]
        + "\nПроверка:\n" + test_result[:1000]
        + "\nДокумент:\n" + content[:1500]
    )

    print(review)
    log("4. Reviewer — итоговое заключение", review)

    print("\nЦЕПОЧКА ЗАВЕРШЕНА.")
    print("Журнал:", JOURNAL)
    print("Созданный файл:", target)


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        log("ОШИБКА ВЫПОЛНЕНИЯ", repr(error))
        print("\nЦепочка остановлена:", error)
        raise