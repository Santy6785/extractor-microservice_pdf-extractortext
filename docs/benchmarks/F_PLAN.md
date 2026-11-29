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
  - `redis`: `EXTRACT_CACHE_BACKEND=redis`, `REDIS_URL=<redis-host>:6379`

## Métricas a recopilar

Por cada corrida:

1. **p50 / p95 de latencia** (desde el reporte de k6 o Vegeta)
2. **Throughput** (requests por segundo)
3. **Hit-rate por réplica** (desde `GET /internal/metrics` → `cache.hits / (cache.hits + cache.misses)`)
4. **Errores de conexión** (conexiones rechazadas, timeouts)
5. **CPU y memoria** (`docker stats` por contenedor de réplica)
6. **Códigos de respuesta** (distribución 200/429/5xx)

## Comandos de ejemplo

### k6 (carga controlada)

```powershell
docker run --rm --network pdf-extractortext_pdf-network -v "${PWD}/tests/stress:/s" -w /s -e BASE_URL=http://extractor:80 grafana/k6 run --summary-export=/out/F_local_carga.json /s/k6_load.js 2>&1 | Tee-Object docs\benchmarks\F_local_carga.txt
```

### Vegeta (saturación)

```powershell
docker run --rm --network pdf-extractortext_pdf-network -v "${PWD}/tests/stress:/s" -v "${PWD}/tests/stress/pdfs:/pdfs" peterevans/vegeta sh -c "vegeta attack -targets=/s/vegeta_targets_docker.txt -rate=100 -duration=30s -timeout=30s | vegeta report" 2>&1 | Tee-Object docs\benchmarks\F_local_sat.txt
```

### Hit-rate por réplica

```powershell
docker exec <proyecto>-extractor-1 curl -s -H "x-internal-token: <token>" http://localhost:80/internal/metrics | python -c "import json,sys; m=json.load(sys.stdin); c=m['cache']; print(f'hit_rate={c[\"hits\"]/(c[\"hits\"]+c[\"misses\"]):.2%}')"
```

## Resultados

Los números se cargan aquí tras ejecutar las corridas. Por ahora, todos los valores son **PENDIENTE**.

| Config | p50 (ms) | p95 (ms) | Throughput (rps) | Hit-rate | Errores conex. | CPU (avg) |
|---|---|---|---|---|---|---|
| F_none_carga | PENDIENTE | PENDIENTE | PENDIENTE | N/A | PENDIENTE | PENDIENTE |
| F_none_sat | PENDIENTE | PENDIENTE | PENDIENTE | N/A | PENDIENTE | PENDIENTE |
| F_local_carga | PENDIENTE | PENDIENTE | PENDIENTE | PENDIENTE | PENDIENTE | PENDIENTE |
| F_local_sat | PENDIENTE | PENDIENTE | PENDIENTE | PENDIENTE | PENDIENTE | PENDIENTE |
| F_redis_carga | PENDIENTE | PENDIENTE | PENDIENTE | PENDIENTE | PENDIENTE | PENDIENTE |
| F_redis_sat | PENDIENTE | PENDIENTE | PENDIENTE | PENDIENTE | PENDIENTE | PENDIENTE |

## Criterios de decisión

- Si `local` reduce significativamente la latencia p95 y el hit-rate es alto, se adopta `local` como default.
- Si `redis` muestra beneficios sobre `local` en hit-rate compartido entre réplicas, se considera para producción.
- Si `none` tiene performance aceptable bajo carga, el caché puede ser opcional.
