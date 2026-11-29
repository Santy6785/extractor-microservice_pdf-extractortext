# Plan de benchmarks F (v2): backends de caché none / local / redis

## Estado

Las corridas preliminares de `a296fe0` (`F_none_carga`, `F_local_carga`, `F_redis_carga`, `F_none_sat`, `F_local_sat`, `F_redis_sat`) **no son válidas** para decidir:

- Las corridas "carga" tenían respuestas 429 (none: 24, local: 4, redis: 2). No cumplen el criterio de tasa sin 429.
- El hit-rate no se guardó como JSON por réplica y no es reproducible desde los archivos.
- Hay una sola repetición por configuración.

Se conservan como registro. Los resultados válidos se cargan solo desde la ejecución de este protocolo.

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

Cargar aquí solo corridas válidas (con repeticiones y JSON de métricas adjuntos):

| Config | Tasa | p50 (ms) | p95 (ms) | Throughput (rps) | Éxito 200 | 429 | Hit-rate (agregado) | Errores conex. |
|---|---|---|---|---|---|---|---|---|
| none carga | R_carga | PENDIENTE | PENDIENTE | PENDIENTE | PENDIENTE | PENDIENTE | N/A | PENDIENTE |
| none sat | 80 | PENDIENTE | PENDIENTE | PENDIENTE | PENDIENTE | PENDIENTE | N/A | PENDIENTE |
| local carga | R_carga | PENDIENTE | PENDIENTE | PENDIENTE | PENDIENTE | PENDIENTE | PENDIENTE | PENDIENTE |
| local sat | 80 | PENDIENTE | PENDIENTE | PENDIENTE | PENDIENTE | PENDIENTE | PENDIENTE | PENDIENTE |
| redis carga | R_carga | PENDIENTE | PENDIENTE | PENDIENTE | PENDIENTE | PENDIENTE | PENDIENTE | PENDIENTE |
| redis sat | 80 | PENDIENTE | PENDIENTE | PENDIENTE | PENDIENTE | PENDIENTE | PENDIENTE | PENDIENTE |
| local hits (overhead) | 15 | PENDIENTE | PENDIENTE | PENDIENTE | PENDIENTE | PENDIENTE | PENDIENTE | PENDIENTE |
| redis hits (overhead) | 15 | PENDIENTE | PENDIENTE | PENDIENTE | PENDIENTE | PENDIENTE | PENDIENTE | PENDIENTE |
| redis caído | R_carga | PENDIENTE | PENDIENTE | PENDIENTE | PENDIENTE | PENDIENTE | N/A | PENDIENTE |
