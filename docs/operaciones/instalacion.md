# Instalación desde Cero - Microservicio Extractor

## Requisitos previos

- Docker Desktop instalado y en ejecución
- [`uv`](https://docs.astral.sh/uv/) instalado (para ejecutar pruebas en el host)
- La red `pdf-extractortext_pdf-network` debe existir (creada por la infraestructura externa en `Dockers/`)
- Consul y Traefik deben estar levantados (infraestructura externa en `Dockers/`)

## Paso 1: Configurar variables de entorno

Copiar `.env.example` a `.env` y completar los valores:

```bash
cp .env.example .env
```

Editar `.env` con los valores reales (no commitear este archivo):

```env
CONSUL_HTTP_ADDR=consul:8500
CONSUL_HTTP_TOKEN=
INTERNAL_TOKEN=
EXTRACT_CONCURRENCY=3
EXTRACT_MAX_QUEUE=8
EXTRACT_CACHE_SIZE=32
PDF_MAX_FILE_SIZE_MB=50
```

## Paso 2: Levantar el servicio

Desde el directorio `extractor-microservice_pdf-extractortext-1/`:

```bash
docker compose up -d --build
```

## Paso 3: Verificar el despliegue

```bash
# Verificar que el contenedor esté arriba
docker ps --filter "name=extractor"

# Verificar registro en Consul
docker exec consul curl -s http://127.0.0.1:8500/v1/catalog/service/extractor

# Verificar health check
curl http://extractor:80/health

# Verificar routing por Traefik (desde dentro de la red Docker)
docker exec consul curl -s -o /dev/null -w "%{http_code}" -H "Host: extractor.universidad.localhost" https://traefik:443/extract -k
# Resultado esperado: 405 (routing OK, GET no permitido en /extract)
```

## Orden de arranque del sistema completo

1. Consul
2. Traefik
3. MongoDB
4. Persistence
5. **Extractor** (independiente)
6. Orquestador
7. Frontend

## Comandos de parada

```bash
docker compose down
```
