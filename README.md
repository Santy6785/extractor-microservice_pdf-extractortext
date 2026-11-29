# Extractor PDF → Markdown

Microservicio FastAPI que recibe un PDF y devuelve su texto en Markdown y la cantidad de páginas. Se evalúa con pruebas de carga (k6 y Vegeta).

- Contrato de la API y errores: [`docs/contratos/extract.md`](docs/contratos/extract.md)
- Decisiones de arquitectura: [`docs/decisiones.md`](docs/decisiones.md)
- Informe técnico con benchmarks: [`docs/informe_tecnico.md`](docs/informe_tecnico.md)

## Requisitos

- Docker Desktop (probado con 2,8 GiB de RAM y 8 CPUs)
- PowerShell
- `uv` (solo para correr los tests en el host)

## Modos de despliegue

Hay dos. El modo B publica el puerto 80 del host: si el Traefik externo ya lo usa, no podés levantar los dos a la vez.

### A. Integrado (stack externo de Traefik)

Requiere el Traefik del stack `Documentos\Dockers\Traefik` conectado a la red externa `pdf-extractortext_pdf-network`. El servicio del compose se llama `extractor`, y los demás servicios de esa red lo llaman por `http://extractor:80`.

```powershell
docker network create pdf-extractortext_pdf-network                            # solo la primera vez; si ya existe, da error y se ignora
docker network connect pdf-extractortext_pdf-network <contenedor-de-traefik>   # solo la primera vez; las labels de Traefik usan esta red
docker compose up -d --build
docker compose ps                      # esperar a que las 5 réplicas estén (healthy)
```

Dominio local (requiere PowerShell como administrador, una sola vez):

```powershell
Add-Content C:\Windows\System32\drivers\etc\hosts "127.0.0.1 extractor.universidad.localhost"
```

Prueba:

```powershell
curl.exe -k -X POST -H "Content-Type: application/pdf" --data-binary "@tests/stress/pdfs/Filosofia_Lean.pdf" https://extractor.universidad.localhost/extract
```

Traefik solo enruta `/extract` (label `PathPrefix(/extract)` en `docker-compose.yml`).

### B. Standalone (un solo comando, sin red externa)

```powershell
docker compose -f docker-compose.standalone.yml up -d --build
```

Este archivo incluye su propio Traefik en el puerto 80 y enruta `/extract` y `/api/v1/extract` a las 5 réplicas. No necesita crear `pdf-extractortext_pdf-network` ni tener el stack externo.

Prueba:

```powershell
Invoke-RestMethod -Method Post -Uri http://localhost/extract -ContentType "application/pdf" -InFile tests\stress\pdfs\Filosofia_Lean.pdf
```

> El perfil `profiles: ["standalone"]` dentro de `docker-compose.yml` no se implementó. En Compose, la red `pdf-extractortext_pdf-network` declarada como `external: true` se resuelve al cargar el archivo, así que el perfil no evitaría crear la red. Por eso el modo standalone es un archivo aparte.

Para apagar: `docker compose down` (o `docker compose -f docker-compose.standalone.yml down`).

## Tests

```powershell
uv sync
uv run pytest -q -rs
```

Los tests no requieren Docker. Los que usan PDFs reales leen `tests/stress/pdfs/`.

## Pruebas de carga

Se corren dentro de la red Docker, por HTTP, como el profesor. La red es `pdf-extractortext_pdf-network` en modo A y `pdf-extractor-standalone` en modo B. Los comandos de abajo son del modo A. En modo B, cambiá la red, y el host `extractor` por `api` en el comando de k6 y en `tests/stress/vegeta_targets_docker.txt`.

Guardar cada corrida con un nombre distinto. `Tee-Object` sobrescribe el archivo si se reutiliza el nombre.

### k6 (spike, 100 VUs)

```powershell
docker run --rm --network pdf-extractortext_pdf-network -v "${PWD}/tests/stress:/s" -v "${PWD}/docs/benchmarks:/out" -w /s -e BASE_URL=http://extractor:80 grafana/k6 run --summary-export=/out/<nombre>.json /s/k6_spike.js 2>&1 | Tee-Object docs\benchmarks\<nombre>.txt
```

Una corrida vale solo si el log llega hasta `TOTAL RESULTS`.

### Vegeta (<R> req/s, 30 s, timeout 30 s)

```powershell
docker run --rm --network pdf-extractortext_pdf-network -v "${PWD}/tests/stress:/s" -v "${PWD}/tests/stress/pdfs:/pdfs" peterevans/vegeta sh -c "vegeta attack -targets=/s/vegeta_targets_docker.txt -rate=<R> -duration=30s -timeout=30s | vegeta report" 2>&1 | Tee-Object docs\benchmarks\<nombre>.txt
```

`<R>` es la tasa de la corrida. Para el benchmark de caché (backends none / local / redis) el protocolo completo, con tasas, repeticiones y archivos, está en [`docs/benchmarks/F_PLAN.md`](docs/benchmarks/F_PLAN.md). Ese protocolo usa Vegeta, no k6.

Para medir solo la cola sin caché (E1), levantá con `$env:EXTRACT_CACHE_SIZE = "0"` antes de `docker compose up`.

Antes de cada medición: esperá a que las 5 réplicas estén `(healthy)` y calentá el caché con los 4 PDFs.

## Variables de entorno

Leídas por `app/core/config.py`. Los defaults del código y los del compose coinciden en todas las variables con valor en compose. `PORT` es la única excepción: el código lo declara, pero no se usa.

| Variable | Default en código | Compose | Qué controla |
|---|---|---|---|
| `PORT` | 80 | — | No lo usa el arranque: el `CMD` del Dockerfile fija `--port 80` |
| `LOG_LEVEL` | `INFO` | — | Nivel de logs JSON a stdout |
| `EXTRACT_CONCURRENCY` | 3 | 3 | Extracciones en paralelo por réplica |
| `EXTRACT_QUEUE_TIMEOUT` | 10 s | 10 s | Espera máxima en la cola antes de 429 |
| `EXTRACT_MAX_QUEUE` | 8 | 8 | Requests esperando en la cola antes de 429 inmediato |
| `EXTRACT_CACHE_SIZE` | 32 | 32 | Entradas del caché por sha256, por réplica (0 lo desactiva) |
| `PDF_MAX_FILE_SIZE_MB` | 50 | 50 | Tamaño máximo del PDF; por encima, 413 |
| `INTERNAL_TOKEN` | (vacío) | — | Token para endpoints `/internal/*`; vacío los deshabilita |
| `SHUTDOWN_DRAIN_TIMEOUT` | 25 | 25 | Segundos de drenaje al apagar |
| `TRACE_BUFFER_SIZE` | 200 | 200 | Capacidad del buffer de trazas en memoria |
| `EXTRACT_CACHE_BACKEND` | `local` | — | Backend de caché: `local`, `redis` o `none` |
| `EXTRACT_CACHE_TTL` | 3600 s | — | TTL de entradas de caché (0 = sin expiración) |
| `EXTRACT_CACHE_MAX_BYTES` | 268435456 | — | Límite de bytes de Markdown almacenado (backend local) |
| `REDIS_URL` | (vacío) | — | URL de Redis (requerido si backend=redis) |
| `REDIS_CONNECT_TIMEOUT` | 0.1 s | — | Timeout de conexión a Redis |
| `REDIS_TIMEOUT` | 0.1 s | — | Timeout de operaciones Redis |
| `REDIS_FAILURE_COOLDOWN` | 30 s | — | Segundos de cooldown tras fallo de Redis |

Para cambiar un valor sin editar archivos: `$env:EXTRACT_CACHE_SIZE = "0"` antes de `docker compose up`.

## URLs y puertos

| Desde | URL |
|---|---|
| Dentro de la red `pdf-extractortext_pdf-network` (modo A, integrado) | `http://extractor:80/extract` y `http://extractor:80/api/v1/extract` |
| Dentro de la red `pdf-extractor-standalone` (modo B) | `http://api:80/extract` y `http://api:80/api/v1/extract` |
| Host, integrado | `https://extractor.universidad.localhost/extract` |
| Host, standalone | `http://localhost/extract` |

`/api/v1/extract` no pasa por Traefik en el modo integrado. Solo es accesible desde la red Docker (ADR-001).

## Orden de arranque del sistema completo

1. Stack de Traefik y MongoDB (red `pdf-extractortext_pdf-network` creada y Traefik conectada a ella).
2. Persistencia.
3. Extractor (este repo).
4. Orquestador.
5. Frontend.

Los puertos de persistencia, orquestador y frontend están en sus propios repos, no en este. Acá no los verificamos.

## Health

`GET /health` y `GET /health/live` devuelven `{"status": "ok"}` con 200.

`GET /health/ready` verifica el estado real del servicio:
- `lifecycle`: `running`, `paused` o `draining`
- `pymupdf`: `ok` si pymupdf está disponible, `error` si no
- `active_extractions`: cuántas extracciones están en vuelo
- `queue_waiting`: cuántas peticiones esperan en la cola
- `queue_max`: tamaño máximo de la cola
- `concurrency`: extracciones paralelas por réplica

Devuelve 200 si `lifecycle == "running"` y pymupdf está disponible. Devuelve 503 con `Retry-After: 5` si está apagando, pausado, o pymupdf no está disponible. La saturación de la cola **no** hace que el servicio se considere no listo.

## Diagnóstico y control interno

Los endpoints bajo `/internal/` son para diagnóstico y control operativo. **No deben exponerse en Traefik**.

- Requieren el header `x-internal-token` con el valor de `INTERNAL_TOKEN`.
- Si `INTERNAL_TOKEN` está vacío, todos devuelven 404 (deshabilitados por defecto).
- `pause`, `resume` y `shutdown` afectan solo a la réplica que responde. Con escalado de múltiples réplicas (ej. 5 en Docker), la llamada puede llegar a cualquier réplica según el balanceador de rutas.

| Endpoint | Método | Descripción |
|---|---|---|
| `/internal/trace` | GET | Últimos registros de traza (route, status, error_kind, cache, etc.) |
| `/internal/metrics` | GET | Métricas internas: HTTP por ruta, errores por tipo, latencia de extracción, caché |
| `/internal/lifecycle/pause` | POST | Rechaza nuevas extracciones con 503 (no interrumpe activas ni en cola) |
| `/internal/lifecycle/resume` | POST | Reanuda aceptación de nuevas extracciones |
| `/internal/lifecycle/shutdown` | POST | Responde 202 y pasa a `draining` (las nuevas extracciones reciben 503). 0,5 s después envía `SIGTERM` a la propia réplica. uvicorn deja de aceptar conexiones y el `lifespan` espera hasta `SHUTDOWN_DRAIN_TIMEOUT` (25 s) a que terminen las extracciones activas. Compose corta a los `stop_grace_period` (30 s) |

Para apuntar a una réplica concreta en lugar de dejar que el balanceador elija una al azar, usá su nombre de contenedor en la red: `http://<proyecto>-extractor-1:80/internal/...` en modo A, o `http://<proyecto>-api-1:80/internal/...` en modo B. Desde el host, `docker compose exec extractor ...` (modo A) o `docker compose exec api ...` (modo B) ejecuta el comando dentro de una réplica del servicio.

## Seguridad

Escaneo de vulnerabilidades (Grype), SBOM (Syft), secretos (Gitleaks), política de severidad y excepciones con vencimiento: ver [`docs/seguridad.md`](docs/seguridad.md). El workflow es `.github/workflows/security.yml`.
