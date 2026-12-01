#!/bin/sh
# ==============================================================================
# entrypoint-consul.sh - Registro y desregistro automático en Consul Catalog
#
# Uso: ./entrypoint-consul.sh <comando-de-la-aplicacion...>
#
# Variables de entorno requeridas:
#   SERVICE_NAME       Nombre del servicio en Consul (ej. "extractor")
#   SERVICE_PORT       Puerto interno del contenedor (ej. 80)
#   SERVICE_HEALTH_PATH Path del endpoint de health (ej. "/health")
#   CONSUL_HTTP_ADDR   Dirección de Consul (ej. "consul:8500")
#   CONSUL_HTTP_TOKEN  Token ACL de Consul (opcional)
#
# Variables opcionales con valor por defecto:
#   SERVICE_ID         ID único de instancia (default: <SERVICE_NAME>-<hostname>)
#   HEALTH_INTERVAL    Intervalo del healthcheck (default: 10s)
#   HEALTH_TIMEOUT     Timeout del healthcheck (default: 2s)
#   DEREGISTER_CRITICAL_AFTER Tiempo antes de deregistro crítico (default: 30s)
#   TRAEFIK_TAGS_JSON  Tags JSON para Traefik (default: [])
#
# Comportamiento:
#   1. Valida TRAEFIK_TAGS_JSON como array de strings JSON
#   2. Espera a que Consul esté disponible
#   3. Obtiene la IP del contenedor dinámicamente (hostname -i)
#   4. Registra la instancia en Consul con ID único, healthcheck y tags Traefik
#   5. Ejecuta la aplicación como proceso hijo y permanece como PID 1
#   6. Al recibir SIGTERM/SIGINT, desregistra, reenvía SIGTERM y espera al hijo
# ==============================================================================

set -e

# --- Validación de variables requeridas ---
: "${SERVICE_NAME:?SERVICE_NAME no definida}"
: "${SERVICE_PORT:?SERVICE_PORT no definida}"
: "${SERVICE_HEALTH_PATH:?SERVICE_HEALTH_PATH no definida}"
: "${CONSUL_HTTP_ADDR:?CONSUL_HTTP_ADDR no definida}"

# --- Valores por defecto ---
SERVICE_ID="${SERVICE_ID:-${SERVICE_NAME}-$(hostname)}"
HEALTH_INTERVAL="${HEALTH_INTERVAL:-10s}"
HEALTH_TIMEOUT="${HEALTH_TIMEOUT:-2s}"
DEREGISTER_CRITICAL_AFTER="${DEREGISTER_CRITICAL_AFTER:-30s}"
TRAEFIK_TAGS_JSON="${TRAEFIK_TAGS_JSON:-[]}"

# --- Validar que TRAEFIK_TAGS_JSON sea un array de strings JSON ---
# Consul espera Tags como array de strings. Rechaza objetos, strings,
# números, booleanos y arrays que contengan elementos que no sean strings.
# python3 es obligatorio para esta validación.
command -v python3 >/dev/null 2>&1 || {
  echo "[Consul] ERROR: python3 es requerido para validar TRAEFIK_TAGS_JSON." >&2
  exit 1
}
printf '%s' "$TRAEFIK_TAGS_JSON" | python3 -c '
import sys, json
try:
    data = json.load(sys.stdin)
except Exception:
    sys.exit(1)
if not isinstance(data, list):
    sys.exit(1)
for item in data:
    if not isinstance(item, str):
        sys.exit(1)
' || {
  echo "[Consul] ERROR: TRAEFIK_TAGS_JSON debe ser un array de strings JSON." >&2
  exit 1
}

# URL base de Consul
CONSUL_BASE="http://${CONSUL_HTTP_ADDR}"

# --- Estado de apagado ---
APP_PID=""
SHUTTING_DOWN=0
CONSUL_DEREGISTERED=0
SHUTDOWN_TIMEOUT="${SHUTDOWN_TIMEOUT:-10}"

# --- Función: esperar a Consul ---
wait_for_consul() {
  echo "[Consul] Esperando a Consul en ${CONSUL_HTTP_ADDR}..."
  i=1
  while [ $i -le 30 ]; do
    if [ "$SHUTTING_DOWN" -eq 1 ]; then
      echo "[Consul] Apagado solicitado durante la espera a Consul." >&2
      return 1
    fi
    if curl -sf -o /dev/null "${CONSUL_BASE}/v1/status/leader" 2>/dev/null; then
      echo "[Consul] Consul disponible."
      return 0
    fi
    echo "[Consul] Intento ${i}/30 - Consul no disponible aún, reintentando en 2s..."
    i=$((i + 1))
    sleep 2
  done
  echo "[Consul] ERROR: Consul no disponible después de 30 intentos. Abortando registro." >&2
  return 1
}

# --- Función: obtener IP del contenedor ---
get_container_ip() {
  (hostname_output=$(hostname -i 2>/dev/null) || hostname_output=""; printf '%s\n' "$hostname_output") | python3 -c '
import sys, ipaddress
for addr in sys.stdin.read().split():
    try:
        ip = ipaddress.ip_address(addr)
    except ValueError:
        continue

    if not ip.is_loopback:
        print(ip)
        sys.exit(0)

sys.exit(1)
' 2>/dev/null || {
  echo "[Consul] ERROR: no se pudo obtener una IP válida del contenedor." >&2
  return 1
}
}

# --- Función: registrar en Consul ---
register_service() {
  CONTAINER_IP=$(get_container_ip) || {
    echo "[Consul] Abortando: no se pudo obtener IP válida del contenedor para el registro." >&2
    return 1
  }

  echo "[Consul] Registrando servicio '${SERVICE_NAME}' con ID '${SERVICE_ID}' en ${CONTAINER_IP}:${SERVICE_PORT}"

  REGISTRY_JSON=$(printf '{"ID":"%s","Name":"%s","Address":"%s","Port":%s,"Check":{"HTTP":"http://%s:%s%s","Interval":"%s","Timeout":"%s","DeregisterCriticalServiceAfter":"%s"},"Tags":%s}' \
    "${SERVICE_ID}" "${SERVICE_NAME}" "${CONTAINER_IP}" "${SERVICE_PORT}" \
    "${CONTAINER_IP}" "${SERVICE_PORT}" "${SERVICE_HEALTH_PATH}" \
    "${HEALTH_INTERVAL}" "${HEALTH_TIMEOUT}" "${DEREGISTER_CRITICAL_AFTER}" \
    "${TRAEFIK_TAGS_JSON}")

  echo "[Consul] Enviando registro a ${CONSUL_BASE}/v1/agent/service/register"
  if [ -n "${CONSUL_HTTP_TOKEN:-}" ]; then
    http_code=$(curl -sf -o /dev/null -w '%{http_code}' -X PUT \
      -H "Content-Type: application/json" \
      -H "X-Consul-Token:${CONSUL_HTTP_TOKEN}" \
      -d "${REGISTRY_JSON}" \
      "${CONSUL_BASE}/v1/agent/service/register" 2>/dev/null)
  else
    http_code=$(curl -sf -o /dev/null -w '%{http_code}' -X PUT \
      -H "Content-Type: application/json" \
      -d "${REGISTRY_JSON}" \
      "${CONSUL_BASE}/v1/agent/service/register" 2>/dev/null)
  fi
  curl_exit=$?

  if [ "$curl_exit" -ne 0 ]; then
    echo "[Consul] ERROR: registro falló (curl exit code ${curl_exit})." >&2
    return 1
  fi

  case "$http_code" in
    200)
      echo "[Consul] Registro exitoso para '${SERVICE_ID}'."
      return 0
      ;;
    *)
      echo "[Consul] ERROR: registro falló (HTTP ${http_code})." >&2
      return 1
      ;;
  esac
}

# --- Función: desregistrar de Consul ---
deregister_service() {
  [ "$CONSUL_DEREGISTERED" -eq 1 ] && return 0
  CONSUL_DEREGISTERED=1
  echo "[Consul] Desregistrando servicio '${SERVICE_ID}'..."
  if [ -n "${CONSUL_HTTP_TOKEN:-}" ]; then
    if curl -sf --connect-timeout 1 --max-time 3 -X PUT \
      -H "Content-Type: application/json" \
      -H "X-Consul-Token:${CONSUL_HTTP_TOKEN}" \
      "${CONSUL_BASE}/v1/agent/service/deregister/${SERVICE_ID}" > /dev/null 2>&1; then
      echo "[Consul] Desregistro completado para '${SERVICE_ID}'."
    else
      echo "[Consul] Advertencia: no se pudo desregistrar '${SERVICE_ID}'." >&2
    fi
  else
    if curl -sf --connect-timeout 1 --max-time 3 -X PUT \
      -H "Content-Type: application/json" \
      "${CONSUL_BASE}/v1/agent/service/deregister/${SERVICE_ID}" > /dev/null 2>&1; then
      echo "[Consul] Desregistro completado para '${SERVICE_ID}'."
    else
      echo "[Consul] Advertencia: no se pudo desregistrar '${SERVICE_ID}'." >&2
    fi
  fi
}

# --- Manejador de señales para desregistro ordenado ---
handle_shutdown() {
  [ "$SHUTTING_DOWN" -eq 1 ] && return
  SHUTTING_DOWN=1
  echo "[Consul] Señal recibida, iniciando desregistro ordenado..."
  deregister_service
  if [ -n "$APP_PID" ]; then
    kill -TERM "$APP_PID" 2>/dev/null || true
  fi
}

trap handle_shutdown TERM INT

# --- Ejecución principal ---
if ! wait_for_consul; then
  echo "[Consul] Abortando: Consul no disponible." >&2
  exit 1
fi

if [ "$SHUTTING_DOWN" -eq 1 ]; then
  deregister_service
  exit 0
fi

if ! register_service; then
  echo "[Consul] Abortando: falló el registro en Consul." >&2
  exit 1
fi

if [ "$SHUTTING_DOWN" -eq 1 ]; then
  deregister_service
  exit 0
fi

# Mantener el shell como PID 1: captura señales, retira Consul y espera a Uvicorn.
"$@" &
APP_PID=$!
# Cubrir la ventana en la que la señal llega justo al lanzar el proceso hijo.
if [ "$SHUTTING_DOWN" -eq 1 ]; then
  kill -TERM "$APP_PID" 2>/dev/null || true
fi

# Esperar al hijo con reenvío de señal y escalado a SIGKILL si es necesario.
while :; do
  if wait "$APP_PID"; then
    APP_EXIT_CODE=0
    break
  else
    APP_EXIT_CODE=$?
  fi

  # wait fue interrumpido por el trap; si el hijo sigue vivo y estamos apagando, reenviar TERM.
  if [ "$SHUTTING_DOWN" -eq 1 ] && kill -0 "$APP_PID" 2>/dev/null; then
    kill -TERM "$APP_PID" 2>/dev/null || true
    # Esperar un breve plazo para que termine tras el TERM.
    waited=0
    while [ $waited -lt "$SHUTDOWN_TIMEOUT" ]; do
      if ! kill -0 "$APP_PID" 2>/dev/null; then
        break
      fi
      sleep 1
      waited=$((waited + 1))
    done
    # Si aún vive, escalar a SIGKILL para evitar huérfanos.
    if kill -0 "$APP_PID" 2>/dev/null; then
      echo "[Consul] El proceso hijo no terminó tras SIGTERM; enviando SIGKILL." >&2
      kill -KILL "$APP_PID" 2>/dev/null || true
      wait "$APP_PID" 2>/dev/null || true
    fi
    break
  fi
  break
done

deregister_service
exit "$APP_EXIT_CODE"
