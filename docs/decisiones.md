# Decisiones de arquitectura (ADR)

## ADR-001: Rutas `/extract` y alias `/api/v1/extract`

**Estado:** aceptada.

**Contexto:** el router de extracción se monta dos veces en `app/main.py` (líneas 37-38): en la raíz y bajo `/api/v1` con `include_in_schema=False`. Traefik enruta solo `PathPrefix(/extract)` (`docker-compose.yml`, label `traefik.http.routers.extractor.rule`), así que `/api/v1/extract` no pasa por el gateway.

**Decisión:** `/extract` es la ruta canónica y la única documentada en el OpenAPI. `/api/v1/extract` queda como alias para clientes internos que llaman directo al servicio, sin cambiar el contrato.

**Consecuencias:** el alias no está publicado en Traefik. Quien lo use desde afuera de la red Docker tiene que ir directo al servicio. El contrato de errores es el mismo en ambas rutas (`docs/contratos/extract.md`).

## ADR-002: Biblioteca de extracción: pymupdf

**Estado:** aceptada.

**Contexto:** se compararon pypdf, pypdfium2 y pymupdf sobre los 4 PDFs del dataset. Los números salen de `docs/benchmarks/bench_libs.txt` (mediana de 3 corridas).

**Decisión:** pymupdf. Es 10 a 40 veces más rápida que pypdf y conserva el orden del texto. pypdfium2 es rápida, pero en `Filosofia_Lean.pdf` devolvió fragmentos desordenados.

**Consecuencias:**
- Licencia AGPL. Hay que mencionarla en el informe y valorarla si el proyecto se distribuye.
- Se fija `pymupdf>=1.24,<2` en `pyproject.toml`. La versión 2.x arrastra dependencias pesadas (onnxruntime, numpy, pymupdf-layout) que no se usan.

## ADR-003: Caché de resultados por sha256, por réplica

**Estado:** parcialmente superada por ADR-007.

**Contexto:** el mismo PDF se pide muchas veces en la prueba de carga. Extraer cuesta CPU y la clave del caché es el contenido del archivo.

**Decisión:** LRU en memoria, clave sha256 del PDF, `EXTRACT_CACHE_SIZE` entradas (default 32, 0 lo desactiva). Cada réplica tiene su propio caché (`app/services/cache.py`).

**Consecuencias:**
- El caché no se comparte entre réplicas. Una réplica fría paga la extracción completa la primera vez.
- Sin TTL. La memoria crece hasta el tope de entradas.
- Pendiente de confirmar con el profesor si el caché es válido para el puntaje extra. Si no lo es, se mide con `EXTRACT_CACHE_SIZE=0` (corrida E1).

**Nota:** ADR-007 extiende esta decisión con backends pluggables (local/redis/none), TTL, límite por bytes y single-flight.

## ADR-004: El semáforo se adquiere antes de leer el body

**Estado:** aceptada. Se probó lo contrario y se descartó.

**Contexto:** se probó mover la lectura del body, el hash y la consulta del caché fuera del semáforo para que los hits no ocupen slots. Esa versión no está en `main`.

**Resultado:** con la lectura fuera del semáforo, k6 dejó de tener errores de conexión, pero Vegeta perdió el rechazo temprano: los 429 bajaron a 0 y subieron los timeouts. Los resultados están en `docs/benchmarks/E4_cambioA_*` como evidencia negativa.

**Decisión:** el orden se mantiene. El semáforo y su cola acotada van antes de `_read_pdf`. La protección contra cargas grandes se hace con `Content-Length` (ADR no cubre uploads chunked, ver `docs/contratos/extract.md`).

## ADR-005: Errores de PDF inválido como 422, no 400

**Estado:** aceptada.

**Decisión:** un PDF que no se puede abrir (`kind="corrupt"`) o que requiere contraseña (`kind="encrypted"`) devuelve 422. El 400 queda para errores de la petición: falta el campo `file` o no empieza con `%PDF-`.

**Referencia:** `app/infrastructure/pdf_reader.py`, `app/api/v1/endpoints.py` (`except InfraExtractionError`).

## ADR-006: Diagnóstico y control interno bajo /internal/

**Estado:** aceptada.

**Contexto:** se necesitan endpoints de observabilidad y control de ciclo de vida que no formen parte del contrato público de extracción ni sean expuestos por Traefik.

**Decisión:**
- Endpoints bajo `/internal/` (trace, metrics, lifecycle/pause, lifecycle/resume, lifecycle/shutdown), montados directamente en la app FastAPI sin prefijo `/api/v1`.
- Protegidos por `INTERNAL_TOKEN` (secreto compartido, vacío = deshabilitado → 404).
- `pause` no interrumpe extracciones activas ni las ya en cola; solo rechaza nuevas con 503.
- Apagado nativo de uvicorn con drenaje en el lifespan; eliminación de `sys.exit` y `add_signal_handler` de `app/core/signals.py`.
- 429 para timeout de cola (no 504), porque la petición nunca empezó a procesarse.

**Consecuencias:**
- Cada réplica gestiona su propio lifecycle de forma independiente.
- Con el nombre de servicio Docker, una llamada a `/internal/*` puede caer en cualquier réplica del escalado.
- Los endpoints `/internal/*` no deben agregarse a las labels de Traefik ni a ningún router público.

## ADR-007: Backend de caché pluggable (local / redis / none)

**Estado:** aceptada (decisión basada en los criterios preregistrados de `docs/benchmarks/F_PLAN.md`).

**Contexto:** ADR-003 define un caché LRU local por réplica sin TTL ni límite de bytes. Se necesita soportar Redis para compartir caché entre réplicas, y modo `none` para deshabilitar el caché completamente. Además se requieren TTL, límite por bytes de Markdown almacenado y single-flight para evitar cómputos duplicados de la misma clave.

**Opciones evaluadas:**
1. **none**: Sin caché. Cada petición paga la extracción completa. Más simple, pero mayor uso de CPU.
2. **local**: LRU en memoria por réplica (extensión de ADR-003). Clave versionada (`md1+pymupdf-<ver>`), TTL, límite por bytes (`EXTRACT_CACHE_MAX_BYTES`), single-flight vía `InFlight`. Fail-safe: no depende de servicios externos.
3. **redis**: Caché compartido entre réplicas mediante Redis. Prefijo `pdfx:cache:`, TTL, serialización JSON. Fail-open: cualquier error de Redis se loguea como warning y la extracción continúa sin caché. Cooldown tras fallos para evitar reintentos en cadena.

**Decisión:** Se implementan los tres backends. El backend activo se elige con `EXTRACT_CACHE_BACKEND`. El default es `local`. `redis` queda como opción explícita, y `none` como línea base. Redis no se adopta como default porque no cumple los criterios preregistrados: su overhead de p50 (+12 ms en 15 rps) y su p95 en carga (13,6 s contra 4,2 s) son peores que los de `local`, y no hay ganancia de hit-rate.

**Consecuencias:**
- `none`: sin sobrecarga de caché, pero sin beneficios de hit-rate.
- `local`: hit-rate por réplica, sin dependencias externas, memoria limitada por `EXTRACT_CACHE_MAX_BYTES`.
- `redis`: reduce los misses por corrida (12 a 14 contra 19 a 20), pero su hit-rate no supera al de `local` en esta prueba (85,6 % contra 87,1 %). Agrega overhead y depende de la disponibilidad de Redis (fail-open).
- La clave de caché incluye la versión del extractor (`md1+pymupdf-<ver>`) para invalidar al actualizar pymupdf.
- Los errores de extracción nunca se cachean.
- Los valores del campo `cache` en trazas: `hit`, `miss`, `coalesced`, `disabled`, `bypass`, `error`. `bypass` = backend en cooldown; `error` = excepción del backend (la extracción sigue, fail-open).
- `/health/ready` reporta el estado conocido del backend (`redis:degraded` durante el cooldown). No hace ping a Redis en cada probe para no sumar latencia.
- Un error de extracción (PDF inválido) no se cachea y la siguiente petición vuelve a intentarla. Lo mismo para el single-flight: si el cómputo falla, la clave queda libre.

**Resultados:** ver `docs/benchmarks/F_PLAN.md`, sección Resultados. Las corridas válidas son `local` (carga y saturación), `none` (carga y saturación), `redis` (carga, saturación y overhead a 15 rps) y Redis caído. Limitaciones documentadas: la tasa de 8 rps tiene 429 en `none` y `redis`, el timeout de Redis fue de 1,0 s y el overhead tiene una repetición.
