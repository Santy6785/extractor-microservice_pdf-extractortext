# Plan de benchmarks F (v2): backends de caché none / local / redis

## Estado (tras la batería del 29/11)

**Validez por configuración:**

| Configuración | Válida | Motivo |
|---|---|---|
| `local` (carga, sat, overhead 15 y 20 rps) | Sí | Backend local efectivo (es el default). |
| `none` (carga, sat) | **No** | Corrió con backend `local`: tiene hits y cada réplica guarda entradas en su LRU. |
| `redis` (carga, sat, overhead) | **No** | Corrió con backend `local`: `size` del LRU = 4 en cada réplica y `bypass`/`error` = 0. |
| `redis` caído bajo carga | **No** | Sin llamadas a Redis (`bypass` = 0, `error` = 0). El fail-open no se probó en la práctica. |

**Causa:** `docker-compose.yml` y `docker-compose.standalone.yml` solo pasan `EXTRACT_CACHE_SIZE`. `EXTRACT_CACHE_BACKEND` y `REDIS_URL` del entorno del host no llegan a los contenedores. El override `docs/benchmarks/docker-compose.bench.yml` corrige esto sin tocar los compose del repo.

**Consecuencia:** la comparación `none` vs `local` vs `redis` no es válida. Las diferencias entre `redis` y `local` (p50 29 contra 58 ms) ocurren con el mismo backend y muestran el ruido entre corridas. No se puede concluir ningún efecto de Redis con estos datos.

**Preliminar:** las corridas de `a296fe0` no son válidas.

## Objetivo

Comparar `none`, `local` y `redis` con 5 réplicas, medir latencia, throughput, hit-rate, overhead del backend Redis y comportamiento con Redis caído.

## Requisitos previos

- Imagen `pdf-extraction-service:latest` construida desde este commit.
- Stack levantado con 5 réplicas de `extractor` en `pdf-extractortext_pdf-network`.
- Redis efímero para las corridas `redis`:
  ```powershell
  docker run -d --name bench-redis --network pdf-extractortext_pdf-network redis:7-alpine
  ```
  Redis no está en los compose del repo: su despliegue definitivo lo provee Orchestrator (issue #56). Este contenedor es solo para la medición.
- `INTERNAL_TOKEN` definido en el entorno del stack (los comandos de métricas lo usan).
- Levantar siempre con el override de benchmark (no con el compose solo):
  ```powershell
  $env:BENCH_CACHE_BACKEND = "redis"   # o none / local
  $env:BENCH_REDIS_URL = "redis://bench-redis:6379/0"
  docker compose -f docker-compose.yml -f docs/benchmarks/docker-compose.bench.yml up -d --wait
  ```
- **Validación de configuración obligatoria antes de cada batería** (si falla, no se corre):
  - `none`: en cada réplica `hit` = `miss` = 0 y `disabled` > 0 tras una petición.
  - `local`: en cada réplica `size` > 0 y `miss` > 0 tras el calentamiento.
  - `redis`: en cada réplica `size` (LRU) = 0 y `bench-redis` con `DBSIZE` > 0 (`docker exec bench-redis redis-cli DBSIZE`).
  - `redis` caído: `bypass` + `error` > 0 en al menos una réplica.
- Antes de cada repetición: las 5 réplicas responden `200` en `/health/ready`.

## Protocolo de limpieza entre repeticiones

Cada repetición arranca con caché vacío y contadores en cero:

1. `docker compose up -d --force-recreate extractor` (5 réplicas). Esperar `/health/ready` = 200 en todas.
2. Para `redis`: `docker exec bench-redis redis-cli FLUSHALL`.
3. Ejecutar la corrida de Vegeta.
4. Al terminar, leer `/internal/metrics` de **cada** réplica (ver comando más abajo). Los contadores cubren solo esa corrida.

## Tasas

- **`*_sat`:** 80 rps, 30 s. Sobre el umbral de 429 en todas las configuraciones.
- **`*_carga`:** tasa `R_carga`, fijada una sola vez con una rampa sobre `none` (5, 8, 10, 12 rps, 30 s cada una). Se elige la **más alta con 0 respuestas 429 y 0 errores de conexión**. Esa tasa se usa para `none`, `local` y `redis`.
- `R_carga` = **PENDIENTE** (lo fija la rampa).

## Matriz de corridas

| Corrida | Backend | Tasa | Repeticiones | Archivo base |
|---|---|---|---|---|
| Rampa | none | 5, 8, 10, 12 rps | 1 | `F_rampa_none_<R>` |
| carga | none / local / redis | `R_carga` | 3 c/u | `F_<cfg>_carga_r<n>` |
| sat | none / local / redis | 80 rps | 3 c/u | `F_<cfg>_sat_r<n>` |
| overhead | local / redis | 15 rps, solo hits | 3 c/u | `F_<cfg>_hits_r<n>` |
| Redis caído | redis | `R_carga` | 3 | `F_redis_caido_r<n>` |

Total: 1 rampa + 27 corridas de carga/saturación/overhead + 3 de Redis caído.

### Corrida de overhead (solo hits)

Calentar cada PDF una vez antes de medir (4 peticiones, una por archivo), y luego ejecutar 15 rps durante 30 s. Con 4 PDFs y caché compartido o por réplica, los 30 s posteriores son casi todo hits. El hit-rate debe ser ≥ 95 %; si no, la corrida no sirve.

### Corrida Redis caído

Mismo tráfico que `redis_carga`, con el contenedor Redis pausado durante toda la corrida:

```powershell
docker pause bench-redis
# ... corrida Vegeta ...
docker unpause bench-redis
```

`pause` hace que las conexiones den timeout (`REDIS_TIMEOUT`), que es el caso más costoso. Se puede sumar una variante con `docker stop` (conexión rechazada) como comparación.

## Comandos

### Vegeta (carga, saturación, overhead, Redis caído)

Reemplazar `<R>` por la tasa de la corrida. Los archivos quedan en `docs/benchmarks/F/`:

```powershell
New-Item -ItemType Directory -Force docs\benchmarks\F | Out-Null
docker run --rm --network pdf-extractortext_pdf-network -v "${PWD}/tests/stress:/s" -v "${PWD}/tests/stress/pdfs:/pdfs" -v "${PWD}/docs/benchmarks/F:/out" peterevans/vegeta sh -c "vegeta attack -targets=/s/vegeta_targets_docker.txt -rate=<R> -duration=30s -timeout=30s -output=/out/<nombre>.bin && vegeta report -type=text /out/<nombre>.bin > /out/<nombre>.txt && vegeta report -type=json /out/<nombre>.bin > /out/<nombre>.json"
```

### Hit-rate por réplica (ejecutar para N = 1..5)

```powershell
docker compose exec --index <N> extractor python -c "import urllib.request,json;r=urllib.request.Request('http://localhost:80/internal/metrics',headers={'X-Internal-Token':'<token>'});print(json.dumps(json.load(urllib.request.urlopen(r))['cache']))" | Out-File -Encoding utf8 docs\benchmarks\F\<nombre>_replica<N>.json
```

Fórmula: `hit_rate = hit / (hit + miss)`. `coalesced`, `bypass`, `error` y `disabled` se reportan aparte y no entran en la fórmula.

## Métricas

Por repetición:

1. p50, p95 y media de latencia; throughput (desde Vegeta).
2. Éxito (200), respuestas 429 y 5xx, errores de conexión.
3. Hit-rate por réplica y agregado de las 5 réplicas (suma de `hit` y de `miss`).
4. Conteos `coalesced`, `bypass`, `error`.

Por configuración, sobre las 3 repeticiones: **media ± desvío estándar muestral**.

## Criterios de decisión (propuesta, a confirmar antes de medir)

- **Redis se adopta como default** solo si, en `*_carga` y `*_sat`, reduce el p95 frente a `local` en más de la suma de los desvíos estándar, y en la corrida de hits el p50 de Redis no supera al de `local` en más de 5 ms.
- **Si no se cumple**, el default queda en `local` y Redis es opt-in.
- **Fail-open:** la corrida de Redis caído es válida solo si tiene 0 respuestas 5xx y el éxito es igual al de `redis_carga` dentro del desvío. Los contadores `bypass` y `error` deben ser > 0.
- **`none`** sirve como línea base. Si `local` no mejora el p95 frente a `none`, el caché se considera opcional.

## Resultados

### Válidos (backend `local`, 3 repeticiones de 20 s, media ± desvío muestral)

| Config | Tasa | Peticiones | p50 (ms) | p95 (ms) | Throughput (rps) | Éxito 200 (%) | 429 (media) | Hit-rate (%) |
|---|---|---|---|---|---|---|---|---|
| local carga | 8 | 160 | 57.8 ± 6.6 | 4245 ± 750 | 8.1 ± 0.0 | 100.0 ± 0.0 | 0 | 87.1 ± 0.5 |
| local sat | 80 | ~1590 | 12557 ± 4781 | 22723 ± 6396 | 2.9 ± 1.3 | 6.8 ± 2.2 | 1390 | 82.6 ± 2.4 |

p95 por repetición de `local carga`: 5013, 3514, 4208 ms. Hit-rate por repetición: 86.7, 86.9, 87.7 %.

Overhead con solo hits (backend `local`, 1 repetición, calentamiento incluido en los contadores):

| Tasa | Peticiones | p50 (ms) | p95 (ms) | Éxito (%) | Hit-rate medido (%) |
|---|---|---|---|---|---|
| 15 rps | 225 | 9.27 | 53.5 | 100 | 98.5 (incluye calentamiento) |
| 20 rps | 300 | 23.51 | 82.9 | 100 | 98.4 (incluye calentamiento) |

Rampa sobre `none` (corrida con backend `local`, 15 s por tasa): 5 rps 100 % (0 × 429); 8 rps 100 % en 3 repeticiones de 20 s (0 × 429); 10 rps 96 % (6 × 429); 12 rps 100 % en ventana corta (0 × 429). Los 429 no son monótonos con la tasa. 8 rps tiene 0 × 429 en 480 peticiones, pero el margen frente a 10 rps es estrecho.

### INVÁLIDOS (configuración no aplicada, no usar para decidir)

Corridas `F_none_*`, `F_redis_*`, `F_overhead_redis_*` y `F_redis_down_carga`: los JSON de métricas muestran backend `local`. Se conservan como registro. Ver la sección "Estado".

### Pendiente para cerrar el issue

1. Repetir `none`, `local`, `redis` y `redis caído` con `docs/benchmarks/docker-compose.bench.yml` y las validaciones de configuración.
2. Conservar `R_carga = 8 rps` y la duración de 20 s para `carga` y `sat` (documentado como desviación del plan original de 30 s).
3. Calcular media ± desvío sobre las nuevas repeticiones y completar la tabla.
4. Recién entonces cerrar `ADR-007` con la decisión de default.

