# Controles de Acceso - Microservicio Extractor

## Acceso a los endpoints

| Servicio | Acceso desde host | Acceso desde red Docker | Método de autenticación |
|----------|-------------------|-------------------------|------------------------|
| Extractor (público) | No (solo vía Traefik) | Sí (puerto 80) | Ninguno (red interna) |
| Extractor (interno) | No | Sí (puerto 80) | `INTERNAL_TOKEN` para `/internal/*` |

## Endpoints públicos (vía Traefik)

| Método | Ruta | Descripción |
|--------|------|-------------|
| `POST` | `/extract` | Extrae texto de PDF (multipart/form-data) |

## Endpoints internos (requieren `INTERNAL_TOKEN`)

| Método | Ruta | Descripción | Acceso |
|--------|------|-------------|--------|
| `GET` | `/internal/trace` | Últimos registros de traza | `INTERNAL_TOKEN` |
| `GET` | `/internal/metrics` | Métricas internas | `INTERNAL_TOKEN` |
| `POST` | `/internal/lifecycle/pause` | Rechaza nuevas extracciones con 503 | `INTERNAL_TOKEN` |
| `POST` | `/internal/lifecycle/resume` | Reanuda aceptación de nuevas extracciones | `INTERNAL_TOKEN` |
| `POST` | `/internal/lifecycle/shutdown` | Apagado ordenado con drenado | `INTERNAL_TOKEN` |

## Red Docker

| Red | Propósito | Contenedores |
|-----|-----------|--------------|
| `pdf-extractortext_pdf-network` | Red externa compartida | Consul, Traefik, MongoDB, todos los microservicios |

## Recomendaciones de producción

1. Rotar `INTERNAL_TOKEN` periódicamente
2. Usar Docker Secrets para gestión de secretos
3. Restringir acceso a la red Docker solo a hosts confiables
