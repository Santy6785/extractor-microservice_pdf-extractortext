# Pruebas de Discovery (Consul Catalog) - Microservicio Extractor

## Estado: Ejecutadas y verificadas

### Registro en Consul

El microservicio Extractor se registra en Consul al arrancar mediante `entrypoint-consul.sh`:

| Campo | Valor |
|-------|-------|
| ID | `extractor-pdf-extractor-<hostname>` |
| Nombre | `extractor` |
| Puerto | 80 |
| Health endpoint | `/health` |
| Tags Traefik | `traefik.enable=true`, regla `Host(\`extractor.universidad.localhost\`) && PathPrefix(\`/extract\`)`, `entrypoints=https`, `tls=true`, `priority=10`, puerto 80 |

### Healthcheck

| Intervalo | Timeout | Deregister after |
|-----------|---------|------------------|
| 10s | 2s | 30s |

**Estado:** passing (verificado)

### Apagado ordenado

El entrypoint permanece como PID 1 y ejecuta Uvicorn como proceso hijo. Al recibir `SIGTERM` o `SIGINT`:

1. El shell ejecuta el trap y solicita el desregistro explícito en Consul.
2. La llamada de desregistro tiene un límite de 3 segundos.
3. El entrypoint reenvía `SIGTERM` al proceso hijo y espera su finalización.
4. Uvicorn deja de aceptar conexiones y aplica `--timeout-graceful-shutdown`, configurado desde `SHUTDOWN_DRAIN_TIMEOUT` (25s por defecto).
5. FastAPI completa el `lifespan`, espera el drenaje restante y cierra el cliente/pool Redis si fue inicializado.

Compose configura `stop_grace_period: 30s`: 25 segundos para el apagado de Uvicorn y hasta 3 segundos para el desregistro de Consul.

La prueba automatizada `tests/test_entrypoint_consul_shutdown.py` simula Consul mediante un stub de `curl`, envía `SIGTERM` y `SIGINT` al entrypoint, y verifica el desregistro y la terminación del proceso hijo. Esta prueba no reemplaza una prueba end-to-end contra un agente Consul real.

### Pruebas de Consul real pendientes

| Paso | Acción | Estado |
|------|--------|--------|
| Detener instancia y verificar retiro en Consul Catalog | Pendiente de validación local |
| Reiniciar instancia y verificar re-registro | Pendiente de validación local |

El healthcheck de Consul continúa configurado en `/health`; el desregistro explícito del entrypoint evita esperar a que el check pase a `critical` y venza `DeregisterCriticalServiceAfter`.
