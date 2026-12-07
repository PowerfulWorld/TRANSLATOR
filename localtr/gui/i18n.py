"""Interface strings for Russian and English, switchable at runtime."""
from __future__ import annotations

STRINGS: dict[str, dict[str, str]] = {
    "app.title": {"ru": "Локальный переводчик", "en": "Local Translator"},
    "tab.text": {"ru": "Текст", "en": "Text"},
    "tab.documents": {"ru": "Документы", "en": "Documents"},
    "tab.glossary": {"ru": "Глоссарий", "en": "Glossary"},
    "tab.settings": {"ru": "Настройки", "en": "Settings"},

    "lang.source": {"ru": "Исходный язык", "en": "Source language"},
    "lang.target": {"ru": "Язык перевода", "en": "Target language"},
    "lang.ru": {"ru": "Русский", "en": "Russian"},
    "lang.en": {"ru": "Английский", "en": "English"},
    "lang.auto": {"ru": "Определить", "en": "Detect"},
    "btn.swap": {"ru": "Поменять местами", "en": "Swap"},
    "btn.translate": {"ru": "Перевести", "en": "Translate"},
    "btn.translate_doc": {"ru": "Перевести документ", "en": "Translate document"},
    "btn.browse": {"ru": "Обзор…", "en": "Browse…"},
    "btn.copy": {"ru": "Копировать", "en": "Copy"},
    "btn.clear": {"ru": "Очистить", "en": "Clear"},
    "btn.cancel": {"ru": "Отменить", "en": "Cancel"},
    "btn.open_folder": {"ru": "Открыть папку", "en": "Open folder"},
    "btn.add": {"ru": "Добавить", "en": "Add"},
    "btn.delete": {"ru": "Удалить", "en": "Delete"},
    "btn.refresh": {"ru": "Обновить", "en": "Refresh"},
    "btn.load_model": {"ru": "Загрузить модель", "en": "Load model"},
    "btn.unload_model": {"ru": "Выгрузить модель", "en": "Unload model"},
    "btn.save_settings": {"ru": "Сохранить настройки", "en": "Save settings"},
    "btn.variants": {"ru": "Варианты перевода", "en": "Alternatives"},

    "chk.glossary": {"ru": "Использовать глоссарий", "en": "Use glossary"},
    "chk.images": {"ru": "Переводить текст на изображениях (медленно)",
                   "en": "Translate text inside images (slow)"},
    "chk.complex_pdf": {"ru": "Сложный PDF с текстом в картинках (Qwen 14B)",
                        "en": "Complex PDF / In-image text (Qwen 14B)"},
    "chk.headers": {"ru": "Переводить колонтитулы", "en": "Translate headers and footers"},
    "chk.footnotes": {"ru": "Переводить сноски", "en": "Translate footnotes"},
    "chk.tables": {"ru": "Переводить таблицы", "en": "Translate tables"},
    "chk.autoload": {"ru": "Загружать модель при старте сервера",
                     "en": "Load the model when the server starts"},

    "lbl.source_text": {"ru": "Исходный текст", "en": "Source text"},
    "lbl.translation": {"ru": "Перевод", "en": "Translation"},
    "lbl.file": {"ru": "Файл", "en": "File"},
    "lbl.out_format": {"ru": "Формат результата", "en": "Output format"},
    "lbl.format_same": {"ru": "Как исходный (рекомендуется)", "en": "Same as source (recommended)"},
    "lbl.term_source": {"ru": "Термин (исходный)", "en": "Term (source)"},
    "lbl.term_target": {"ru": "Перевод термина", "en": "Term translation"},
    "lbl.notes": {"ru": "Примечание", "en": "Notes"},
    "lbl.model_path": {"ru": "Файл модели GGUF", "en": "GGUF model file"},
    "lbl.model_status": {"ru": "Состояние модели", "en": "Model status"},
    "lbl.temperature": {"ru": "Температура", "en": "Temperature"},
    "lbl.context": {"ru": "Размер контекста (n_ctx)", "en": "Context size (n_ctx)"},
    "lbl.gpu_layers": {"ru": "Слоёв на GPU (-1 = все)", "en": "GPU layers (-1 = all)"},
    "lbl.chunk": {"ru": "Размер фрагмента, токенов", "en": "Chunk size, tokens"},
    "lbl.workers": {"ru": "Потоков обработки", "en": "Pipeline workers"},
    "lbl.port": {"ru": "Порт сервера", "en": "Server port"},
    "lbl.ui_language": {"ru": "Язык интерфейса", "en": "Interface language"},
    "lbl.tesseract": {"ru": "Путь к Tesseract OCR", "en": "Tesseract OCR path"},
    "lbl.ocr_langs": {"ru": "Языки OCR", "en": "OCR languages"},
    "lbl.glossary_mode": {"ru": "Режим глоссария", "en": "Glossary mode"},
    "lbl.drop_hint": {"ru": "Перетащите файл сюда или нажмите «Обзор»",
                      "en": "Drop a file here, or use Browse"},

    "col.source": {"ru": "Исходный термин", "en": "Source term"},
    "col.target": {"ru": "Перевод", "en": "Translation"},
    "col.langs": {"ru": "Языки", "en": "Languages"},
    "col.notes": {"ru": "Примечание", "en": "Notes"},
    "col.created": {"ru": "Создан", "en": "Created"},

    "status.connecting": {"ru": "Подключение к серверу…", "en": "Connecting to the server…"},
    "status.connected": {"ru": "Сервер подключён", "en": "Server connected"},
    "status.disconnected": {"ru": "Сервер недоступен", "en": "Server unavailable"},
    "status.model_loaded": {"ru": "Модель загружена", "en": "Model loaded"},
    "status.model_missing": {"ru": "Модель не загружена", "en": "No model loaded"},
    "status.translating": {"ru": "Перевод…", "en": "Translating…"},
    "status.ready": {"ru": "Готово", "en": "Ready"},
    "status.loading_model": {"ru": "Загрузка модели…", "en": "Loading the model…"},
    "status.starting_server": {"ru": "Запуск сервера…", "en": "Starting the server…"},

    "msg.error": {"ru": "Ошибка", "en": "Error"},
    "msg.done": {"ru": "Готово", "en": "Done"},
    "msg.no_file": {"ru": "Сначала выберите файл", "en": "Choose a file first"},
    "msg.no_text": {"ru": "Введите текст для перевода", "en": "Enter some text to translate"},
    "msg.no_model": {
        "ru": "Модель не загружена. Откройте вкладку «Настройки», укажите файл GGUF "
              "и нажмите «Загрузить модель».",
        "en": "No model is loaded. Open the Settings tab, choose a GGUF file "
              "and press Load model.",
    },
    "msg.doc_done": {"ru": "Документ переведён и сохранён:\n{path}",
                     "en": "The document was translated and saved to:\n{path}"},
    "msg.doc_warnings": {"ru": "\n\nПредупреждений: {count}",
                         "en": "\n\nWarnings: {count}"},
    "msg.term_required": {"ru": "Заполните оба поля термина",
                          "en": "Fill in both term fields"},
    "msg.confirm_delete": {"ru": "Удалить выбранные термины?",
                           "en": "Delete the selected terms?"},
    "msg.model_not_found": {"ru": "Файл модели не найден", "en": "Model file not found"},
    "msg.restart_needed": {"ru": "Настройки сохранены. Часть из них применится "
                                 "после перезапуска сервера.",
                           "en": "Settings saved. Some of them take effect "
                                 "after the server restarts."},
    "msg.no_variants": {"ru": "Выделите слово или фразу в поле перевода",
                        "en": "Select a word or phrase in the translation box"},
    "msg.variants_none": {"ru": "Модель не предложила вариантов",
                          "en": "The model offered no alternatives"},
    "msg.cancelled": {"ru": "Перевод отменён", "en": "Translation cancelled"},
    "msg.server_failed": {
        "ru": "Не удалось запустить сервер. Проверьте журнал logs/gui.log.",
        "en": "The server could not be started. See logs/gui.log.",
    },
}


class Translator:
    """Tiny lookup helper: ``t('btn.translate')``."""

    def __init__(self, language: str = "ru"):
        self.language = language if language in ("ru", "en") else "ru"

    def __call__(self, key: str, **kwargs) -> str:
        entry = STRINGS.get(key)
        if not entry:
            return key
        text = entry.get(self.language) or entry.get("en") or key
        return text.format(**kwargs) if kwargs else text

    def set_language(self, language: str) -> None:
        if language in ("ru", "en"):
            self.language = language
