"""Проверка защиты аббревиатур на реальной модели."""
import logging

logging.basicConfig(level=logging.INFO,
                    format="%(name)s | %(levelname)s | %(message)s")

from localtr.engine.pipeline import build_translator

MODEL = r"C:\models\Hy-MT2-7B-Q4_K_M.gguf"

print("Загрузка модели...")
t = build_translator()
t.backend.load(path=MODEL)
print("OK\n" + "=" * 70)

# --- Тесты: критичные случаи ---
tests = [
    # (вход, что НЕ должно появиться, что ДОЛЖНО появиться)
    (
        "PIN (при наличии у самоходных машин и других видов техники)",
        "VIN",       # запрещено
        "PIN",       # обязательно
    ),
    (
        "ПТС/ПСМ: 164301026722800",
        "VIN",       # запрещено (не должно стать VIN)
        None,        # допускаем PTS/PSM или ПТС/ПСМ
    ),
    (
        "VIN X6S5814T6N0000345",
        None,
        "VIN",       # VIN должен остаться
    ),
    (
        "ИНН 7725675317, ОГРН 1097746504778",
        None,
        "7725675317",  # номер должен остаться
    ),
    (
        "ООО «АльфаТех»",
        None,
        "АльфаТех",  # название не должно переводиться
    ),
    (
        "Заводской номер: БП-002151",
        None,
        "БП-002151",  # код сохранён
    ),
]

ok_count = 0
fail_count = 0

for src, forbidden, required in tests:
    print(f"\n[{src!r}]")
    out = t.translate_text(src, "ru", "en")
    print(f"  → {out!r}")

    # Проверка запрещённого
    if forbidden and forbidden in out:
        print(f"  ✗ FAIL: '{forbidden}' НЕ должен появляться!")
        fail_count += 1
        continue

    # Проверка обязательного
    if required and required not in out:
        print(f"  ✗ FAIL: '{required}' должен быть в выводе!")
        fail_count += 1
        continue

    print(f"  ✓ OK")
    ok_count += 1

# --- Итог ---
print("\n" + "=" * 70)
print(f"РЕЗУЛЬТАТ: {ok_count} OK, {fail_count} FAIL")
print("=" * 70)

# --- Статистика ---
stats = t.stats.as_dict()
print("\nСТАТИСТИКА:")
for key, value in sorted(stats.items()):
    if value:
        print(f"  {key:25} {value}")

print("\n" + "=" * 70)