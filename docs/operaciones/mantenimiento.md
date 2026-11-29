# Mantenimiento - Microservicio Extractor

## Tareas periódicas

| Tarea | Frecuencia | Comando |
|-------|------------|---------|
| Verificar salud del servicio | Semanal | `curl http://extractor:80/health` |
| Verificar registro en Consul | Semanal | `docker exec consul curl -s http://127.0.0.1:8500/v1/catalog/service/extractor` |
| Verificar logs | Semanal | `docker logs pdf-extractor --tail 50` |
| Ejecutar tests | Cada cambio | `uv run pytest -q -rs` |
| Ejecutar lint | Cada cambio | `uv run ruff check .` |

## Verificar salud del Extractor

```bash
# Health check
curl -s http://extractor:80/health

# Respuesta esperada (200):
# {"status": "ok"}
```

## Verificar registro en Consul

```bash
docker exec consul curl -s http://127.0.0.1:8500/v1/catalog/service/extractor
```

## Verificar logs

```bash
docker logs pdf-extractor --tail 50