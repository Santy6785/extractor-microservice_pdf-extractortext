# Pruebas de Routing (Traefik) - Microservicio Extractor

## Estado: Ejecutadas y verificadas

### Routing por Host y PathPrefix

**Resultado:** El routing funciona correctamente a través de Traefik + Consul Catalog.

| URL probada | Código HTTP | Significado |
|-------------|-------------|-------------|
| `https://extractor.universidad.localhost/extract` | **405** | ✅ Routing OK (GET no permitido en POST `/extract`) |

**Comando utilizado:**
```bash
docker exec consul curl -s -o /dev/null -w "%{http_code}" -H "Host: extractor.universidad.localhost" https://traefik:443/extract -k
```

## TLS

**Estado:** Funcionando. Los certificados mkcert para `universidad.localhost` y wildcards `*.universidad.localhost` están configurados en Traefik.

## Prioridad de router

| Router | Prioridad | Estado |
|--------|-----------|--------|
| Extractor | 10 | ✅ Verificado (host dedicado `extractor.universidad.localhost`) |

## Pruebas NO ejecutadas

| Prueba | Estado | Motivo |
|--------|--------|--------|
| Balanceo de carga entre múltiples instancias | ❌ No ejecutado | Requiere múltiples réplicas en ejecución |
| Routing tras eliminación de instancia | ❌ No ejecutado | Requiere detener instancia |
| Routing tras reinicio de instancia | ❌ No ejecutado | Requiere detener instancia |
