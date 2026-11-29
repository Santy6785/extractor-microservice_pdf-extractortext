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

### Pruebas NO ejecutadas

| Paso | Acción | Estado | Motivo |
|------|--------|--------|--------|
| Detener instancia y verificar retiro automático | ❌ No ejecutado | Evitar indisponibilidad de servicios |
| Reiniciar instancia y verificar re-registro | ❌ No ejecutado | Evitar indisponibilidad de servicios |

**Comportamiento esperado (no verificado):**
- Al detener un contenedor, Consul marca el check como `critical` tras fallos consecutivos
- Tras `deregister_critical_service_after` (30s), elimina el registro automáticamente
- Al reiniciar, `entrypoint-consul.sh` re-registra la instancia automáticamente
