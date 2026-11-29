# Solución de Problemas - Microservicio Extractor

## Extractor no se registra en Consul

**Síntoma:** El contenedor del extractor arranca pero no aparece en Consul Catalog.

**Verificar:**
1. Que el archivo `entrypoint-consul.sh` esté montado en el contenedor
2. Que las variables de entorno `CONSUL_HTTP_ADDR`, `SERVICE_NAME`, `SERVICE_PORT`, `SERVICE_HEALTH_PATH` estén definidas
3. Los logs del contenedor:
   ```bash
   docker logs pdf-extractor
   ```

## Healthcheck fallando en Consul

**Síntoma:** El check de un servicio muestra `critical` en Consul.

**Verificar:**
1. Que el endpoint de health responda:
   ```bash
   curl http://extractor:80/health
   ```
2. Que el contenedor esté en la red `pdf-extractortext_pdf-network`

## Orquestador no puede conectar al Extractor

**Síntoma:** El orquestador no puede comunicarse con el extractor.

**Verificar:**
1. Que el Extractor esté registrado en Consul
2. Que la URL `EXTRACTOR_SERVICE_URL` sea correcta (`http://extractor:80`)
3. Los logs del contenedor del orquestador:
   ```bash
   docker logs pdf-orchestrator
   ```

## Caché no funciona

**Síntoma:** Las extracciones se repiten aunque el PDF ya se haya procesado antes.

**Verificar:**
1. Que `EXTRACT_CACHE_SIZE` sea mayor a 0
2. Que `EXTRACT_CACHE_BACKEND` sea `local` (o `redis` si se usa Redis)
3. Los logs del contenedor para ver si hay hits de caché
