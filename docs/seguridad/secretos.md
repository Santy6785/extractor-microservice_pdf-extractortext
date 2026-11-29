# Gestión de Secretos - Microservicio Extractor

## Reglas generales

1. **No commitear archivos `.env`** con valores reales de credenciales.
2. Usar `.env.example` como plantilla con valores vacíos o placeholders.
3. Los valores reales se inyectan mediante variables de entorno del host o archivos `.env` locales.
4. Nunca incluir tokens, contraseñas o claves en el código fuente.

## Variables sensibles

| Variable | Descripción | Secreto? |
|----------|-------------|----------|
| `INTERNAL_TOKEN` | Token para endpoints `/internal/*`; vacío los deshabilita | Sí |
| `REDIS_URL` | URL de Redis (requerido si backend=redis) | Sí |

## Cómo configurar los secretos

1. Copiar `.env.example` a `.env` en el directorio del microservicio:
   ```bash
   cp .env.example .env
   ```

2. Editar `.env` con los valores reales (nunca commitear este archivo):
   ```env
   INTERNAL_TOKEN=mi-token-secreto
   REDIS_URL=
   ```

3. Verificar que `.env` esté en `.gitignore` o no esté versionado.

## Recomendaciones de producción

1. Usar Docker Secrets o HashiCorp Vault para gestión de secretos
2. Rotar tokens periódicamente
