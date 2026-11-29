# Pruebas de Resiliencia - Microservicio Extractor

## Estado: No ejecutadas (requieren contenedores en ejecución)

Las pruebas de resiliencia NO se ejecutaron para evitar causar indisponibilidad de servicios utilizados por otros desarrolladores.

## Resiliencia implementada

El microservicio Extractor tiene:

- **Concurrencia:** `EXTRACT_CONCURRENCY=3` (extracciones simultáneas por réplica), `EXTRACT_MAX_QUEUE=8` (cola de extracciones pendientes)
- **Caché LRU por réplica:** `EXTRACT_CACHE_SIZE=32` (caché LRU por sha256, por réplica, sin compartir entre réplicas)
- **Backend de caché pluggable:** `EXTRACT_CACHE_BACKEND` (`local`, `redis`, `none`)

## Pruebas no ejecutadas

| Prueba | Estado | Motivo |
|--------|--------|--------|
| Concurrencia con solicitudes simultáneas | ❌ No ejecutado | Requiere saturación intencional |
| Caché hit/miss | ❌ No ejecutado | Requiere pruebas con PDFs repetidos |
| Retiro de instancias unhealthy | ❌ No ejecutado | Requiere detener instancia |
| Recuperación de instancias | ❌ No ejecutado | Requiere reiniciar instancia |
