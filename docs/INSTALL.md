# Установка и настройка

Приложение работает полностью офлайн. Интернет нужен **только один раз** — на этапе
установки, чтобы получить пакеты Python, модель и Tesseract. После этого машину можно
отключать от сети: ни один компонент никуда не обращается.

Целевая конфигурация: **Windows 11, NVIDIA RTX 5080 (16 ГБ), права администратора.**

---

## 0. Порядок действий кратко

| Шаг | Что делаем | Время |
|-----|-----------|-------|
| 1 | Python 3.12 + виртуальное окружение | 5 мин |
| 2 | Зависимости Python | 5 мин |
| 3 | **Сборка llama-cpp-python с CUDA под RTX 5080** | 20–40 мин |
| 4 | Модель GGUF | 10–30 мин |
| 5 | Tesseract OCR | 5 мин |
| 6 | LibreOffice — только если нужны DOC/XLS/PPT | 10 мин |
| 7 | Проверка | 5 мин |

Шаг 3 — единственный нетривиальный. Сделайте его **до всего остального**: если сборка не
пойдёт, остальное не имеет смысла.

---

## 1. Python

Нужен **Python 3.10–3.12**. На 3.13/3.14 готовых колёс под часть зависимостей пока нет.
Рекомендуется 3.12.

```powershell
winget install --id Python.Python.3.12 --scope user
```

Создайте окружение в папке проекта:

```powershell
cd C:\translator
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install --upgrade pip
```

Дальше везде используется `.\.venv\Scripts\python.exe` — так исключается путаница
с другими установленными Python.

---

## 2. Зависимости

**С интернетом:**

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

**Без интернета (офлайн-контур).** На машине с интернетом и *той же* версией Python
и разрядностью соберите склад колёс:

```powershell
py -3.12 -m pip download -r requirements.txt -d wheelhouse
```

Перенесите папку `wheelhouse` на целевую машину и поставьте оттуда:

```powershell
.\.venv\Scripts\python.exe -m pip install --no-index --find-links wheelhouse -r requirements.txt
```

Если архив собран скриптом `tools/make_bundle.py`, папка `wheelhouse` уже внутри.

---

## 3. Сборка llama-cpp-python с CUDA (обязательно)

### Почему нельзя взять готовое колесо

RTX 5080 — это архитектура **Blackwell, compute capability 12.0 (sm_120)**. Все готовые
сборки llama-cpp-python на PyPI и в сторонних индексах собраны под CUDA 12.1–12.4 и ядер
под sm_120 не содержат. С таким колесом вы получите либо ошибку `no kernel image is
available for execution on the device`, либо молчаливый откат на процессор — модель будет
работать в 20–40 раз медленнее.

Поэтому библиотеку **нужно собрать из исходников** с явным указанием архитектуры.

### Требования

* **CUDA Toolkit 12.8 или новее** — первая версия с поддержкой sm_120.
  Проверка: `nvcc --version`
* **Visual Studio 2022 Build Tools** с рабочей нагрузкой «Разработка классических
  приложений на C++» (входят MSVC v143 и Windows SDK).
* **Драйвер NVIDIA 570 или новее.** Проверка: `nvidia-smi`
* CMake ≥ 3.21 (ставится вместе с Build Tools).

### Сборка

**Проще всего — скриптом.** Он проверяет версию CUDA, наличие компилятора, сносит
CPU-сборку, если она уже стоит, собирает и сразу проверяет, что видеокарта
задействована:

```powershell
.\tools\build_llama_cuda.ps1
```

Если нужно вручную — откройте **x64 Native Tools Command Prompt for VS 2022** (важно:
именно её, чтобы компилятор был в PATH), перейдите в папку проекта и выполните:

```bat
set CMAKE_ARGS=-DGGML_CUDA=on -DCMAKE_CUDA_ARCHITECTURES=120
set FORCE_CMAKE=1
.\.venv\Scripts\python.exe -m pip install llama-cpp-python==0.3.16 ^
    --no-binary llama-cpp-python --no-cache-dir --force-reinstall --verbose
```

То же самое в PowerShell:

```powershell
$env:CMAKE_ARGS = "-DGGML_CUDA=on -DCMAKE_CUDA_ARCHITECTURES=120"
$env:FORCE_CMAKE = "1"
.\.venv\Scripts\python.exe -m pip install llama-cpp-python==0.3.16 `
    --no-binary llama-cpp-python --no-cache-dir --force-reinstall --verbose
```

Сборка занимает 20–40 минут. `--verbose` оставьте: по логу видно, что CUDA действительно
подхватилась (строки `-- CUDA found`, `CMAKE_CUDA_ARCHITECTURES=120`).

### Проверка, что GPU реально используется

```powershell
.\.venv\Scripts\python.exe tools\check_cuda.py --model C:\models\gemma-3-12b-it-Q4_K_M.gguf
```

Скрипт печатает, сколько слоёв ушло на видеокарту и сколько VRAM занято. Ожидаемый
результат для 12B Q4_K_M: **все слои на GPU**, занято 8–10 ГБ, скорость 25–45 токенов/с.

Если слои остались на процессоре — сборка без CUDA. Пересоберите, предварительно удалив
кэш: `pip cache purge`.

### Частые ошибки

| Симптом | Причина | Что делать |
|---------|---------|-----------|
| `no kernel image is available` | собрано без `CMAKE_CUDA_ARCHITECTURES=120` | пересобрать с флагом |
| `nvcc fatal: unsupported gpu architecture 'compute_120'` | CUDA Toolkit старше 12.8 | обновить Toolkit |
| `Microsoft Visual C++ 14.0 or greater is required` | нет Build Tools | поставить рабочую нагрузку C++ |
| Модель грузится, но GPU простаивает | подхватилось старое колесо | `pip uninstall llama-cpp-python`, затем пересобрать |
| `CUDA out of memory` при загрузке | модель + контекст не влезают | уменьшить `n_ctx` или взять квантование поменьше |

---

## 4. Модель

```powershell
.\.venv\Scripts\python.exe tools\download_model.py --list
.\.venv\Scripts\python.exe tools\download_model.py gemma3-12b --dir C:\models
```

Рекомендация для 16 ГБ VRAM — **Gemma 3 12B Instruct, Q4_K_M (6.8 ГБ)**: сильный
русско-английский перевод в официальном регистре, и остаётся около 7 ГБ под KV-кэш,
то есть можно держать большой контекст.

**Почему не 13 ГБ.** В 16 ГБ должны поместиться веса + KV-кэш + буферы вычислений.
Модель на 13 ГБ оставит меньше 2 ГБ, и контекст придётся урезать до пары тысяч токенов —
качество перевода длинных документов от этого падает сильнее, чем от квантования.

Настройки по умолчанию (`n_ctx 8192`, KV-кэш `q8_0`, `flash_attn`) рассчитаны на этот
баланс. Уже загруженный файл можно проверить:

```powershell
.\.venv\Scripts\python.exe tools\download_model.py --check C:\models\моя-модель.gguf
```

---

## 5. Tesseract OCR

Нужен только для PDF с повреждённым текстовым слоем и для перевода текста на картинках.
Без него всё остальное работает.

```powershell
winget install --id UB-Mannheim.TesseractOCR
```

Установщик **требует подтверждения UAC** — это обычная установка в `Program Files`,
запускайте её от администратора вручную, автоматически она не пройдёт.

При установке отметьте языковые пакеты **Russian** и **English**. Если пропустили —
скачайте `rus.traineddata` и `eng.traineddata` со страницы `tessdata_fast` проекта
tesseract-ocr и положите в `C:\Program Files\Tesseract-OCR\tessdata`.

Приложение само находит Tesseract в стандартных местах. Если он установлен иначе,
укажите путь в «Настройки → Путь к Tesseract OCR».

Проверка:

```powershell
& "C:\Program Files\Tesseract-OCR\tesseract.exe" --list-langs
```

В списке должны быть `eng` и `rus`.

---

## 6. Экспорт в PDF (необязательно)

Нужен, только если вы конвертируете DOCX → PDF. Приложение использует, что найдёт:

1. **Microsoft Word** (если установлен) — лучшая точность;
2. **LibreOffice** — `winget install TheDocumentFoundation.LibreOffice`.

Если PDF на входе и PDF на выходе — ни то, ни другое не нужно: правка идёт прямо в PDF.

---

## 7. Запуск

```powershell
.\.venv\Scripts\pythonw.exe run_gui.py
```

`pythonw.exe` — без консольного окна. Сервер поднимается автоматически и гасится
при закрытии окна.

Сервер отдельно (например, как служба):

```powershell
.\.venv\Scripts\python.exe run_server.py --port 8765 --model C:\models\gemma-3-12b-it-Q4_K_M.gguf
```

### Браузерный интерфейс

Пока сервер запущен — неважно, сам по себе или вместе с настольным приложением, —
тот же функционал доступен в браузере:

```
http://127.0.0.1:8765/
```

Ставить ничего не нужно: страница отдаётся самим сервером и не обращается в интернет.

Чтобы открыть доступ с других машин локальной сети, укажите в
`%APPDATA%\LocalTranslator\settings.json`:

```json
"server": { "host": "0.0.0.0", "port": 8765 }
```

Учтите: API не требует аутентификации и позволяет переводить файлы по пути на диске
сервера. Открывайте его только в доверенной сети и при необходимости ограничьте порт
правилом брандмауэра.

Ярлык на рабочем столе:

```powershell
.\setup.ps1 -CreateShortcut
```

---

## 8. Проверка установки

```powershell
.\.venv\Scripts\python.exe -m pytest tests -q
```

Ожидается `118 passed`. Тесты идут на встроенной заглушке — модель для них не нужна.
Пропущенные (`skipped`) — это проверки качества модели и сквозной OCR; чтобы прогнать
и их:

```powershell
$env:LOCALTR_MODEL = "C:\models\gemma-3-12b-it-Q4_K_M.gguf"
.\.venv\Scripts\python.exe -m pytest tests -q
```

---

## 9. Где что лежит

| Что | Где |
|-----|-----|
| Настройки | `%APPDATA%\LocalTranslator\settings.json` |
| Глоссарий | `%APPDATA%\LocalTranslator\glossary.sqlite3` |
| Журналы | `<папка проекта>\logs\gui.log`, `server.log` |
| Шрифты вывода | `<папка проекта>\assets\fonts` |
| Переведённые документы | рядом с исходным файлом, суффикс `_translated` |

Временные файлы удаляются автоматически. Чтобы оставить их для разбора проблемы,
установите `documents.keep_temp_files` в `true` в `settings.json`.

---

## 10. Router-режим: одна модель-сервер на перевод и OCR

Нужен, если планируется распознавание сканов **вижн-моделью** (а не Tesseract).
Для перевода обычного текста он не нужен — хватает встроенного движка.

### Зачем

Для скана нужны две модели: вижн-модель читает страницу, переводческая её переводит.
Если поднять их в двух процессах, получится два контекста CUDA и две заявки на одни и
те же 16 ГБ — вторая проиграет. `llama-server` в router-режиме держит обе в одном
процессе и переключается между ними.

### Сборка llama.cpp

```powershell
git clone https://github.com/ggml-org/llama.cpp
cd llama.cpp
cmake -B build -DGGML_CUDA=ON -DCMAKE_CUDA_ARCHITECTURES=120
cmake --build build --config Release -j
```

### Имена файлов

Модели адресуются по имени файла без `.gguf`, поэтому положите в `.\models`:

| Файл | Что это |
|------|---------|
| `translator.gguf` | Hy-MT2-7B-Q8_0, переименованная |
| `ocr.gguf` | GLM-OCR-Q8_0, переименованная |
| `mmproj-ocr.gguf` | проектор к ней — **не самостоятельная модель** |

### Запуск

```powershell
.\tools\start_router.ps1
```

Скрипт сам найдёт `llama-server.exe`, покажет найденные модели и поднимет сервер
на `127.0.0.1:8080` с `--flash-attn off`.

> **Флаг `--flash-attn off` обязателен.** GLM-OCR с включённым flash attention выдаёт
> мусор. Флаг действует на весь процесс, поэтому переводческая модель тоже теряет
> немного скорости — это осознанный размен в пользу правильности.

### Переключение переводчика на сервер

В `%APPDATA%\LocalTranslator\settings.json`:

```json
"model": {
  "backend": "server",
  "server_endpoint": "http://127.0.0.1:8080/v1/chat/completions",
  "server_model": "translator"
},
"ocr": {
  "engine": "vision",
  "vision_model": "ocr",
  "vision_fallback": "paddleocr-vl"
}
```

Все параметры описаны прямо в `localtr/config.py` — ищите по маркеру `SETTING: model`
или `SETTING: ocr`.

### Безопасность

`llama-server` слушает **только** `127.0.0.1` и не имеет никакой аутентификации.
Наружу смотрит только Flask. Не меняйте `--host`.

---

## 11. LibreOffice — для DOC, XLS, PPT

Старые бинарные форматы (`.doc`, `.xls`, `.ppt`) не редактируются на месте: они
конвертируются в современный формат, переводятся и конвертируются обратно.

Скачайте с [libreoffice.org](https://www.libreoffice.org/download/) и установите.
Проверка:

```powershell
.\.venv\Scripts\python.exe -c "from localtr.docs.convert import converter_available; print(converter_available())"
```

Без LibreOffice современные форматы (`.docx`, `.xlsx`, `.pptx`) работают полностью —
не работают только три старых, и сообщение об этом будет понятным.

> Конвертация через LibreOffice — единственное место в проекте, где документ
> пересобирается, а не правится на месте. Для `.doc` альтернативы нет: извлекалки
> вроде antiword теряют таблицы, то есть ровно то, ради чего эти документы и переводят.
