/* Interface strings - the same keys the Tkinter front end uses (localtr/gui/i18n.py),
   plus the few that only make sense in a browser (upload, download, filter). */
'use strict';

const STRINGS = {
  ru: {
    'app.title': 'BAIMSKAYA AI',
    'tab.text': 'Текст',
    'tab.documents': 'Документы',
    'tab.glossary': 'Глоссарий',
    'tab.settings': 'Настройки',

    'lang.source': 'Исходный язык',
    'lang.target': 'Язык перевода',
    'lang.ru': 'Русский',
    'lang.en': 'Английский',

    'btn.swap': 'Поменять местами',
    'btn.translate': 'Перевести',
    'btn.translate_doc': 'Перевести документ',
    'btn.browse': 'Обзор…',
    'btn.copy': 'Копировать',
    'btn.clear': 'Очистить',
    'btn.cancel': 'Отменить',
    'btn.download': 'Скачать результат',
    'btn.add': 'Добавить',
    'btn.delete': 'Удалить',
    'btn.refresh': 'Обновить',
    'btn.load_model': 'Загрузить модель',
    'btn.unload_model': 'Выгрузить модель',
    'btn.save_settings': 'Сохранить настройки',
    'btn.variants': 'Варианты перевода',

    'chk.glossary': 'Использовать глоссарий',
    'chk.images': 'Переводить текст на изображениях (медленно)',
    'chk.complex_pdf': 'Сложный PDF с текстом в картинках (Qwen 14B High-Precision)',
    'chk.headers': 'Переводить колонтитулы',
    'chk.footnotes': 'Переводить сноски',
    'chk.tables': 'Переводить таблицы',
    'chk.autoload': 'Загружать модель при старте сервера',

    'lbl.source_text': 'Исходный текст',
    'lbl.translation': 'Перевод',
    'lbl.style': 'Стиль перевода',
    'style.legal': 'Юридический / Деловой',
    'style.technical': 'Технический / IT',
    'style.business': 'Бизнес / Презентации',
    'style.general': 'Общий / Естественный',
    'lbl.out_format': 'Формат результата',
    'lbl.format_same': 'Как исходный документ',
    'opt.format_auto': 'Авто (Исходный / PDF 1-в-1)',
    'opt.format_pdf': 'PDF (.pdf, точная верстка)',
    'opt.format_docx': 'Word (.docx)',
    'opt.format_same': 'Исходный формат файла (Same as input file)',
    'opt.format_html': 'HTML (.html)',
    'opt.format_txt': 'Текст (.txt)',
    'lbl.term_source': 'Термин (исходный)',
    'lbl.term_target': 'Перевод термина',
    'lbl.notes': 'Примечание',
    'lbl.model_path': 'Файл модели GGUF',
    'lbl.model_manual': 'Или укажите полный путь к файлу',
    'lbl.temperature': 'Температура',
    'lbl.context': 'Размер контекста (n_ctx)',
    'lbl.gpu_layers': 'Слоёв на GPU (-1 = все)',
    'lbl.chunk': 'Размер фрагмента, токенов',
    'lbl.workers': 'Потоков обработки',
    'lbl.ui_language': 'Язык интерфейса',
    'lbl.tesseract': 'Путь к Tesseract OCR',
    'lbl.ocr_langs': 'Языки OCR',
    'lbl.glossary_mode': 'Режим глоссария',
    'lbl.drop_hint': 'Перетащите файл сюда или нажмите «Обзор»',
    'lbl.about': 'О программе',

    'col.source': 'Исходный термин',
    'col.target': 'Перевод',
    'col.langs': 'Языки',
    'col.notes': 'Примечание',
    'col.created': 'Создан',

    'ph.source': 'Введите или вставьте текст…',
    'ph.target': 'Здесь появится перевод. Выделите слово и нажмите правую кнопку мыши, чтобы увидеть варианты.',
    'ph.filter': 'Поиск по глоссарию…',
    'hint.shortcut': 'Ctrl+Enter — перевести',

    'status.connecting': 'Подключение к серверу…',
    'status.connected': 'Сервер подключён',
    'status.disconnected': 'Сервер недоступен',
    'status.model_loaded': 'Модель загружена',
    'status.model_missing': 'Модель не загружена',
    'status.translating': 'Перевод…',
    'status.ready': 'Готово',
    'msg.eta': 'осталось ~{time}',
    'unit.seconds': 'с',
    'unit.minutes': 'мин',
    'status.loading_model': 'Загрузка модели…',
    'status.uploading': 'Загрузка файла…',
    'stage.pages': 'Страница {page} из {total}',
    'stage.glossary': 'Анализ глоссария…',
    'stage.opening': 'Открытие файла…',
    'stage.reading': 'Чтение структуры документа…',
    'stage.extracting': 'Извлечение текста…',
    'stage.applying': 'Применение перевода…',
    'stage.images': 'Перевод изображений…',
    'stage.saving': 'Сохранение документа…',
    'stage.converting': 'Конвертация…',

    'msg.error': 'Ошибка',
    'msg.done': 'Готово',
    'msg.no_file': 'Сначала выберите файл',
    'msg.no_text': 'Введите текст для перевода',
    'msg.no_model': 'Модель не загружена. Откройте вкладку «Настройки», укажите файл GGUF и нажмите «Загрузить модель».',
    'msg.doc_done': 'Документ переведён: {name}',
    'msg.doc_warnings': 'Предупреждений: {count}',
    'msg.term_required': 'Заполните оба поля термина',
    'msg.confirm_delete': 'Удалить выбранные термины?',
    'msg.model_not_found': 'Укажите файл модели',
    'msg.settings_saved': 'Настройки сохранены. Часть из них применится после перезапуска сервера.',
    'msg.no_variants': 'Выделите слово или фразу в поле перевода',
    'msg.variants_none': 'Модель не предложила вариантов',
    'msg.cancelled': 'Перевод отменён',
    'msg.copied': 'Скопировано в буфер обмена',
    'msg.glossary_empty': 'Глоссарий пуст. Добавьте первый термин выше.',
    'msg.unsupported': 'Этот формат не поддерживается: {ext}',
    'msg.model_loaded': 'Модель загружена: {name}',
    'msg.model_unloaded': 'Модель выгружена, видеопамять освобождена',
    'msg.term_added': 'Термин добавлен',

    'about.version': 'Версия',
    'about.server': 'Сервер',
    'about.model': 'Модель',
    'about.context': 'Контекст',
    'about.gpu_layers': 'Слоёв на GPU',
    'about.terms': 'Терминов в глоссарии',
    'about.settings_file': 'Файл настроек',
  },

  en: {
    'app.title': 'BAIMSKAYA AI',
    'tab.text': 'Text',
    'tab.documents': 'Documents',
    'tab.glossary': 'Glossary',
    'tab.settings': 'Settings',

    'lang.source': 'Source language',
    'lang.target': 'Target language',
    'lang.ru': 'Russian',
    'lang.en': 'English',

    'btn.swap': 'Swap',
    'btn.translate': 'Translate',
    'btn.translate_doc': 'Translate document',
    'btn.browse': 'Browse…',
    'btn.copy': 'Copy',
    'btn.clear': 'Clear',
    'btn.cancel': 'Cancel',
    'btn.download': 'Download result',
    'btn.add': 'Add',
    'btn.delete': 'Delete',
    'btn.refresh': 'Refresh',
    'btn.load_model': 'Load model',
    'btn.unload_model': 'Unload model',
    'btn.save_settings': 'Save settings',
    'btn.variants': 'Alternatives',

    'chk.glossary': 'Use glossary',
    'chk.images': 'Translate text inside images (slow)',
    'chk.complex_pdf': 'Complex PDF / In-image text (Qwen 14B High-Precision)',
    'chk.headers': 'Translate headers and footers',
    'chk.footnotes': 'Translate footnotes',
    'chk.tables': 'Translate tables',
    'chk.autoload': 'Load the model when the server starts',

    'lbl.source_text': 'Source text',
    'lbl.translation': 'Translation',
    'lbl.style': 'Translation style',
    'style.legal': 'Legal / Contracts',
    'style.technical': 'Technical / IT',
    'style.business': 'Business / Presentations',
    'style.general': 'General / Fluent',
    'lbl.out_format': 'Output format',
    'lbl.format_same': 'Same as the source document',
    'opt.format_auto': 'Auto (Original / PDF 1:1)',
    'opt.format_pdf': 'PDF (.pdf, high fidelity)',
    'opt.format_docx': 'Word (.docx)',
    'opt.format_same': 'Same as input file',
    'opt.format_html': 'HTML (.html)',
    'opt.format_txt': 'Plain Text (.txt)',
    'lbl.term_source': 'Term (source)',
    'lbl.term_target': 'Term translation',
    'lbl.notes': 'Notes',
    'lbl.model_path': 'GGUF model file',
    'lbl.model_manual': 'Or type the full path to the file',
    'lbl.temperature': 'Temperature',
    'lbl.context': 'Context size (n_ctx)',
    'lbl.gpu_layers': 'GPU layers (-1 = all)',
    'lbl.chunk': 'Chunk size, tokens',
    'lbl.workers': 'Pipeline workers',
    'lbl.ui_language': 'Interface language',
    'lbl.tesseract': 'Tesseract OCR path',
    'lbl.ocr_langs': 'OCR languages',
    'lbl.glossary_mode': 'Glossary mode',
    'lbl.drop_hint': 'Drop a file here, or use Browse',
    'lbl.about': 'About',

    'col.source': 'Source term',
    'col.target': 'Translation',
    'col.langs': 'Languages',
    'col.notes': 'Notes',
    'col.created': 'Created',

    'ph.source': 'Type or paste text…',
    'ph.target': 'The translation appears here. Select a word and right-click to see alternatives.',
    'ph.filter': 'Search the glossary…',
    'hint.shortcut': 'Ctrl+Enter to translate',

    'status.connecting': 'Connecting to the server…',
    'status.connected': 'Server connected',
    'status.disconnected': 'Server unavailable',
    'status.model_loaded': 'Model loaded',
    'status.model_missing': 'No model loaded',
    'status.translating': 'Translating…',
    'status.ready': 'Ready',
    'msg.eta': '~{time} left',
    'unit.seconds': 's',
    'unit.minutes': 'min',
    'status.loading_model': 'Loading the model…',
    'status.uploading': 'Uploading…',
    'stage.pages': 'Pages: {page} of {total}',
    'stage.glossary': 'Glossary analysis…',
    'stage.opening': 'Opening file…',
    'stage.reading': 'Reading document structure…',
    'stage.extracting': 'Extracting text…',
    'stage.applying': 'Applying translation…',
    'stage.images': 'Translating images…',
    'stage.saving': 'Saving document…',
    'stage.converting': 'Converting…',

    'msg.error': 'Error',
    'msg.done': 'Done',
    'msg.no_file': 'Choose a file first',
    'msg.no_text': 'Enter some text to translate',
    'msg.no_model': 'No model is loaded. Open the Settings tab, choose a GGUF file and press Load model.',
    'msg.doc_done': 'Document translated: {name}',
    'msg.doc_warnings': 'Warnings: {count}',
    'msg.term_required': 'Fill in both term fields',
    'msg.confirm_delete': 'Delete the selected terms?',
    'msg.model_not_found': 'Choose a model file',
    'msg.settings_saved': 'Settings saved. Some of them take effect after the server restarts.',
    'msg.no_variants': 'Select a word or phrase in the translation box',
    'msg.variants_none': 'The model offered no alternatives',
    'msg.cancelled': 'Translation cancelled',
    'msg.copied': 'Copied to the clipboard',
    'msg.glossary_empty': 'The glossary is empty. Add your first term above.',
    'msg.unsupported': 'This format is not supported: {ext}',
    'msg.model_loaded': 'Model loaded: {name}',
    'msg.model_unloaded': 'Model unloaded, VRAM released',
    'msg.term_added': 'Term added',

    'about.version': 'Version',
    'about.server': 'Server',
    'about.model': 'Model',
    'about.context': 'Context',
    'about.gpu_layers': 'GPU layers',
    'about.terms': 'Glossary terms',
    'about.settings_file': 'Settings file',
  },
};

let currentLanguage = 'ru';

function t(key, values) {
  const table = STRINGS[currentLanguage] || STRINGS.ru;
  let text = table[key] ?? STRINGS.ru[key] ?? key;
  if (values) {
    for (const [name, value] of Object.entries(values)) {
      text = text.replaceAll(`{${name}}`, value);
    }
  }
  return text;
}

function applyLanguage(language) {
  currentLanguage = STRINGS[language] ? language : 'ru';
  document.documentElement.lang = currentLanguage;
  document.title = t('app.title');

  document.querySelectorAll('[data-i18n]').forEach((node) => {
    node.textContent = t(node.dataset.i18n);
  });
  document.querySelectorAll('[data-i18n-placeholder]').forEach((node) => {
    node.placeholder = t(node.dataset.i18nPlaceholder);
  });
  document.querySelectorAll('[data-lang-select]').forEach((select) => {
    const chosen = select.value;
    select.innerHTML = '';
    for (const code of ['ru', 'en']) {
      const option = document.createElement('option');
      option.value = code;
      option.textContent = t(`lang.${code}`);
      select.append(option);
    }
    if (chosen) select.value = chosen;
  });
}
