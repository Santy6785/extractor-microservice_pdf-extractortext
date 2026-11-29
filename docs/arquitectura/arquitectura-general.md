# Arquitectura del Microservicio Extractor

## Descripción

El microservicio Extractor es responsable de extraer texto de documentos PDF y devolver el texto extraído y el número de páginas.

## Arquitectura

```mermaid
flowchart TD
    subgraph Internet["Internet / Clientes"]
        C[Clientes / Navegadores]
    end

    subgraph Traefik["Traefik v3.6 (Reverse Proxy + Consul Catalog)"]
        T80[Puerto 80: HTTP → HTTPS]
        T443[Puerto 443: HTTPS]
    end

    subgraph Consul["Consul Server (modo bootstrap)"]
        C8500[Puerto 8500: HTTP API]
    end

    subgraph Backend["Microservicios (red externa compartida)"]
        O[Orchestrator :8000]
        E[Extractor :80]
        P[Persistence :8000]
        F[Frontend :80]
    end

    C -->|HTTP/HTTPS| T80
    C -->|HTTPS| T443
    T80 -->|Redirección| T443
    T443 -->|Consul Catalog| E

    O -->|HTTP directo| E
    E <-->|Registro / Check / Deregistro| CCAT[Consul Catalog]

    style Traefik fill:#008FFF,stroke:#333,stroke-width:2px
    style Consul fill:#000000,stroke:#333,stroke-width:2px,color:#FFF
    style Backend fill:#BBB,stroke:#333,stroke-width:2px
```

## Puertos internos

| Puerto | Protocolo | Uso |
|--------|-----------|-----|
| 80 | TCP | HTTP API del Extractor |

## Variables de entorno

| Variable | Descripción | Valor por defecto | Secreto |
|----------|-------------|-------------------|---------|
| `PORT` | Puerto de escucha HTTP | `80` | No |
| `LOG_LEVEL` | Nivel de logs JSON a stdout | `INFO` | No |
| `EXTRACT_CONCURRENCY` | Extracciones simultáneas por réplica | `3` | No |
| `EXTRACT_QUEUE_TIMEOUT` | Espera máxima en la cola antes de 429 | `10` | No |
| `EXTRACT_MAX_QUEUE` | Requests esperando en la cola antes de 429 inmediato | `8` | No |
| `EXTRACT_CACHE_SIZE` | Entradas del caché por sha256, por réplica | `32` | No |
| `PDF_MAX_FILE_SIZE_MB` | Tamaño máximo del PDF | `50` | No |
| `INTERNAL_TOKEN` | Token para endpoints `/internal/*` | (vacío) | Sí |
| `CONSUL_HTTP_ADDR` | Dirección HTTP de Consul | `consul:8500` | No |
| `CONSUL_HTTP_TOKEN` | Token para registro en Consul | (vacío) | Sí |
| `SERVICE_NAME` | Nombre del servicio en Consul | `extractor` | No |
| `SERVICE_PORT` | Puerto interno del contenedor | `80` | No |
