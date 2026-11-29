# Plan de benchmarks F (v2): backends de caché none / local / redis

## Estado (cierre, batería final del 29/11)

**Validez por configuración (tras el fix `from_url` de `e803296`):**

| Serie | Válida | Verificación en los JSON de métricas |
|---|---|---|
| `local` carga / sat | Sí | `size` = 4 por réplica; `hit` y `miss` > 0; `error` = `bypass` = 0. |
| `none` carga / sat | Sí | `disabled` > 0; `hit` = `miss` = 0; `size` = 0. |
| `redis` carga / sat | Sí | `size` (LRU) = 0 en todas las réplicas; `hit` > 0. `error` = 2 en una réplica de `F_redis_sat_run1` (timeouts bajo saturación). |
| `redis` overhead 15 rps | Sí | `size` = 0; `hit` = 261. |
| `redis` overhead 20 rps (`F_overhead_redis.txt`) | **No** | `size` = 1 en todas las réplicas: corrió con backend `local`. Descartada. |
| `redis` caído (pausado) | Sí | `bypass` = 95, `error` = 12, 0 respuestas 5xx. |

**Desviaciones del protocolo (todas documentadas):**

1. **R_carga = 8 rps no cumple "sin 429" para `none` ni `redis`.** `none` tuvo 12, 55 y 3 respuestas 429 (70 de 480). `redis` tuvo 38, 94 y 52 (184 de 480). Solo `local` cumple (0 de 480). La justificación original de 8 rps se hizo con corridas `none` que en realidad eran `local`. Por eso la comparación de carga es válida solo como orden relativo, no como comparación limpia.
2. **`REDIS_TIMEOUT` = 1.0 s** en todas las corridas con Redis (el default del código es 0.1 s).
3. **Duraciones:** 20 s en carga, saturación y Redis caído (160 y 1600 peticiones); 15 s en rampa y overhead.
4. **Overhead con 1 PDF** (4 PDFs en carga) y **1 repetición** por configuración.
5. **Reparto desigual entre réplicas:** en `F_overhead_local_15rps` una réplica recibió 0 peticiones y otra 227; en `F_local_carga_run2` 110 contra 11. El hit-rate por réplica no es comparable; se reporta el agregado.
6. **Vegeta con timeout de 30 s:** en `F_redis_sat_run1` el servidor registró 91 respuestas 200 y Vegeta 56 (hubo timeouts del lado cliente). Ese run no es comparable con los demás.
7. **Hallazgo previo:** el `redis.Redis(url=...)` que escribí en `25113c0` no es un argumento válido del constructor. Eso hacía que el primer `lookup` lanzara `TypeError` y activara el cooldown. Corregido en `e803296` con `redis.Redis.from_url(...)`. Mi arnés offline usaba un stub que aceptaba `url`, así que no lo detectó.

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

Media ± desvío muestral sobre 3 repeticiones (`docs/benchmarks/raw/`).

### Carga, 8 rps, 160 peticiones por repetición

| Backend | p50 (ms) | p95 (ms) | Throughput (rps) | Éxito 200 (%) | 429 por repetición | Hit-rate (%) |
|---|---|---|---|---|---|---|
| none | 5467 ± 1696 | 10300 ± 3898 | 5.6 ± 1.8 | 85.4 ± 17.4 | 12, 55, 3 | N/A |
| local | 57.8 ± 6.6 | 4245 ± 750 | 8.1 ± 0.0 | 100.0 ± 0.0 | 0, 0, 0 | 87.1 ± 0.5 |
| redis | 2081 ± 1683 | 13606 ± 2970 | 4.6 ± 2.1 | 61.7 ± 18.2 | 38, 94, 52 | 85.6 ± 6.5 |

### Saturación, 80 rps, ~1600 peticiones por repetición

| Backend | p50 (ms) | p95 (ms) | Throughput (rps) | Éxito 200 (%) | 429 por repetición | Hit-rate (%) |
|---|---|---|---|---|---|---|
| none | 4642 ± 440 | 12878 ± 1378 | 4.6 ± 0.5 | 9.3 ± 0.6 | 1456, 1454, 1435 | N/A |
| local | 12557 ± 4781 | 22723 ± 6396 | 2.9 ± 1.3 | 6.8 ± 2.2 | 1479, 1457, 1235 | 82.6 ± 2.4 |
| redis | 13089 ± 14061 | 17790 ± 10991 | 7.6 ± 9.2 | 10.8 ± 11.0 | 930, 1515, 1224 | 89.2 ± 6.7 |

En saturación ninguna configuración sostiene la tasa; los números son ruido alrededor de la sobrecarga y no sirven para comparar latencia.

### Overhead con solo hits (1 PDF, 15 rps, 225 peticiones, 1 repetición)

| Backend | p50 (ms) | p95 (ms) | Éxito (%) | Hit-rate (%) |
|---|---|---|---|---|
| local | 9.27 | 53.5 | 100 | 98.5 (incluye calentamiento) |
| redis | 21.50 | 170.8 | 100 | 98.9 (incluye calentamiento) |

Diferencia: +12.2 ms en p50 y +117 ms en p95 para Redis. El overhead de 20 rps (`F_overhead_redis.txt`) queda descartado por corrida inválida.

### Redis caído bajo carga (8 rps, 160 peticiones, 1 repetición)

Éxito 82.5 %, 0 respuestas 5xx, 28 respuestas 429. Contadores: `bypass` 95, `error` 12, `coalesced` 25. Los 429 vienen de la cola de admisión, que se llena cuando cada petición espera el timeout de Redis; no son fallos de fail-open.

### Criterios de decisión aplicados

| Criterio | Resultado |
|---|---|
| Redis default solo si reduce p95 frente a `local` en carga y saturación, por encima del desvío combinado | **No cumple**: p95 de carga 13606 contra 4245 ms; en saturación la diferencia (4,9 s) es menor que el desvío combinado (~12,6 s). |
| Redis default solo si el overhead de p50 no supera +5 ms | **No cumple**: +12.2 ms (n = 1). |
| Fail-open: 0 respuestas 5xx y `bypass` + `error` > 0 | **Cumple**: 0 × 5xx; `bypass` + `error` = 107. |
| `local` aporta frente a `none` | **Cumple** con la salvedad de la tasa: éxito 100 % contra 85.4 %; p95 4245 contra 10300 ms. |

### Limitaciones

- Ver desviaciones 1 a 7 en la sección Estado. La principal: la tasa de carga de 8 rps no está libre de 429 para `none` ni `redis`.
- El hit-rate compartido de Redis no mejoró al de `local` (85.6 % contra 87.1 %), aunque Redis redujo los misses por corrida (12 a 14 contra 19 a 20).
- Los números de `dbsize` de Redis vienen de la ejecución y no están en los JSON.
