# Plan de benchmarks F: Comparativa de backends de caché

## Objetivo

Medir el impacto de los tres backends de caché (`none`, `local`, `redis`) bajo carga controlada y saturación, con 5 réplicas por configuración y la misma imagen Docker.

## Matriz de corridas

| Configuración | Backend | Réplicas | Carga | Corrida | Descripción |
|---|---|---|---|---|---|
| F_none_carga | none | 5 | Por debajo del umbral de 429 | F_none_carga | Sin caché, carga normal |
| F_none_sat | none | 5 | Saturación (sobre umbral 429) | F_none_sat | Sin caché, saturada |
| F_local_carga | local | 5 | Por debajo del umbral de 429 | F_local_carga | Caché LRU local, carga normal |
| F_local_sat | local | 5 | Saturación (sobre umbral 429) | F_local_sat | Caché LRU local, saturada |
| F_redis_carga | redis | 5 | Por debajo del umbral de 429 | F_redis_carga | Caché Redis, carga normal |
| F_redis_sat | redis | 5 | Saturación (sobre umbral 429) | F_redis_sat | Caché Redis, saturada |

## Configuración común

- Imagen Docker: misma para todas las corridas (build desde este repositorio)
- Réplicas: 5 por servicio (deploy.replicas: 5)
- Red: `pdf-extractortext_pdf-network`
- PDFs de prueba: los 4 PDFs de `tests/stress/pdfs/`
- Variables de entorno por backend:
  - `none`: `EXTRACT_CACHE_BACKEND=none`
  - `local`: `EXTRACT_CACHE_BACKEND=local`, `EXTRACT_CACHE_SIZE=32`, `EXTRACT_CACHE_TTL=3600`
  - `redis`: `EXTRACT_CACHE_BACKEND=redis`, `REDIS_URL=redis://<redis-host>:6379/0` (el esquema `redis://` es obligatorio).
  - Redis no está definido en este repositorio: lo provee el Orchestrator (issue #56). Sin ese servicio, las corridas `F_redis_*` no pueden ejecutarse; no se reportan números para ellas hasta que exista.

- Umbral de 429 para las corridas `*_carga`: se fija con `F_none_carga`. Se sube la tasa de a escalones y se toma la más alta sin respuestas 429 ni errores de conexión. Esa tasa se reutiliza en `F_local_carga` y `F_redis_carga`.

## Métricas a recopilar

Por cada corrida:

1. **p50 / p95 de latencia** (desde el reporte de k6 o Vegeta)
2. **Throughput** (requests por segundo)
3. **Hit-rate por réplica** (desde `GET /internal/metrics` → `cache.hit / (cache.hit + cache.miss)`; los contadores por resultado son los que cuentan para todos los backends, incluido Redis)
4. **Errores de conexión** (conexiones rechazadas, timeouts)
5. **CPU y memoria** (`docker stats` por contenedor de réplica)
6. **Códigos de respuesta** (distribución 200/429/5xx)

## Comandos de ejemplo

### k6 (carga controlada)

```powershell
docker run --rm --network pdf-extractortext_pdf-network -v "${PWD}/tests/stress:/s" -v "${PWD}/docs/benchmarks:/out" -w /s -e BASE_URL=http://extractor:80 grafana/k6 run --summary-export=/out/F_local_carga.json /s/k6_spike.js 2>&1 | Tee-Object docs\benchmarks\F_local_carga.txt
```

Nota: el único script k6 del repositorio es `k6_spike.js`. Si se necesita una carga sostenida distinta, crear el script antes de correr la matriz y documentar su perfil aquí.

### Vegeta (saturación)

```powershell
docker run --rm --network pdf-extractortext_pdf-network -v "${PWD}/tests/stress:/s" -v "${PWD}/tests/stress/pdfs:/pdfs" peterevans/vegeta sh -c "vegeta attack -targets=/s/vegeta_targets_docker.txt -rate=100 -duration=30s -timeout=30s | vegeta report" 2>&1 | Tee-Object docs\benchmarks\F_local_sat.txt
```

### Hit-rate por réplica

```powershell
# La imagen python:3.11-slim no trae curl: se usa Python dentro del contenedor. Repetir por réplica con --index 1..5.
docker compose exec --index 1 extractor python -c "import urllib.request,json;r=urllib.request.Request('http://localhost:80/internal/metrics',headers={'X-Internal-Token':'<token>'});c=json.load(urllib.request.urlopen(r))['cache'];t=c['hit']+c['miss'];print(round(100*c['hit']/t,2) if t else 0)"
```

## Resultados

Los números se cargan aquí tras ejecutar las corridas. Por ahora, todos los valores son **PENDIENTE**.

| Config | p50 (ms) | p95 (ms) | Throughput (rps) | ?xito (200) | 429 | Hit-rate | Errores conex. |
|---|---|---|---|---|---|---|---|
| F_none_carga (15 rps) | 50.83 | 4583.00 | 14.22 | 94.67% (426/450) | 24 | N/A | 0 |
| F_none_sat (80 rps) | 850.20 | 3915.00 | 35.96 | 46.21% (1109/2400) | 1291 | N/A | 0 |
| F_local_carga (15 rps) | 97.00 | 3537.00 | 14.88 | 99.11% (446/450) | 4 | 75.00% (18 hit / 4 miss / 2 coalesced) | 0 |
| F_local_sat (80 rps) | 678.43 | 3204.00 | 41.97 | 54.44% (1301/2400) | 1089 | ? | 0 |
| F_redis_carga (15 rps) | 107.38 | 2966.00 | 14.95 | 99.56% (448/450) | 2 | 95.63% (153 hit / 4 miss / 3 coalesced) | 0 |
| F_redis_sat (80 rps) | 632.92 | 2730.00 | 37.43 | 48.08% (1154/2400) | 1246 | ? | 0 |

## Criterios de decisión

- Si `local` reduce significativamente la latencia p95 y el hit-rate es alto, se adopta `local` como default.
- Si `redis` muestra beneficios sobre `local` en hit-rate compartido entre réplicas, se considera para producción.
- Si `none` tiene performance aceptable bajo carga, el caché puede ser opcional.
