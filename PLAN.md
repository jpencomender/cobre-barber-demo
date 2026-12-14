# Plan de la demo – Cobre Barber Studio (negocio ficticio)

## Estructura del repositorio

```
.
├── run.py                    # Arranque con un solo comando (python run.py)
├── config/negocio.json       # Datos ficticios del negocio (sección 4 del brief), editables
├── .env.example              # Variables de entorno (sin secretos reales)
├── app/                      # Backend (Python 3.11+, solo librería estándar)
│   ├── config.py             # Carga de config/negocio.json y variables de entorno
│   ├── timeutil.py           # Zona America/Lima y formato de fechas en español
│   ├── db.py                 # Esquema SQLite (sección 6.3) y datos de ejemplo
│   ├── availability.py       # Cálculo puro de disponibilidad (no depende de Google)
│   ├── calendar_provider.py  # Interfaz CalendarProvider + Fake (memoria) + Google
│   ├── tokens.py             # Tokens de gestión firmados (HMAC) con vencimiento
│   ├── booking.py            # Reservar, cancelar, reprogramar, panel del barbero
│   ├── templates.py          # Textos de mensajes (sección 8)
│   ├── messaging.py          # Envío simulado (bitácora) y envío por WhatsApp
│   ├── chatbot.py            # Motor de conversación (máquina de estados)
│   ├── reminders.py          # Recordatorios 24 h / 2 h y re-corte
│   ├── whatsapp.py           # Adaptador WhatsApp Cloud API (apagado por defecto)
│   └── server.py             # API HTTP, archivos estáticos, seguridad
├── web/                      # Frontend sin build: HTML + CSS + JS
│   ├── index.html            # Landing de una página (+ flujo de reserva)
│   ├── gestionar.html        # Cancelar / reprogramar con enlace firmado
│   ├── admin.html            # Panel del barbero
│   ├── chat.html             # Simulador de chat
│   ├── privacidad.html       # Política de privacidad de ejemplo
│   └── assets/               # CSS, JS, SVG
├── tests/                    # unittest (unitarias, integración, extremo a extremo)
├── PLAN.md  README.md  DECISIONES.md
```

## Fases (sección 10 del brief)

| Fase | Contenido | Lista cuando | Estado |
|---|---|---|---|
| 1 | Modelo de datos, disponibilidad, proveedor Fake, reserva por API | Pasan CA-01 a CA-04 | Ver README |
| 2 | Sitio web de una página con flujo de reserva | Reserva desde el celular con confirmación | Ver README |
| 3 | Cancelar/reprogramar, panel del barbero, proveedor Google | Pasa CA-05 (+ calendario real de prueba: requiere credenciales del usuario) | Ver README |
| 4 | Chatbot con simulador | Pasa CA-06 | Ver README |
| 5 | Recordatorios y re-corte con bitácora | Pasa CA-07 | Ver README |
| 6 (opcional) | Adaptador WhatsApp Cloud API; evaluación de depósito Yape/Plin | Envío real a número propio: requiere cuenta de Meta del usuario | Ver README |
