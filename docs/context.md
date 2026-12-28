# Карта проекта

Общий контекст для агента: что это, из чего состоит, где что лежит. CLAUDE.md импортирует этот файл — он
в контексте любой сессии. Репозиторий целиком не читай: начни отсюда и открывай только нужные файлы.

**Держи карту живой.** Фича добавила или убрала модуль, вкладку, сценарий,
шаг студии, ADR, сервис, команду или файл данных — правь эту карту в том же
коммите. `tools/context_gate.py` (из `./check`) не пропустит модуль, вкладку,
шаг, сценарий или ADR, которых здесь нет. Карта — указатели, не документация:
≤300 строк, подробности — ссылкой.

## Что это

Локальная AI-платформа на Mac (Apple Silicon) для одного автора-контентмейкера:
делает и публикует видео-выпуски. Фото, видео и озвучка — локальными моделями;
тексты, промпты, слайды и судья — LLM через `claude -p` (ADR 0006).
Публикация: Telegram ботом, YouTube/TikTok/VK — ручной пакет (ADR 0008).

- Живой сервис: `http://127.0.0.1:8780`, launchd (`com.aiplatform.server.plist`), деплой с тега в `~/apps/aiplatform`.
- Веса: папка из «Модели» (`models_dir`) или `AIP_MODELS_DIR` (`/Volumes/External SSD/local_models`); разделы
  `photo/ video/ asr/ tts/ avatar/` + `voices/`, поиск — раздел, затем корень (`core/layout.py`, ADR 0014).
- Данные: `AIP_DATA_DIR` (умолчание `~/Library/Application Support/aiplatform`, старое `app/platform/data`;
  SSD — `make migrate-data TO=`, без тома не стартует). Файлы, без БД (ADR 0007).

## Сервисы (монорепо)

| Каталог | Что |
|---|---|
| `app/platform/` | веб-платформа: Python stdlib HTTP-сервер (ADR 0003) + ванильный JS без сборки. Пакет `aiplatform` |
| `app/narrator/` | движок озвучки, новостей и Telegram-бота. CLI `./narrate`, пакет `narrator` (uv). Своих страниц нет; свой регламент — `app/narrator/CLAUDE.md` |
| `contracts/bridge/` | JSON-схемы ответов моста `narrate bridge <cmd>`; проверяют тесты обеих сторон (QA-004) |
| `contracts/montage/` | JSON-схемы файлов конвейера «Монтажа» по MASTER_SPEC §7 (`montage/schemas.py`) |
| `tools/` | гейты `./check`, релиз, сдвиг staging, шаблоны `.claude/` |
| `docs/` | спеки, планы, ADR, гайды (ниже) |
| `backlog/` | задачи вне git, только в главном checkout (см. CLAUDE.md) |

## Платформа: бэкенд `app/platform/aiplatform/`

- `server.py` — `App`: собирает `Context` (Notifier, GPU `Gate`, `UploadStore`) и
  модули в порядке шапки; роутинг `/api/<prefix>/…` → `module.handle(req)`
  (`req.sub` — остаток пути, разбор через `match`). Общие ручки
  `/api/config|status|health|ready`. Статика `static/<prefix>/index.html`, `/` → `/today/` (UX-031).
  Защита: Host, Origin или `X-AIP: 1` на POST, токен `AIP_AUTH_TOKEN`, CSP.
  Протокол модуля: `prefix, label, handle, describe, problems, close`
  (+ `nav, bind, badges, ready_checks`). Вкладки шапки — `server.nav_tabs`, группы `NAV_GROUPS`.
- `config.py` — `Config` и чтение `AIP_*` (все переменные — `docs/configuration.md`).
  `AIP_BACKEND=fake` подменяет все CLI на `fakes/` — тот же путь кода.
- `contracts.py` — `make contracts`: снимки `--help` CLI генерации
  (`tests/contracts/*-help.txt`), сверка argv в `tests/test_cli_contracts.py`.
- `backup.py` — `make backup/restore`: tar.gz невосстановимых данных, шифрование age.
- `smoke.py` — короткий прогон через HTTP API (`make smoke`, `--fake`).

| Пакет | API | Что |
|---|---|---|
| `photo/` | `/api/photo/` | картинки (mflux, Flux2CLI), правка/маска/расширение, апскейл SeedVR2; `jobs.py`, `models.py` CATALOG; LoRA персонажей — `loras.py` (`lora: auto` по словам промпта), обучение `make lora` — `lora_train.py` |
| `video/` | `/api/video/` | ролики LTX и Wan, LTX по звуку `a2v` (`audio_upload_id`) и серверный `submit_retake`, ключевые кадры (`timeline.py`), «живое фото» (`living.py`) |
| `audio/` | `/api/audio/` | текст → mp3 через narrator; движки и голоса — `voices.py` |
| `avatar/` | `/api/avatar/` | «Диктор»: персонаж по фото говорит текст — озвучка очередью «Аудио», анимация SadTalker (`sadtalker.py`), персонажи `characters.py` |
| `montage/` | `/api/montage/` | «Монтаж»: своя запись → ролик (ниже) |
| `motion/` | `/api/motion/` | «Моушн»: готовое видео → анимации агентов с таймкодами (ниже) |
| `transcribe/` | `/api/transcribe/` | «Расшифровка»: видео или аудио → текст абзацами, `.md` с таймкодами, `.srt`/`.vtt`; модели и воркер «Монтажа» (`montage/asr.py`), `formats.py` — форматы, `jobs.py` — очередь (PRD-032) |
| `film/` | `/api/film/` | «Фильм»: редактор мультфильмов и нейрофильмов — герои, сцены, шоты, реплики, дубли видео, своя очередь, сборка (ниже) |
| `studio/` | `/api/studio/` | сценарии выпусков и доска «Выпуски» (ниже) |
| `library/` | `/api/library/` | «Статьи»: библиотека narrator через мост, озвучка/проверка/отправка — фоновые `core.tasks` |
| `news/` | `/api/news/` | источники, главное за день, добор упавших, обзоры недели/месяца |
| `channels/` | `/api/channels/` | каналы публикации (`channels.json`, `store.py`), бот, подписчики, `narrate bot serve` |
| `updates/` | `/api/updates/` | версии моделей (PyPI/GitHub/HF), реестр запрещённых организаций и иноагентов |
| `models/` | `/api/models/` | «Модели»: папка моделей, что найдено по разделам (`catalog.py`), загрузка недостающего скриптами (`setup-model.sh`, `make models` движка), что нужно на Mac (`system.py`), токен HF в `.env`, перенос по разделам с откатом (`layout.py`), перезапуск `os.execv` (PRD-036) |
| `settings/` | `/api/settings/` | `settings.json`: выключенные модели (фото, видео, расшифровка)/голоса, состояние диктора и HyperFrames, расписание, уведомления, уборка, умолчания дайджеста (`digest_defaults`, PRD-034; `evening` — «Собирать с вечера») |
| `core/` | — | общие механизмы (ниже) |
| `fakes/` | — | имитации CLI для `make demo` и тестов (`fake_narrate.py`, `fake_gen.py`, `fake_ltx.py`, `fake_sadtalker.py`, `fake_llm.py`…) |
| `static/` | — | фронтенд (ниже) |

`core/`: `gate.py` GPU-замок, одна тяжёлая модель за раз (ADR 0004) · `layout.py` разделы папки моделей · `narrator.py`
мост к движку · `runner.py` подпроцессы, pid в `data/run/` · `tasks.py` фоновые
команды движка · `jobs.py` выборка задач · `schema.py` версия схемы, миграции,
карантин `*.bad` (ADR 0009) · `events.py` `events.jsonl` · `audit.py` комплаенс ·
`cleanup.py` уборка · `disk.py` свободное место · `uploads.py` загрузки по сигнатуре ·
`media.py` ffmpeg/ffprobe · `http.py` Request/HttpError · `settings.py` ·
`notify.py` уведомления · `log.py` · `perms.py` · `fsutil.py` atomic_write · `words.py`.

## Студия `studio/`

Сценарии (`SCENARIOS`; `weekly`/`monthly` — обзоры narrator `news.review`, PRD-033): `digest` — дайджест (материал = день, текст собирает
narrator: `make news-collect news-agent news-judge`; «с вечера» — `WINDOW=evening`, `news digest --evening`), `article` —
видео по статье (вкладка по умолчанию), `post` — пост в канал (видео = постер под
озвучку, подпись в `post.md`).

Шаги (`pipeline.py` `STEPS`, в скобках зависимости):
1. `text` — текст для озвучки (digest — из narrator; post — из подписи; article — LLM готовит
   `source.md` по `TTS_RULES`, код уходит в `screen.json` и слайдом на свою фразу — `adapt_text`, PRD-029).
2. `poster_prompt` (text) — LLM пишет промпт постера.
3. `poster` (poster_prompt) — первый кадр: локальная модель или загрузка человеком (дедлайн).
4. `plan` (text) — LLM: `plan.json`, слайды и промпты картинок/роликов (`slides.py`).
5. `images` (plan) — картинки слайдов: «Фото» или загрузка.
6. `clips` (plan) — до 3 роликов: «Видео» или загрузка.
7. `voice` (text) — озвучка: «Аудио» или свой mp3; для Drama 3 LLM ставит теги эмоций (`cues.json`, в `text.md` их нет).
8. `render` (poster, plan, images, clips, voice) — ffmpeg `video.mp4` 16:9 (`render.py`, `motion.py`);
   движение только при появлении слайда, `slide_motion` выключает и его (PRD-031); слайд встаёт на
   свою фразу по паузам в озвучке — `timing.py` (BE-016).
9. `short` (text, poster, images, clips) — шортс 9:16.
10. `publish` (render, short) — публикация; после рестарта сама не повторяется.

- `pipeline.py` — класс `Studio`: `project.json`, граф шагов, фоновый запуск,
  Waiting/Skip/Conflict, сброс зависимых, миграция при загрузке (не трогает `updated_at`).
- `steps.py` — функции шагов, `Services` (очереди photo/audio/video), журнал `published.json`.
- `service.py` — HTTP, доска (`board_group`: attention «Ждут тебя» / running / uploaded /
  published / drafts; готовое видео без публикации — attention), счётчик шапки `badges`,
  дедуп по ключам материала, clone/split/summary, публикация с доски.
- `publish.py` — каналы `telegram` (Bot API, подпись ≤1024) и `manual` (папка-пакет);
  состояния sending/sent/unknown/failed, разрешение неясных — `publish/resolve`.
- Остальное: `llm.py`, `prompts.py`, `news.py`, `cache.py` (кэш по sha256 входов),
  `estimate.py` (оценка времени), `timing.py` (начала фраз по паузам озвучки), `series.py` (статья → серия), `review.py` (ревью из
  бота владельца), `schedule.py` (дайджест по расписанию и ежедневные работы),
  `stats.py` (подписчики, просмотры, окна 24ч/72ч/7д), `metrics.py`, `history.py`
  (архив аналитики), `backfill.py`, `config.py`, `assets/`.

## Монтаж `montage/`

Своя запись («голова» + по желанию экран) → ролик для YouTube; свой список роликов, не доска.
Конвейер (`projects.py`): звук → сдвиг экрана (`sync.py`) → тишина и расшифровка (`asr.py`, воркер
`asr_worker.py` в окружении mlx-audio, `transcript.py`) → план LLM по индексам слов (`plan.py`,
правила `assets/rules.md` + выученные `lessons.md`) → человек правит → сегменты с кэшем, склейка,
финал (`edl.py`, `render.py`) → проверка повторной расшифровкой (до 2 кругов). Замечание человека →
новый план и правило в `lessons.md`. Моушн (`motion.py`): LLM выбирает вставки по шаблонам (title,
lower_third, stat, list, quote), HyperFrames рендерит HTML+GSAP (`assets/motion/style.css`) в прозрачный
MOV, финал накладывает. Этапы действия с процентом и «осталось» — `stages.py` (`project.stages`, ffmpeg
`-progress`). `compare.py` — `make asr-compare`. Фейки: `fake_asr.py`, `fake_hyperframes.py`.
По MASTER_SPEC (PRD-027, ADR 0011): режимы `reviewed | autonomous | manual` и ворота `edl | storyboard |
export` (`approvals`, `approve`); `schemas.py` — JSON Schema из `contracts/montage/` (§7); `timemap.py` —
результат в целых кадрах ↔ исходник (§4, `docs/TIMEBASE.md`); `decisions.py` — `decisions.jsonl` (роль,
модель, версия промпта, хэши); `capabilities.py` — реестр возможностей с probe и маршрутизацией (§3);
`source_manifest.json`, `edl.json`. Аудит машины — `docs/ENVIRONMENT_AUDIT.md`.
Раскадровка (действие `story`, §5.3–5.5): `documents.py` материалы → фрагменты; `knowledge.py` утверждения
с цитатами; `narrative.py` биты по словам; `style.py` стиль-библия `styles/`; `storyboard.py` сцены с якорем-словом
и хэшем; `templates.py` 12 шаблонов HyperFrames (`contracts/montage/templates/`); `scenes.py` рендер по кэшу.
Финал и после (§5.7–5.8, §8): `timeline.py` — `timeline.json` (дорожки в кадрах); `qa.py` — `qa_report.json`
(ворота mechanical/semantic); `exports.py` — пресеты, `exports/<n>/` с provenance.json и project.zip;
`revisions.py` — снимки манифестов и откат.
Итеративное ревью (PRD-028, ADR 0012, `docs/ITERATIVE_REVIEW_IMPLEMENTATION_PLAN.md`) — пакет `review/`:
`policy.py` настройки, профили весов, безопасные правки, защищённые области, бюджеты; `state.py` запуск
и раунды (state machine, чекпоинт `review/runs/<id>/run.json`, после рестарта активный → `paused`);
`versions.py` версии `review/versions/V<n>/` (V0 baseline неизменяем, жёсткая ссылка на ролик, откат,
diff); `engine.py` — `projects.review`: создать запуск, start/pause/resume/stop, решения человека по
замечаниям и плану, спорное сравнение, выбор версии, optimistic lock по хэшу манифестов (`stale_revision`);
`rounds.py` — стадии раунда (действие воркера `review`): `bundle.py` один проход ffmpeg по версии (прокси
640p, кадры сцен и раз в 10 с, signalstats, ebur128, тишина; тексты для LLM) в `review/bundles/V<n>/`;
`reviewers.py` 10 ролей: measure, heuristic (без VLM `degraded` + `manual_check`), llm (`montage_review_<role>`);
`issues.py` контракт замечания, дедуп, арбитр, политика; `planner.py` план с DAG и бюджетом; `repair.py` правки
манифестов и пересборка; `compare.py` regression gate (hard gates, метрики, судья `montage_review_judge`).
Наблюдаемость (§14): `progress.py` — `Events` (`events.jsonl` проекта, `seq`-курсор, экспорт, ожидание для
SSE), `Stats` (`montage/stats.json` для ETA), `tree` (Project → … → Attempt), `resources`; `observe.py` —
`projects.observe`: дерево, события, SSE, агенты, история запусков. События пишут `projects.py` и `rounds.py`.

## Моушн `motion/`

Готовое видео (загрузка или `output.mp4` «Монтажа» жёсткой ссылкой, `source.py` перекладывает его
расшифровку на время результата) → расшифровка (asr «Монтажа») → команда агентов (`agents.py`, правила
ролей `assets/*.md`): редактор смысла (моменты) → дизайнер (язык выпуска) → по сценам параллельно режиссёр
(раскадровка битами на слова) → техред (ok/fix/drop) → аниматор (html/css/js в каркасе HyperFrames: CSP без
сети, логический кадр 1920, `node --check`, одна починка) → рендер MOV ProRes 4444 с альфой → превью 720p
поверх исходника. Пакет (`scenes.py`): MOV + `timecodes.csv/txt` + `scenes.json`. Конвейер и очередь —
`projects.py`, переделка и добавление сцены — действия `scene`/`add`. Исходник не меняется (ADR нет:
LLM — ADR 0006, файлы — 0007).

## Фильм `film/`

Мультфильм или нейрофильм (PRD-035, ADR 0013). `heroes.py` — общие герои, голоса и ракурсы. `projects.py` — сцены,
шоты, реплики, кадры, неизменяемые дубли (`take.json`), выбор дубля, архив и экспорт. `model.py` — длины с подрезкой,
промпт, подпись входов, продолжение с последнего видимого кадра. `director.py` ведёт очередь `queue.json` (line → «Аудио»,
frame → «Фото», take/retake → «Видео» по одной, зависимости, сверка после рестарта, ETA, 200 завершённых задач).
Речь в кадре — LTX `a2v`. `render.py` — 24 кадра/с, concat, реплики и SRT с учётом подрезки a2v, музыка с приглушением,
`manifest.json`. `script.py` разбирает сценарий через LLM.

## Фронтенд `aiplatform/static/`

Ванильный JS, ES-модули без сборки; страница вкладки = `static/<tab>/index.html` + `app.js`.
- Общее: `ui.js` (`api()` с `X-AIP`, `narratorApi`, `h()`, `poller`, `jobProgress`,
  `statusChip`/`toneOf`, `modal`, `moreMenu` «⋯», `toast`, `uploadFile`), `nav.js` (шапка из
  `/api/config` → `tabs`, меню групп — `core/nav-groups.js`, «Задачи: N» и бейдж `studio_attention` из `/api/status`, баннер `problems`),
  `core/format.js` (`seconds`, `minutes`, `plural`…), `core/consent.js`, `core/advice.js` (советы `advice`), `core/activity.js` (центр активности),
  `tokens.css` (все цвета/размеры), `ui.css` (компоненты), `common.css` (шапка, база).
- Вкладки: `today/` «Сегодня» (+`core/today.js`), пространства (PRD-033) `generate/`, `newsroom/`, `articles/` (альбом — `core/album.js`, выпуски — `core/releases.js`), `photo/` (+`exif.js`, `geometry.js`), `video/` (+`frames.js`), `audio/`, `avatar/` (+`form.js`), `transcribe/` (+`view.js`), `montage/` (+`plan.js`, `stages.js`, `storyboard.js`,
  `review.js`/`review-ui.js` — панель ревью, `progress.js`/`progress-ui.js` — панель прогресса с SSE и виртуализацией логов),
  `film/` «Фильм» (`timeline.js`, `inspector.js`, `heroes.js`, `player.js`, `forms.js`, `queue.js`, `guide.js` — «Инструкция»), `board/` «Выпуски», `studio/` (`state.js`, `create.js`, `steps.js`, `head.js`,
  `media.js`, `publish.js`, `settings.js`, `fields.js` — поля настроек, общие с «Настройками дайджеста»), `library/` «Статьи», `news/`,
  `channels/`, `updates/`, `models/` «Модели» (+`view.js`), `settings/` (+`settings/digest/` «Настройки дайджеста», меню «Новости»).
- Тесты фронта: `app/platform/tests/js/*.test.mjs` (`node --test`, в `make lint`).

## Мост к narrator

`core/narrator.py`: home = `AIP_NARRATOR_DIR` (по умолчанию `app/narrator`),
cmd = `<home>/narrate`. Данные — `narrate bridge <cmd>` (JSON stdin/stdout,
таймаут 120 с, ошибка → `kind` invalid/not_found/unavailable → 400/404/503;
чтения повторяются раз). Долгое — `make -C <home> <target>` или `narrate …` как
`core.tasks` (ADR 0005). Версия контракта: `BRIDGE_API` в `narrator/bridge.py` ==
`EXPECTED_BRIDGE_API` в `core/narrator.py`, иначе баннер. Схемы — `contracts/bridge/`.
Пользуются audio, library, news, channels, updates.

## Движок `app/narrator/src/narrator/`

CLI `./narrate -h` (setup, voice, fetch, new, lint, synth, say, normalize, verify,
render, index, news …, bot …, bridge). Проверки — `make check` (ruff + pytest).

- `cli.py` команды · `bridge.py` JSON для платформы · `synth.py` движки, кэш блоков,
  сборка mp3, голоса-клоны `CLONE_VOICES` · `mlx_engines.py` + `mlx_worker.py` модели
  mlx-audio (higgs, fish, moss, qwen3, chatterbox, drama3) в отдельном процессе ·
  `models.py` пути к весам · `normalize.py`, `lexicon.py` текст → произношение ·
  `stress.py` ударения RUAccent · `script.py` блоки текста · `verify.py` проверка
  распознаванием (faster-whisper) · `fetch.py` скачивание статьи (trafilatura) ·
  `library.py` статьи и `meta.json` · `telegram.py` бот и каналы · `registry.py`
  реестр организаций · `consent.py` согласие владельца голоса (CMP-009) ·
  `gemini.py` образец голоса Charon через Gemini TTS · `gate.py` одна модель за раз ·
  `audit.py` комплаенс-журнал · `voices/` образцы · `news/` сбор, дайджест,
  обложки, источники, база `news.db`.
- Движки TTS: `espeech` (по умолчанию, GPU), `silero` (CPU, CC BY-NC), `supertonic`
  (CPU), mlx-движки; Drama 3 (MLX) — движок дайджеста, запасной Higgs. Голоса: Charon, M1, Shem, Shem-v2, Shem-v3.
- Данные движка (вне git): `library/<год>/<мес>/<день>/<slug>/` (source.md,
  script.txt, meta.json, check.md, mp3), `library/news/news.db`,
  `library/telegram.json` (подписчики), `telegram_tems.md` (каналы). Токен бота — `NARRATOR_TELEGRAM_TOKEN`
  в `.env` корня (сервер грузит при старте, `config.load_env_file`); токен и каналы агент не читает.

## Данные платформы (`AIP_DATA_DIR`)

- Корень: `settings.json`, `channels.json`, `registry.json`, `backup.json`,
  `events.jsonl`, `audit.jsonl`, `notifications.log`, `logs/platform.log`, `run/`,
  `uploads/`, `analytics/publications.jsonl`.
- `photo/jobs/`, `video/jobs/`, `audio/jobs/`, `avatar/jobs/`, `library/tasks/` — задачи вкладок;
  `avatar/characters/<id>/` — персонажи диктора (картинка, согласие на лицо).
- `transcribe/jobs/<id>/`: `job.json`, `source.<ext>`, `words.json`, `text.txt`, `text.md`, `subtitles.srt`, `subtitles.vtt`.
- `motion/projects/<id>/`: `project.json`, `source.<ext>`, `words.json`, `moments.json`, `design.json`,
  `scenes/<sid>/` (`storyboard.json`, `code.json`, `index.html`, `scene.mov`, `preview.mp4`, `poster.jpg`), `package.zip`.
- `montage/projects/<id>/`: `project.json`, `sources/`, `audio.wav`, `words.json`, `silences.json`,
  `plan.json`, `edl.json`, `timemap.json`, `source_manifest.json`, `decisions.jsonl`, `documents/`,
  `documents.json`, `chunks.json`, `knowledge.json`, `beats.json`, `transcript_edit.json`, `styles/`,
  `style_bible.json`, `storyboard.json`, `scenes/<id>/`, `segments/` (кэш), `output.mp4`, `subtitles.srt`,
  `subtitles.vtt`, `timeline.json`, `qa_report.json`, `exports/<n>/`, `revisions/<n>.json`,
  `review/runs/<run_id>/` (run.json, `rounds/<n>/` — reports/, issues.json, repair_plan.json, comparison.json),
  `review/versions/V<n>/`, `review/bundles/V<n>/`, `events.jsonl` (события конвейера, курсор `seq`); `montage/stats.json` — секунды на
  единицу стадии для ETA;
  `montage/lessons.md` — выученные правила.
- `film/`: `heroes/<id>/` (`hero.json`, `images/`), `queue.json`, `projects/<id>/` (`project.json`, `lines/`, `frames/`,
  `shots/<sid>/takes/<n>/` — `video.mp4`, `last.png`, `thumb.jpg`, `take.json`; `music.*`, `exports/<n>/`).
- `studio/projects/<id>/`: `project.json`, `source.md`, `text.md`, `screen.json`, `post.md`, `poster.*`,
  `plan.json`, `images/`, `clips/`, `voice.*`, `video.mp4`, `short.mp4`,
  `published.json`, `narrator/` (review.md судьи), `publish/<канал>/`;
  `studio/cache/`, `studio/schedule.json`.

## Модели

Фото: Z-Image Turbo (по умолчанию), Krea-2, Qwen-Image-2512, Ideogram 4,
FLUX.2 Klein-9B/Dev, FLUX 3 Klein (mflux 0.25, окружение на Python 3.13). Видео: LTX-2.5 Q4 (по умолчанию), LTX-2.3 Q4, Wan 2.2.
Апскейл: SeedVR2. LoRA персонажей (гофер Go для Krea 2) — `<AIP_MODELS_DIR>/loras/`, набор и прогоны там же. Диктор: SadTalker (CPU, окружение в `~/.local/share/avatar`).
Расшифровка (монтаж, моушн, вкладка «Расшифровка»): Whisper Large V3 Turbo (по умолчанию), Whisper Large V3, Qwen3-ASR 1.7B +
ForcedAligner — mlx-audio в `~/.local/share/montage`, веса в `<AIP_MODELS_DIR>/asr/`; моушн — HyperFrames
(Node 22+, `make models M=hyperframes`). Ставит `app/platform/tools/setup-model.sh` (`make models M=`).
Известные беды Flux2CLI: нет шейдеров MLX (до v3.2.0) — `docs/грабли.md` №1; GPU Timeout без сжатой копии Klein (`mlx-prequantized/`) — №5.
ffmpeg — только `ffmpeg-full` (keg-only, в PATH или `AIP_FFMPEG`): формула `ffmpeg`
без freetype, а постер и слайды рисуются `drawtext`. Нет фильтра — баннер (`media.has_filter`).

## Решения (ADR, `docs/decisions/`)

0001 реестр организаций — файлом, путь из env · 0002 шаблоны `.claude/` в репо,
ставит `bootstrap.sh` · 0003 stdlib `http.server` · 0004 один GPU-замок · 0005 narrator
подпроцессом: CLI для долгого, мост `bridge` для данных · 0006 LLM через `claude -p` ·
0007 файлы вместо БД · 0008 Telegram ботом, остальное ручным пакетом · 0009 версия
схемы данных, миграции, карантин · 0010 лицензии движков озвучки и голос Charon · 0011 MASTER_SPEC
(студия видеопродакшена) внутри платформы: проекция ТЗ на стек, что не делается · 0012 Iterative Review
и панель наблюдаемости — файлами и воркером «Монтажа», без VLM честная деградация · 0013 «Фильм» — отдельный модуль: сцены и шоты, своя
очередь, LTX a2v вместо отдельного lip-sync · 0014 папка моделей: разделы, выбор во вкладке, загрузка существующими скриптами, перезапуск exec.

## Запуск и проверки

- `app/platform`: `make run` (настоящие модели) · `make demo` (фейки, `data-demo`) ·
  `make test` (pytest-xdist; `T="-k studio"`) · `make lint` (ruff, `node --check`, JS-тесты) ·
  `make check` · `make smoke` · `make deploy TAG=` · `make backup` ·
  `make install-agent` (launchd + чекер дайджеста) · `make release-prep/release-tag`.
- Свой порт и данные для проверки UI: `AIP_PORT=8791 AIP_BACKEND=fake AIP_DATA_DIR=<копия> python3 -m aiplatform.server`.
- Корень: `./check` — secret_scan, docs_gate, readme_gate, api_routes `--check`,
  tasks_gate, context_gate, тесты тулинга, `make check` каждого `app/<svc>/`;
  `./check --fast` (pre-commit) — то же, но `make check-fast`: линт без pytest.
  `./finish` — полный check → push ветки → fast-forward `staging` → PR `staging → main`.
- Тесты бэкенда: `app/platform/tests/` (`helpers.py`: `PlatformCase`, `StudioCase` на фейках).

## Где что искать

| Нужно | Где |
|---|---|
| как пользоваться вкладками | `docs/user-guide.md` |
| правила текста для озвучки (капс, цифры, ссылки); выжимка — `studio/prompts.py` `TTS_RULES` | `app/narrator/docs/tts-guide.md` |
| переменные `AIP_*`, автозапуск, деплой, бэкап | `docs/configuration.md` |
| HTTP API: контракт / все маршруты | `docs/api.md` / `docs/api-routes.md` (собирает `tools/api_routes.py`) |
| что делать при сбое живого сервиса | `docs/runbook.md` |
| установка и разработка платформы | `app/platform/README.md` (≤200 строк) |
| спеки и планы | `docs/superpowers/` (главная — `specs/2026-10-15-ai-platform-design.md`) |
| релизы | `docs/CHANGELOG.md` |
| прошлые системные ошибки | `docs/грабли.md` |
| MASTER_SPEC: аудит машины, шкалы времени, матрица приёмки | `docs/ENVIRONMENT_AUDIT.md`, `docs/TIMEBASE.md`, `docs/ACCEPTANCE.md` |
| ITERATIVE_REVIEW_SPEC: gap analysis, миграции, риски, порядок; бенчмарк | `docs/ITERATIVE_REVIEW_IMPLEMENTATION_PLAN.md`, `docs/REVIEW_BENCHMARK.md` |
| что уже сделано / открыто | `backlog/CHANGELOG.md`, `backlog/README.md` |
