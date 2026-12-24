-- 126_llm_runtime_settings.sql — launch parameters of the local LLM server.
--
-- The backend starts llama-server itself and every launch parameter (engine,
-- binary, model, host/port, threads, context, batching, NUMA, KV cache, extra
-- arguments) is set from the settings panel. The defaults mirror the former
-- systemd unit deploy/systemd/llama-qwen4.service so an existing installation
-- keeps the same command line. Only missing keys are inserted: an operator's
-- values survive a re-run.

BEGIN;

INSERT INTO public.system_settings (setting_key, setting_value, description)
SELECT v.key, v.value, v.description
  FROM (
        VALUES
        ('ai.llm.launch_mode', '"managed"'::jsonb,
         'Кто запускает LLM-сервер: managed — бэкенд, external — уже запущен отдельно, off — не запускать'),
        ('ai.llm.engine', '"llama.cpp"'::jsonb,
         'Движок вывода для управляемого LLM-сервера'),
        ('ai.llm.binary_path', '"/home/xiag/llama.cpp/build/bin/llama-server"'::jsonb,
         'Путь к исполняемому файлу llama-server'),
        ('ai.llm.model_path', '"/home/xiag/models/Qwen4-35B-A3B-UD-Q4_K_XL/Qwen4-35B-A3B-UD-Q4_K_XL-00001-of-00002.gguf"'::jsonb,
         'Путь к файлу модели GGUF (первый шард для составной модели)'),
        ('ai.llm.host', '"127.0.0.1"'::jsonb,
         'Интерфейс, на котором слушает LLM-сервер'),
        ('ai.llm.port', '8088'::jsonb,
         'Порт LLM-сервера; пустой адрес в профилях задач тоже ведёт сюда'),
        ('ai.llm.threads', '0'::jsonb,
         'Потоки генерации (-t); 0 — llama.cpp выбирает физические ядра сам'),
        ('ai.llm.context_size', '32768'::jsonb,
         'Окно контекста в токенах (-c)'),
        ('ai.llm.parallel', '1'::jsonb,
         'Параллельные слоты запросов (-np); каждый лишний слот умножает KV-кэш'),
        ('ai.llm.batch_size', '2048'::jsonb,
         'Логический размер батча подсказки (-b)'),
        ('ai.llm.ubatch_size', '1024'::jsonb,
         'Физический микро-батч (-ub)'),
        ('ai.llm.gpu_layers', '0'::jsonb,
         'Слоёв на GPU (-ngl); 0 — только CPU, -1 — все'),
        ('ai.llm.numa', '"numactl"'::jsonb,
         'Размещение по NUMA: off, numactl (привязка к cpu_node), interleave или distribute'),
        ('ai.llm.cpu_node', '0'::jsonb,
         'NUMA-узел для numa=numactl (--cpunodebind/--membind); -1 — без привязки'),
        ('ai.llm.cache_type_k', '"q8_0"'::jsonb,
         'Тип KV-кэша ключей (--cache-type-k); f16 — без сжатия'),
        ('ai.llm.cache_type_v', '"q8_0"'::jsonb,
         'Тип KV-кэша значений (--cache-type-v); f16 — без сжатия'),
        ('ai.llm.jinja', 'true'::jsonb,
         'Использовать чат-шаблон из метаданных модели (--jinja)'),
        ('ai.llm.warm_mmap', 'true'::jsonb,
         'Прочитать файлы модели в кэш страниц перед стартом'),
        ('ai.llm.extra_args', '"--spec-type draft-mtp --spec-draft-n-max 4"'::jsonb,
         'Дополнительные аргументы llama-server (как строка командной оболочки, без shell); для моделей без MTP-голов уберите MTP-флаги'),
        ('ai.llm.startup_timeout_s', '300'::jsonb,
         'Сколько секунд ждать /health после запуска сервера')
       ) AS v(key, value, description)
ON CONFLICT (setting_key) DO NOTHING;

COMMIT;
